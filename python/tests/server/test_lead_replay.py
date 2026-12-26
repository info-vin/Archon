"""Tests for Phase 7.3.2 P2.1-B (G15): receipt-status query & safe Mini replay."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_config import load_harvester_config  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402
from src.server.services.lead_receipts import (  # noqa: E402
    DOWNSTREAM_BATCH_ID,
    build_downstream_receipt_payload,
    compute_payload_hash,
)
from tests.server.lead_replay_helpers import (  # noqa: E402
    FakeSupabase,
    build_replay_env,
    create_app,
    sample_job,
)


class TestReceiptStatusEndpoint:
    def test_receipt_status_auth_and_validation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-token")
        client = TestClient(create_app())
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
        fake_db = FakeSupabase()
        client = TestClient(create_app())
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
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
                    "jobs": [sample_job("https://www.104.com.tw/job/99999")],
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
        return build_replay_env(tmp_path, monkeypatch)

    @pytest.mark.asyncio
    async def test_old_hf_404_blocks_before_first_send(self, replay_env: SimpleNamespace) -> None:
        app = FastAPI()
        journal = HarvestJournal(replay_env.journal_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with pytest.raises(RuntimeError, match="does not support lead-receipts-v1 protocol"):
                await run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_completed_reconciles_without_resending(self, replay_env: SimpleNamespace) -> None:
        fake_db = FakeSupabase()
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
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
        journal.save(JobData.model_validate(job))
        journal.sending({"run_id": "run-1", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        app = create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        assert journal.totals() == {"received": 1, "saved": 1}
        journal.db.close()

    @pytest.mark.asyncio
    async def test_not_found_replays_once_and_persists_retry_limit(self, replay_env: SimpleNamespace) -> None:
        fake_db = FakeSupabase()
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        journal.save(JobData.model_validate(job))
        batch_pk = journal.sending({"run_id": "run-2", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)
        app = create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with (
                patch("src.server.utils.get_supabase_client", return_value=fake_db),
                patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
            ):
                await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        assert journal.totals() == {"received": 1, "saved": 1}
        assert journal.db.execute("SELECT retry_count FROM batches WHERE id=?", (batch_pk,)).fetchone()[0] == 1

        journal.db.execute("UPDATE batches SET response=NULL WHERE id=?", (batch_pk,))
        journal.db.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                fake_db.rows.clear()
                with pytest.raises(RuntimeError, match="Replay retry limit exhausted"):
                    await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_legacy_and_mark_closed_never_replayed(self, replay_env: SimpleNamespace) -> None:
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = sample_job()
        journal.save(JobData.model_validate(job))
        journal.sending({"jobs": [job]}, action="ingest")
        with pytest.raises(RuntimeError, match="legacy batch without run_id/batch_id"):
            await reconcile_unresolved_posts(journal, "http://testserver", "test-only")
        journal.db.close()

        journal2 = HarvestJournal(replay_env.journal_path.parent / "journal2")
        journal2.begin(replay_env.config)
        journal2.sending({"run_id": "r1", "batch_id": "b1", "closed_urls": ["https://a"]}, action="mark-closed")
        with pytest.raises(RuntimeError, match="unsupported replay action mark-closed"):
            await reconcile_unresolved_posts(journal2, "http://testserver", "test-only")
        journal2.db.close()

    def test_load_harvester_config_auto_replay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
        monkeypatch.setenv("GROK_HARVESTER_KEYWORDS", "AI")
        monkeypatch.delenv("HARVESTER_AUTO_REPLAY", raising=False)
        assert load_harvester_config().auto_replay is False

        monkeypatch.setenv("HARVESTER_AUTO_REPLAY", "true")
        assert load_harvester_config().auto_replay is True

        monkeypatch.setenv("HARVESTER_AUTO_REPLAY", "maybe")
        with pytest.raises(ValueError, match="HARVESTER_AUTO_REPLAY"):
            load_harvester_config()
