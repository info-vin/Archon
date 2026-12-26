"""Tests for Phase 7.3.2 P2.1-B (G15): receipt-status query & safe Mini replay."""

from __future__ import annotations

import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from scripts.harvest_journal import HarvestJournal

from scripts import grok_vm_lead_harvester as h
from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.services.lead_receipts import (
    DOWNSTREAM_BATCH_ID,
    build_downstream_receipt_payload,
    compute_payload_hash,
)


def _create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


def _sample_job(url: str = "https://www.104.com.tw/job/8abcd") -> dict[str, Any]:
    return {
        "title": "AI Automation Engineer",
        "company": "Acme Corp",
        "location": "台北市大安區",
        "url": url,
        "description": "Build LLM agents and workflow automation.",
        "source": "104",
        "keyword": "AI",
    }


class _FakeQuery:
    def __init__(self, store: dict[tuple[str, str, str], dict[str, Any]]) -> None:
        self._store = store
        self._op: str = "select"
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

    def execute(self) -> SimpleNamespace:
        if self._op == "insert":
            key = (self._payload["action"], self._payload["run_id"], self._payload["batch_id"])
            self._store[key] = dict(self._payload)
            return SimpleNamespace(data=[dict(self._payload)])
        if self._op == "update":
            key = (self._filters["action"], self._filters["run_id"], self._filters["batch_id"])
            row = self._store.get(key)
            if not row:
                return SimpleNamespace(data=[])
            row.update(self._payload)
            return SimpleNamespace(data=[dict(row)])
        key = (
            self._filters["action"],
            self._filters["run_id"],
            self._filters["batch_id"],
        )
        row = self._store.get(key)
        return SimpleNamespace(data=[dict(row)] if row else [])


class _FakeSupabase:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict[str, Any]] = {}

    def table(self, name: str) -> Any:
        if name == "lead_receipts":
            return _FakeQuery(self.rows)
        empty = MagicMock()
        empty.select.return_value = empty
        empty.eq.return_value = empty
        empty.limit.return_value = empty
        empty.order.return_value = empty
        empty.range.return_value = empty
        empty.execute.return_value = SimpleNamespace(data=[])
        return empty


class TestReceiptStatusEndpoint:
    def test_receipt_status_auth_and_validation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        client = TestClient(_create_app())
        assert client.post("/internal/leads/receipt-status", json={}).status_code == 401
        assert (
            client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "wrong"},
                json={"action": "trigger-downstream", "run_id": "r1"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"action": "ingest", "run_id": "r1"},
            ).status_code
            == 422
        )

    def test_receipt_status_not_found_pending_completed_and_conflict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        fake_db = _FakeSupabase()
        client = TestClient(_create_app())
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        payload_hash = compute_payload_hash(canonical_jobs)

        with patch("src.server.utils.get_supabase_client", return_value=fake_db):
            r_nf = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"action": "ingest", "run_id": "r1", "batch_id": "b1", "jobs": [job]},
            )
            assert r_nf.status_code == 200
            assert r_nf.json()["protocol_version"] == "lead-receipts-v1"
            assert r_nf.json()["status"] == "not_found"

            fake_db.rows[("ingest", "r1", "b1")] = {
                "action": "ingest",
                "run_id": "r1",
                "batch_id": "b1",
                "payload_hash": payload_hash,
                "status": "pending",
                "response": None,
            }
            r_pend = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"action": "ingest", "run_id": "r1", "batch_id": "b1", "jobs": [job]},
            )
            assert r_pend.status_code == 200
            assert r_pend.json()["status"] == "pending"
            assert r_pend.json()["response"] is None

            fake_db.rows[("ingest", "r1", "b1")]["status"] = "completed"
            fake_db.rows[("ingest", "r1", "b1")]["response"] = {"status": "success", "received": 1, "saved": 1}
            r_comp = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"action": "ingest", "run_id": "r1", "batch_id": "b1", "jobs": [job]},
            )
            assert r_comp.status_code == 200
            assert r_comp.json()["status"] == "completed"
            assert r_comp.json()["response"] == {"status": "success", "received": 1, "saved": 1}

            r_conf = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={
                    "action": "ingest",
                    "run_id": "r1",
                    "batch_id": "b1",
                    "jobs": [_sample_job("https://www.104.com.tw/job/99999")],
                },
            )
            assert r_conf.status_code == 409

            ds_hash = compute_payload_hash(build_downstream_receipt_payload("r1"))
            fake_db.rows[("trigger-downstream", "r1", DOWNSTREAM_BATCH_ID)] = {
                "action": "trigger-downstream",
                "run_id": "r1",
                "batch_id": DOWNSTREAM_BATCH_ID,
                "payload_hash": ds_hash,
                "status": "completed",
                "response": {"status": "triggered", "triggered": ["alice_sales_radar"]},
            }
            r_ds = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "secret-token"},
                json={"action": "trigger-downstream", "run_id": "r1"},
            )
            assert r_ds.status_code == 200
            assert r_ds.json()["status"] == "completed"
            assert r_ds.json()["batch_id"] == DOWNSTREAM_BATCH_ID


class TestMiniSafeReplay:
    @pytest.fixture
    def replay_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
        monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
        cfg = SimpleNamespace(
            api_url="http://testserver",
            internal_token="test-only",
            keywords=["one"],
            area_codes="",
            limit=2,
            max_pages=1,
            max_total=2,
            batch_size=1,
            ingest_timeout_secs=5,
            delay_min=0,
            delay_max=0,
            dry_run=False,
            auto_replay=True,
            max_replay_retries=1,
        )
        c = h.Job104Crawler()
        session = MagicMock()
        session.get.return_value.status_code = 200
        monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(session))
        c.check_job_is_open_sync = MagicMock(return_value=True)
        return SimpleNamespace(config=cfg, crawler=c, journal_path=tmp_path / "journal")

    @pytest.mark.asyncio
    async def test_old_hf_404_blocks_before_first_send(self, replay_env: SimpleNamespace) -> None:
        app = FastAPI()
        journal = HarvestJournal(replay_env.journal_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with pytest.raises(RuntimeError, match="does not support lead-receipts-v1 protocol"):
                await h.run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_completed_reconciles_without_resending(self, replay_env: SimpleNamespace) -> None:
        fake_db = _FakeSupabase()
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        fake_db.rows[("ingest", "run-1", "b-1")] = {
            "action": "ingest",
            "run_id": "run-1",
            "batch_id": "b-1",
            "payload_hash": compute_payload_hash(canonical_jobs),
            "status": "completed",
            "response": {"status": "success", "received": 1, "saved": 1},
        }
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        journal.save(h.JobData.model_validate(job))
        journal.sending({"run_id": "run-1", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        app = _create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        assert journal.totals() == {"received": 1, "saved": 1}
        journal.db.close()

    @pytest.mark.asyncio
    async def test_not_found_replays_once_and_persists_retry_limit(self, replay_env: SimpleNamespace) -> None:
        fake_db = _FakeSupabase()
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        journal.save(h.JobData.model_validate(job))
        batch_pk = journal.sending({"run_id": "run-2", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)
        app = _create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with (
                patch("src.server.utils.get_supabase_client", return_value=fake_db),
                patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
            ):
                await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        assert journal.totals() == {"received": 1, "saved": 1}
        assert journal.db.execute("SELECT retry_count FROM batches WHERE id=?", (batch_pk,)).fetchone()[0] == 1

        # Simulate another unresolved batch that already hit retry_count == 1
        journal.db.execute("UPDATE batches SET response=NULL WHERE id=?", (batch_pk,))
        journal.db.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                fake_db.rows.clear()
                with pytest.raises(RuntimeError, match="Replay retry limit exhausted"):
                    await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_legacy_and_mark_closed_never_replayed(self, replay_env: SimpleNamespace) -> None:
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = _sample_job()
        journal.save(h.JobData.model_validate(job))
        journal.sending({"jobs": [job]}, action="ingest")
        with pytest.raises(RuntimeError, match="legacy batch without run_id/batch_id"):
            await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only")
        journal.db.close()

        journal2 = HarvestJournal(replay_env.journal_path.parent / "journal2")
        journal2.begin(replay_env.config)
        journal2.sending({"run_id": "r1", "batch_id": "b1", "closed_urls": ["https://a"]}, action="mark-closed")
        with pytest.raises(RuntimeError, match="unsupported replay action mark-closed"):
            await h.reconcile_unresolved_posts(journal2, "http://testserver", "test-only")
        journal2.db.close()

    def test_load_harvester_config_auto_replay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
        monkeypatch.setenv("GROK_HARVESTER_KEYWORDS", "AI")
        monkeypatch.delenv("HARVESTER_AUTO_REPLAY", raising=False)
        assert h.load_harvester_config().auto_replay is False

        monkeypatch.setenv("HARVESTER_AUTO_REPLAY", "true")
        assert h.load_harvester_config().auto_replay is True

        monkeypatch.setenv("HARVESTER_AUTO_REPLAY", "maybe")
        with pytest.raises(ValueError, match="HARVESTER_AUTO_REPLAY"):
            h.load_harvester_config()

    @pytest.mark.asyncio
    async def test_e2e_run_harvester_load_config_downstream_completed_on_restart(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import uuid

        monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
        monkeypatch.setenv("GROK_HARVESTER_KEYWORDS", "one")
        monkeypatch.setenv("HARVESTER_AUTO_REPLAY", "true")
        monkeypatch.setenv("HARVESTER_LIMIT", "1")
        monkeypatch.setenv("HARVESTER_MAX_PAGES", "1")
        monkeypatch.setenv("HARVESTER_BATCH_SIZE", "1")
        monkeypatch.setenv("HARVESTER_INGEST_TIMEOUT_SECS", "5")
        monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

        cfg = h.load_harvester_config()
        assert cfg.auto_replay is True

        c = h.Job104Crawler()
        session = MagicMock()
        session.get.return_value.status_code = 200
        monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(session))
        c._fetch_from_104_sync = MagicMock(return_value=[h.JobData(title="job", company="test", real_id="a", url="https://example.invalid/a")])
        c._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})
        c.check_job_is_open_sync = MagicMock(return_value=True)

        fake_db = _FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)
        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = MagicMock(running=True)
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

        app = _create_app()
        asgi_transport = httpx.ASGITransport(app=app)
        drop_downstream = True

        async def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/internal/leads/trigger-downstream" and drop_downstream:
                await asgi_transport.handle_async_request(request)
                raise httpx.ReadTimeout("lost downstream response")
            return await asgi_transport.handle_async_request(request)

        journal_path = tmp_path / "journal"
        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
            patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        ):
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler), base_url="http://testserver") as client:
                journal = HarvestJournal(journal_path)
                with pytest.raises(httpx.ReadTimeout):
                    await h.run_harvester(cfg, crawler=c, http_client=client, journal=journal)
                ingest_row = journal.db.execute("SELECT run_id, batch_id FROM batches WHERE action='ingest'").fetchone()
                assert ingest_row[0] == journal.run_id
                assert str(uuid.UUID(ingest_row[1])) == ingest_row[1]
                journal.db.close()

                drop_downstream = False
                journal = HarvestJournal(journal_path)
                res = await h.run_harvester(cfg, crawler=c, http_client=client, journal=journal)
                assert res["status"] == "success"
                assert res["saved"] == 1
                assert res["downstream_triggered"] is True
                journal.db.close()

        assert mock_scheduler.trigger_lead_downstream_events.call_count == 1

    @pytest.mark.asyncio
    async def test_pending_blocks_and_wrong_key_rejected(self, replay_env: SimpleNamespace) -> None:
        fake_db = _FakeSupabase()
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        fake_db.rows[("ingest", "run-p", "b-1")] = {
            "action": "ingest",
            "run_id": "run-p",
            "batch_id": "b-1",
            "payload_hash": compute_payload_hash(canonical_jobs),
            "status": "pending",
            "response": None,
        }
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        journal.save(h.JobData.model_validate(job))
        journal.sending({"run_id": "run-p", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        app = _create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="POST still pending on server"):
                    await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
            with pytest.raises(RuntimeError, match="unresolved batch run_id mismatch"):
                await h.reconcile_unresolved_posts(
                    journal, "http://testserver", "test-only", expected_run_id="other-run", http_client=client
                )
        journal.db.close()

    @pytest.mark.asyncio
    async def test_wrong_counts_and_contradictory_not_found_rejected(self, replay_env: SimpleNamespace) -> None:
        with pytest.raises(ValueError, match="Invalid ingest response"):
            h._validate_receipt_response("ingest", {"status": "success", "received": 1, "saved": 2}, expected_received=1)
        with pytest.raises(ValueError, match="Invalid ingest response"):
            h._validate_receipt_response("ingest", {"status": "success", "received": 2, "saved": 1}, expected_received=1)

        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        journal.save(h.JobData.model_validate(job))
        journal.sending({"run_id": "run-c", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        def _bad_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "protocol_version": "lead-receipts-v1",
                    "status": "not_found",
                    "action": "ingest",
                    "run_id": "run-c",
                    "batch_id": "b-1",
                    "response": {"status": "success", "received": 1, "saved": 1},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_bad_handler), base_url="http://testserver") as client:
            with pytest.raises(RuntimeError, match="Contradictory not_found"):
                await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_503_404_and_pending_then_not_found_blocked(self, replay_env: SimpleNamespace) -> None:
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = _sample_job()
        canonical_jobs = [h.JobData.model_validate(job).model_dump(mode="json")]
        journal.save(h.JobData.model_validate(job))
        batch_pk = journal.sending({"run_id": "run-blk", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        for code in (404, 503):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req, c=code: httpx.Response(c)),
                base_url="http://testserver",
            ) as client:
                with pytest.raises(RuntimeError, match=f"HTTP {code}"):
                    await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)

        fake_db = _FakeSupabase()
        fake_db.rows[("ingest", "run-blk", "b-1")] = {
            "action": "ingest",
            "run_id": "run-blk",
            "batch_id": "b-1",
            "payload_hash": compute_payload_hash(canonical_jobs),
            "status": "pending",
            "response": None,
        }
        app = _create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="POST still pending"):
                    await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
            assert journal.db.execute("SELECT replay_blocked FROM batches WHERE id=?", (batch_pk,)).fetchone()[0] == 1

            fake_db.rows.clear()
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="Replay blocked"):
                    await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        journal.db.close()

    def test_legacy_sqlite_migration_adds_replay_columns(self, tmp_path: Path) -> None:
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE runs(day TEXT PRIMARY KEY, config TEXT NOT NULL, finished INTEGER DEFAULT 0);
            CREATE TABLE pages(day TEXT, keyword TEXT, page INTEGER, listing TEXT, done INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(day, keyword, page));
            CREATE TABLE items(day TEXT, url TEXT, detail TEXT NOT NULL, batch INTEGER, PRIMARY KEY(day,url));
            CREATE TABLE batches(id INTEGER PRIMARY KEY, day TEXT, action TEXT NOT NULL, payload TEXT NOT NULL, response TEXT);
            """
        )
        conn.close()

        journal = HarvestJournal(db_path)
        batch_cols = {r[1] for r in journal.db.execute("PRAGMA table_info(batches)")}
        assert {"run_id", "batch_id", "retry_count", "replay_blocked"} <= batch_cols
        run_cols = {r[1] for r in journal.db.execute("PRAGMA table_info(runs)")}
        assert "run_id" in run_cols
        journal.db.close()

    @pytest.mark.asyncio
    async def test_probe_wrong_key_and_cross_day_recovery(self, replay_env: SimpleNamespace) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "protocol_version": "lead-receipts-v1",
                        "status": "not_found",
                        "action": "ingest",
                        "run_id": "protocol-probe",
                        "batch_id": "default",
                        "response": None,
                    },
                )
            ),
            base_url="http://testserver",
        ) as client:
            with pytest.raises(RuntimeError, match="does not support lead-receipts-v1 protocol"):
                await h.verify_receipt_protocol("http://testserver", "test-only", http_client=client)

        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        yesterday_run = journal.run_id
        journal.db.execute("UPDATE runs SET day='2026-12-24' WHERE day=?", (journal.day,))
        journal.db.commit()
        journal.db.close()

        journal2 = HarvestJournal(replay_env.journal_path)
        assert journal2.begin(replay_env.config) is True
        assert journal2.day == "2026-12-24"
        assert journal2.run_id == yesterday_run
        journal2.db.close()

    @pytest.mark.asyncio
    async def test_first_ingest_503_blocks_subsequent_not_found_replay(self, replay_env: SimpleNamespace) -> None:
        from src.server.services.job_board_service import LeadTriageError

        replay_env.crawler._fetch_from_104_sync = MagicMock(
            return_value=[h.JobData(title="job", company="test", real_id="a", url="https://example.invalid/a")]
        )
        replay_env.crawler._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})

        fake_db = _FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(side_effect=LeadTriageError("triage failed"))
        app = _create_app()

        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                journal = HarvestJournal(replay_env.journal_path)
                with pytest.raises(httpx.HTTPStatusError) as exc_info:
                    await h.run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
                assert exc_info.value.response.status_code == 503
                assert journal.db.execute("SELECT replay_blocked FROM batches WHERE action='ingest'").fetchone()[0] == 1
                journal.db.close()

                fake_db.rows.clear()
                journal = HarvestJournal(replay_env.journal_path)
                with pytest.raises(RuntimeError, match="Replay blocked"):
                    await h.run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
                journal.db.close()
