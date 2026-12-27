"""Tests for T07 (safe DB refusal diagnostics) and T08 (mini harvester probe classification & 503 fail-fast)."""

from __future__ import annotations

import hashlib
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_client import (  # noqa: E402
    ReceiptProbeAuthError,
    ReceiptProbeProtocolError,
    ReceiptProbeRateLimitError,
    ReceiptProbeUnavailableError,
    verify_receipt_protocol,
)

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.repositories.lead_receipt_repository import LeadReceiptUnavailableError  # noqa: E402
from src.server.services.lead_receipts import log_receipt_store_failure  # noqa: E402
from tests.server.lead_replay_helpers import build_replay_env, create_app, sample_job  # noqa: E402

_SECRET_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJyb2xlIjoiYXV0aGVudGljYXRlZCJ9.supersecret"
_SECRET_KEY = "sb_" + "secret" + "_must_never_leak_999"
_SECRET_INTERNAL = "INTERNAL_SECRET_TOKEN_DO_NOT_LOG"
_SECRET_PAYLOAD = "SENSITIVE_JOB_DESCRIPTION_PAYLOAD_777"


def _broken_db_raising(exc: Exception) -> MagicMock:
    db = MagicMock()
    query = MagicMock()
    query.select.return_value = query
    query.insert.return_value = query
    query.eq.return_value = query
    query.order.return_value = query
    query.range.return_value = query
    query.execute.side_effect = exc
    db.table.return_value = query
    return db


class TestT07ReceiptStoreDiagnostics:
    """T07: lead_receipts and lead_receipt_audit log safe diagnostics with exc_info, code, operation, no leaks."""

    def test_t07_42501_permission_denied_logged_with_exc_info_code_and_operation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", _SECRET_INTERNAL)
        perm_err = APIError({"code": "42501", "message": "permission denied for table lead_receipts"})
        broken_db = _broken_db_raising(perm_err)
        client = TestClient(create_app())
        job = sample_job()
        job["description"] = _SECRET_PAYLOAD

        with (
            patch("src.server.utils.get_supabase_client", return_value=broken_db),
            caplog.at_level(logging.ERROR),
        ):
            r_status = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: _SECRET_INTERNAL},
                json={"action": "ingest", "run_id": "run-t07", "batch_id": "b-1", "jobs": [job]},
            )
            r_ingest = client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: _SECRET_INTERNAL},
                json={"run_id": "run-t07", "batch_id": "b-1", "jobs": [job]},
            )
            r_audit = client.get(
                "/internal/leads/run-audit/run-t07",
                headers={INTERNAL_HEADER: _SECRET_INTERNAL},
            )

        assert r_status.status_code == 503
        assert r_ingest.status_code == 503
        assert r_audit.status_code == 503
        for resp in (r_status, r_ingest, r_audit):
            assert _SECRET_PAYLOAD not in resp.text
            assert _SECRET_INTERNAL not in resp.text
            assert "42501" not in resp.text

        error_records = [rec for rec in caplog.records if rec.levelno >= logging.ERROR]
        messages = [rec.getMessage() for rec in error_records]
        assert any("operation=get_receipt" in m and "error_code=42501" in m for m in messages), messages
        assert any("operation=claim_receipt" in m and "error_code=42501" in m for m in messages), messages
        assert any("operation=list_run_receipts" in m and "error_code=42501" in m for m in messages), messages
        assert all(rec.exc_info is not None for rec in error_records if "operation=" in rec.getMessage())
        assert _SECRET_PAYLOAD not in caplog.text
        assert _SECRET_INTERNAL not in caplog.text

    def test_t07_embedded_secrets_redacted_while_preserving_exc_info_and_code(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", _SECRET_INTERNAL)
        json_password = "json-password-secret-42"
        json_job_plaintext = "CONFIDENTIAL_JOBS_ROW_PLAINTEXT_88"
        leaky_err = APIError(
            {
                "code": "42501",
                "message": (
                    f'denied Authorization=Bearer {_SECRET_JWT} apikey={_SECRET_KEY} '
                    f'{{"password": "{json_password}", "jobs": [{{"description": "{json_job_plaintext}"}}]}}'
                ),
            }
        )
        broken_db = _broken_db_raising(leaky_err)
        client = TestClient(create_app())

        with (
            patch("src.server.utils.get_supabase_client", return_value=broken_db),
            caplog.at_level(logging.ERROR),
        ):
            r_status = client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: _SECRET_INTERNAL},
                json={"action": "trigger-downstream", "run_id": "run-t07-redact"},
            )
            r_audit = client.get(
                "/internal/leads/run-audit/run-t07-redact",
                headers={INTERNAL_HEADER: _SECRET_INTERNAL},
            )

        assert r_status.status_code == 503
        assert r_audit.status_code == 503
        for leaked in (_SECRET_JWT, _SECRET_KEY, _SECRET_INTERNAL, json_password, json_job_plaintext):
            assert leaked not in caplog.text
            assert leaked not in r_status.text
            assert leaked not in r_audit.text
        diag_records = [r for r in caplog.records if "operation=" in r.getMessage()]
        assert len(diag_records) >= 2
        for rec in diag_records:
            assert rec.exc_info is not None
            _, exc_val, exc_tb = rec.exc_info
            assert exc_tb is not None
            assert exc_val is not None
            assert exc_val.__cause__ is None
            assert exc_val.__context__ is None
            assert "error_type=APIError" in rec.getMessage()
            assert "error_code=42501" in rec.getMessage()
            assert "operation=" in rec.getMessage()

    def test_t07_cr04_db_42501_with_outer_value_error_context_reports_db_type(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """CR04: DB 42501 wrapped inside an unrelated outer ValueError context must report APIError, not ValueError."""
        captured: Exception | None = None
        try:
            try:
                raise ValueError("unrelated outer parser error")
            except ValueError:
                try:
                    raise APIError({"code": "42501", "message": "permission denied for table lead_receipts"})
                except APIError as db_err:
                    raise LeadReceiptUnavailableError("Failed to query lead receipt") from db_err
        except LeadReceiptUnavailableError as wrapped:
            captured = wrapped

        assert captured is not None
        with caplog.at_level(logging.ERROR):
            log_receipt_store_failure(
                operation="get_receipt",
                action="ingest",
                run_id="run-cr04",
                batch_id="batch-cr04",
                exc=captured,
            )

        recs = [r for r in caplog.records if "operation=get_receipt" in r.getMessage()]
        assert len(recs) == 1
        msg = recs[0].getMessage()
        assert "error_type=APIError" in msg
        assert "error_code=42501" in msg
        assert "ValueError" not in msg
        assert "unrelated outer parser error" not in caplog.text

    def test_t07_cr05_run_and_batch_ids_summarized_without_raw_text_or_control_chars(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """CR05: Arbitrary run_id/batch_id strings and control chars are summarized via digest, never logged raw."""
        raw_run_id = "RAW_RUN_SECRET\r\nFAKE_LOG\x1b[31m"
        raw_batch_id = "RAW_BATCH_SECRET\nINJECTED\x00"
        expected_run_digest = hashlib.sha256(raw_run_id.encode("utf-8")).hexdigest()[:12]
        expected_batch_digest = hashlib.sha256(raw_batch_id.encode("utf-8")).hexdigest()[:12]
        err = APIError({"code": "42501", "message": "denied"})

        with caplog.at_level(logging.ERROR):
            log_receipt_store_failure(
                operation="get_receipt",
                action="ingest",
                run_id=raw_run_id,
                batch_id=raw_batch_id,
                exc=err,
            )

        recs = [r for r in caplog.records if "operation=get_receipt" in r.getMessage()]
        assert len(recs) == 1
        msg = recs[0].getMessage()
        assert f"run_id=sha256:{expected_run_digest}(len={len(raw_run_id)})" in msg
        assert f"batch_id=sha256:{expected_batch_digest}(len={len(raw_batch_id)})" in msg
        for forbidden in ("RAW_RUN_SECRET", "RAW_BATCH_SECRET", "FAKE_LOG", "INJECTED", "\r", "\n", "\x1b", "\x00"):
            assert forbidden not in msg
        for forbidden_raw in ("RAW_RUN_SECRET", "RAW_BATCH_SECRET", "FAKE_LOG", "INJECTED", "\r", "\x1b", "\x00"):
            assert forbidden_raw not in caplog.text


class TestT08HarvesterProbeClassificationAndFailFast:
    """T08: verify_receipt_protocol distinguishes 503/auth/protocol errors and run_harvester stops fast on 503."""

    @pytest.mark.asyncio
    async def test_t08_verify_receipt_protocol_distinguishes_503_auth_and_protocol(self) -> None:
        # 503 -> unavailable (fail fast, 1 request, not protocol mismatch)
        calls_503 = 0

        def _h503(_req: httpx.Request) -> httpx.Response:
            nonlocal calls_503
            calls_503 += 1
            return httpx.Response(503, json={"detail": "Lead receipt store unavailable"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_h503), base_url="http://testserver") as client:
            with pytest.raises(ReceiptProbeUnavailableError, match="503") as exc503:
                await verify_receipt_protocol("http://testserver", "tok", http_client=client)
            assert isinstance(exc503.value, RuntimeError)
            assert "does not support" not in str(exc503.value).lower()
        assert calls_503 == 1

        # 401 and 403 -> auth/permission error (fail fast, 1 request each)
        for status_code in (401, 403):
            calls_auth = 0

            def _hauth(_req: httpx.Request, code: int = status_code) -> httpx.Response:
                nonlocal calls_auth
                calls_auth += 1
                return httpx.Response(code, json={"detail": "forbidden"})

            async with httpx.AsyncClient(transport=httpx.MockTransport(_hauth), base_url="http://testserver") as client:
                with pytest.raises(ReceiptProbeAuthError, match=str(status_code)) as exc_auth:
                    await verify_receipt_protocol("http://testserver", "tok", http_client=client)
                assert isinstance(exc_auth.value, RuntimeError)
                assert "does not support" not in str(exc_auth.value).lower()
            assert calls_auth == 1

        # 429 -> explicit rate limit error (fail fast, 1 request, not protocol mismatch)
        calls_429 = 0

        def _h429(_req: httpx.Request) -> httpx.Response:
            nonlocal calls_429
            calls_429 += 1
            return httpx.Response(429, json={"detail": "rate limited"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_h429), base_url="http://testserver") as client:
            with pytest.raises(ReceiptProbeRateLimitError, match="429") as exc429:
                await verify_receipt_protocol("http://testserver", "tok", http_client=client)
            assert isinstance(exc429.value, RuntimeError)
            assert "does not support" not in str(exc429.value).lower()
        assert calls_429 == 1

        # 404 and non-JSON 200 -> protocol unsupported (fail fast, 1 request each)
        for response in (httpx.Response(404), httpx.Response(200, text="<html>not json</html>")):
            calls_proto = 0

            def _hproto(_req: httpx.Request, resp: httpx.Response = response) -> httpx.Response:
                nonlocal calls_proto
                calls_proto += 1
                return resp

            async with httpx.AsyncClient(transport=httpx.MockTransport(_hproto), base_url="http://testserver") as client:
                with pytest.raises(ReceiptProbeProtocolError, match="does not support lead-receipts-v1 protocol"):
                    await verify_receipt_protocol("http://testserver", "tok", http_client=client)
            assert calls_proto == 1

    @pytest.mark.asyncio
    async def test_t08_run_harvester_stops_immediately_on_probe_503(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env = build_replay_env(tmp_path, monkeypatch)
        env.crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("crawler must not run on probe 503"))
        journal = HarvestJournal(env.journal_path)
        requested_paths: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            requested_paths.append(request.url.path)
            return httpx.Response(503, json={"detail": "Lead receipt store unavailable"})

        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler), base_url="http://testserver") as client:
                with pytest.raises(ReceiptProbeUnavailableError, match="503"):
                    await run_harvester(env.config, crawler=env.crawler, http_client=client, journal=journal)
        finally:
            journal.db.close()

        assert requested_paths == ["/internal/leads/receipt-status"]
        assert env.crawler._fetch_from_104_sync.call_count == 0

    @pytest.mark.asyncio
    async def test_t08_cr03_run_harvester_stops_immediately_on_probe_429(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env = build_replay_env(tmp_path, monkeypatch)
        env.crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("crawler must not run on probe 429"))
        journal = HarvestJournal(env.journal_path)
        requested_paths: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            requested_paths.append(request.url.path)
            return httpx.Response(429, json={"detail": "rate limited"})

        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler), base_url="http://testserver") as client:
                with pytest.raises(ReceiptProbeRateLimitError, match="429"):
                    await run_harvester(env.config, crawler=env.crawler, http_client=client, journal=journal)
        finally:
            journal.db.close()

        assert requested_paths == ["/internal/leads/receipt-status"]
        assert env.crawler._fetch_from_104_sync.call_count == 0
