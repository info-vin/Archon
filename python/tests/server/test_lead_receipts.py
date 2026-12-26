"""Tests for Phase 7.3.2 P2.1-A: server-side idempotency & lead receipts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.lead_receipts import compute_payload_hash


def _create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


def _sample_job(url: str = "https://www.104.com.tw/job/8abcd") -> dict[str, Any]:
    return {
        "title": "AI Automation Engineer",
        "company": "Acme Corp",
        "location": "Taipei",
        "url": url,
        "description": "Build LLM agents and workflow automation.",
        "source": "104",
        "keyword": "AI",
    }


@dataclass
class _FakeResponse:
    data: list[dict[str, Any]] = field(default_factory=list)


class _FakeConflictError(Exception):
    def __init__(self, message: str = "duplicate key value violates unique constraint") -> None:
        super().__init__(message)
        self.code = "23505"


class _FakeQuery:
    def __init__(self, store: dict[tuple[str, str, str], dict[str, Any]]) -> None:
        self._store = store
        self._op: str | None = None
        self._payload: dict[str, Any] = {}
        self._filters: dict[str, Any] = {}

    def insert(self, payload: dict[str, Any]) -> _FakeQuery:
        self._op = "insert"
        self._payload = dict(payload)
        return self

    def update(self, payload: dict[str, Any]) -> _FakeQuery:
        self._op = "update"
        self._payload = dict(payload)
        return self

    def select(self, *_args: Any) -> _FakeQuery:
        self._op = "select"
        return self

    def eq(self, col: str, val: Any) -> _FakeQuery:
        self._filters[col] = val
        return self

    def execute(self) -> _FakeResponse:
        if self._op == "insert":
            key = (
                self._payload["action"],
                self._payload["run_id"],
                self._payload["batch_id"],
            )
            if key in self._store:
                raise _FakeConflictError()
            self._store[key] = dict(self._payload)
            return _FakeResponse([dict(self._payload)])

        if self._op == "select":
            key = (
                self._filters["action"],
                self._filters["run_id"],
                self._filters["batch_id"],
            )
            row = self._store.get(key)
            return _FakeResponse([dict(row)] if row else [])

        if self._op == "update":
            key = (
                self._filters["action"],
                self._filters["run_id"],
                self._filters["batch_id"],
            )
            row = self._store.get(key)
            if not row:
                return _FakeResponse([])
            if "status" in self._filters and row.get("status") != self._filters["status"]:
                return _FakeResponse([])
            row.update(self._payload)
            return _FakeResponse([dict(row)])

        return _FakeResponse([])


class _FakeSupabase:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict[str, Any]] = {}

    def table(self, name: str) -> _FakeQuery:
        assert name == "lead_receipts"
        return _FakeQuery(self.rows)


class TestLeadReceiptsOffline:
    """Offline contract tests for /internal/leads/ingest and /internal/leads/trigger-downstream."""

    def test_ingest_replay_same_content_returns_cached_receipt_with_zero_extra_service_calls(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)

        client = TestClient(_create_app())
        payload = {
            "run_id": "run-20261225-01",
            "batch_id": "batch-1",
            "jobs": [_sample_job()],
        }

        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            r1 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload)
            r2 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload)

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == {"status": "success", "received": 1, "saved": 1}
        assert r2.json() == r1.json()
        assert mock_service.identify_leads_and_save.await_count == 1

    def test_ingest_same_id_different_content_returns_409(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)

        client = TestClient(_create_app())
        p1 = {"run_id": "run-1", "batch_id": "b-1", "jobs": [_sample_job("https://www.104.com.tw/job/11111")]}
        p2 = {"run_id": "run-1", "batch_id": "b-1", "jobs": [_sample_job("https://www.104.com.tw/job/22222")]}

        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            r1 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=p1)
            r2 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=p2)

        assert r1.status_code == 200
        assert r2.status_code == 409
        assert mock_service.identify_leads_and_save.await_count == 1

    def test_ingest_pending_claim_same_hash_blocks_concurrent_execution(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        job = _sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
        fake_db.rows[("ingest", "run-busy", "b-1")] = {
            "action": "ingest",
            "run_id": "run-busy",
            "batch_id": "b-1",
            "payload_hash": compute_payload_hash(canonical_jobs),
            "status": "pending",
            "response": None,
        }
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)

        client = TestClient(_create_app())
        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            resp = client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-busy", "batch_id": "b-1", "jobs": [job]},
            )

        assert resp.status_code == 409
        assert mock_service.identify_leads_and_save.await_count == 0

    def test_ingest_zero_saved_still_persists_receipt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=0)

        client = TestClient(_create_app())
        payload = {"run_id": "run-zero", "batch_id": "b-1", "jobs": [_sample_job()]}

        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            r1 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload)
            r2 = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload)

        assert r1.status_code == 200
        assert r1.json() == {"status": "success", "received": 1, "saved": 0}
        assert r2.status_code == 200
        assert r2.json() == r1.json()
        assert mock_service.identify_leads_and_save.await_count == 1

    def test_ingest_legacy_payload_without_ids_still_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)

        client = TestClient(_create_app())
        with patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service):
            resp = client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"jobs": [_sample_job()]},
            )

        assert resp.status_code == 200
        assert resp.json() == {"status": "success", "received": 1, "saved": 1}

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"run_id": "r1", "batch_id": "b1", "extra_field": 1, "jobs": [_sample_job()]},
            {"run_id": "r1", "jobs": [_sample_job()]},
            {"batch_id": "b1", "jobs": [_sample_job()]},
            {"run_id": None, "batch_id": None, "jobs": [_sample_job()]},
            {"run_id": "", "batch_id": "b1", "jobs": [_sample_job()]},
            {"run_id": "r1", "batch_id": "   ", "jobs": [_sample_job()]},
            {"run_id": " r1", "batch_id": "b1", "jobs": [_sample_job()]},
            {"run_id": "r1", "batch_id": "b1 ", "jobs": [_sample_job()]},
            {"run_id": "x" * 129, "batch_id": "b1", "jobs": [_sample_job()]},
        ],
    )
    def test_ingest_invalid_idempotency_fields_return_422(
        self, monkeypatch: pytest.MonkeyPatch, bad_payload: dict[str, Any]
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        client = TestClient(_create_app())
        resp = client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=bad_payload)
        assert resp.status_code == 422

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"run_id": "r1", "extra": True},
            {"run_id": None},
            {"run_id": ""},
            {"run_id": "  "},
            {"run_id": " r1"},
            {"run_id": "x" * 129},
        ],
    )
    def test_trigger_downstream_invalid_fields_return_422(
        self, monkeypatch: pytest.MonkeyPatch, bad_payload: dict[str, Any]
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        client = TestClient(_create_app())
        resp = client.post(
            "/internal/leads/trigger-downstream",
            headers={INTERNAL_HEADER: "secret-token"},
            json=bad_payload,
        )
        assert resp.status_code == 422

    def test_trigger_downstream_accepts_empty_body_and_empty_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = MagicMock(running=True)
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

        client = TestClient(_create_app())
        with patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler):
            r_empty = client.post("/internal/leads/trigger-downstream", headers={INTERNAL_HEADER: "secret-token"})
            r_obj = client.post("/internal/leads/trigger-downstream", headers={INTERNAL_HEADER: "secret-token"}, json={})

        assert r_empty.status_code == 200
        assert r_obj.status_code == 200
        assert mock_scheduler.trigger_lead_downstream_events.call_count == 2

    def test_db_error_returns_503(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        broken_db = MagicMock()
        broken_db.table.side_effect = RuntimeError("db unavailable")

        client = TestClient(_create_app())
        with patch("src.server.utils.get_supabase_client", return_value=broken_db):
            resp = client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-err", "batch_id": "b-1", "jobs": [_sample_job()]},
            )

        assert resp.status_code == 503

    def test_trigger_downstream_deduplicates_by_run_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = MagicMock(running=True)
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

        client = TestClient(_create_app())
        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        ):
            r1 = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-ds-1"},
            )
            r2 = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-ds-1"},
            )

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == {"status": "triggered", "triggered": ["alice_sales_radar"]}
        assert r2.json() == r1.json()
        assert mock_scheduler.trigger_lead_downstream_events.call_count == 1

    def test_trigger_downstream_disabled_scheduler_returns_503(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = None
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

        client = TestClient(_create_app())
        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        ):
            resp = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-ds-off"},
            )
            assert resp.status_code == 503
            assert fake_db.rows == {}

            mock_scheduler._scheduler = MagicMock(running=True)
            retry_resp = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"run_id": "run-ds-off"},
            )

        assert retry_resp.status_code == 200
        assert retry_resp.json() == {"status": "triggered", "triggered": ["alice_sales_radar"]}
        assert mock_scheduler.trigger_lead_downstream_events.call_count == 1


class TestG13TriageFailure:
    """G13: real JobBoardService technical failure -> 503 & pending, never 200."""

    @staticmethod
    def _post_g13_ingest(
        monkeypatch: pytest.MonkeyPatch,
        run_id: str,
        *,
        create_embedding_mock: AsyncMock,
        llm_mock: AsyncMock | None = None,
        replay: bool = False,
    ) -> tuple[list[Any], _FakeSupabase]:
        from contextlib import ExitStack

        from src.server.services.llm.decisions_client import DecisionsUnavailableError

        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        client = TestClient(_create_app())
        job = _sample_job()
        job["location"] = "台北市大安區"
        payload = {"run_id": run_id, "batch_id": "b-1", "jobs": [job]}

        with ExitStack() as stack:
            stack.enter_context(patch("src.server.utils.get_supabase_client", return_value=fake_db))
            stack.enter_context(patch("src.server.services.job_board_service.get_supabase_client", return_value=MagicMock()))
            stack.enter_context(patch("src.server.services.job_board_service.JobBoardService._fetch_existing_urls", return_value=set()))
            stack.enter_context(patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()))
            stack.enter_context(
                patch(
                    "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
                    AsyncMock(return_value=[1.0, 0.0]),
                )
            )
            stack.enter_context(patch("src.server.services.embeddings.embedding_service.create_embedding", create_embedding_mock))
            if llm_mock is not None:
                stack.enter_context(
                    patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core"))
                )
                stack.enter_context(
                    patch(
                        "src.server.services.llm.decisions_client.decisions_client.classify_choice",
                        AsyncMock(side_effect=DecisionsUnavailableError("skip")),
                    )
                )
                stack.enter_context(
                    patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", llm_mock)
                )

            responses = [client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload)]
            if replay:
                responses.append(client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "secret-token"}, json=payload))
        return responses, fake_db

    def test_g13_embedding_timeout_returns_503_closes_failed_unknown_and_blocks_replay(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_embed = AsyncMock(side_effect=TimeoutError("embedding timeout"))
        responses, fake_db = self._post_g13_ingest(
            monkeypatch, "run-g13", create_embedding_mock=mock_embed, replay=True
        )

        assert responses[0].status_code == 503
        assert responses[1].status_code == 409
        assert mock_embed.await_count == 1
        row = fake_db.rows[("ingest", "run-g13", "b-1")]
        assert row["status"] == "failed"
        assert row["response"]["has_unknown_side_effect"] is True
        assert row["response"]["failed"] == 1

    @pytest.mark.parametrize(
        "raw_judge,expected_code",
        [
            ("", "judge_empty_response"),
            ("   ", "judge_empty_response"),
            ("not json at all", "judge_non_object_json"),
            ('{"confidence": 0.9}', "judge_missing_category"),
            ('{"category": "Z", "confidence": 0.9}', "judge_unknown_category"),
            ('[{"category": "A", "confidence": 0.9}]', "judge_non_object_json"),
            ('{"category": "A", "confidence": NaN}', "judge_invalid_confidence"),
            ('{"category": "A", "confidence": "Infinity"}', "judge_invalid_confidence"),
            ('{"category": "A", "confidence": true}', "judge_invalid_confidence"),
            ('{"category": "A", "confidence": 1.5}', "judge_invalid_confidence"),
        ],
    )
    def test_g13_judge_technical_failure_returns_503_not_business_x(
        self, monkeypatch: pytest.MonkeyPatch, raw_judge: str, expected_code: str
    ) -> None:
        mock_llm = AsyncMock(return_value=raw_judge)
        responses, fake_db = self._post_g13_ingest(
            monkeypatch,
            "run-g13-judge",
            create_embedding_mock=AsyncMock(return_value=[1.0, 0.0]),
            llm_mock=mock_llm,
            replay=True,
        )

        assert responses[0].status_code == 503
        assert responses[1].status_code == 409
        assert mock_llm.await_count == 1
        row = fake_db.rows[("ingest", "run-g13-judge", "b-1")]
        assert row["status"] == "failed"
        assert row["response"]["error_code"] == expected_code
        assert row["response"]["has_unknown_side_effect"] is True
        assert row["response"]["model_usage"]["usage_confirmed"] is False
        assert row["response"]["model_usage"]["cost_usd"] is None
        assert raw_judge.strip() == "" or raw_judge not in responses[0].text

    def test_g13_valid_judge_x_returns_200_zero_saved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = AsyncMock(return_value='{"category": "X", "confidence": 0.9, "reason": "Not a fit"}')
        responses, fake_db = self._post_g13_ingest(
            monkeypatch,
            "run-g13-valid-x",
            create_embedding_mock=AsyncMock(return_value=[1.0, 0.0]),
            llm_mock=mock_llm,
            replay=True,
        )

        assert responses[0].status_code == 200
        assert responses[0].json() == {"status": "success", "received": 1, "saved": 0}
        assert responses[1].status_code == 200
        assert responses[1].json() == responses[0].json()
        assert mock_llm.await_count == 1
        assert fake_db.rows[("ingest", "run-g13-valid-x", "b-1")]["status"] == "completed"
