"""Tests for Phase 7.3.2 P2.1-B (G15): restart recovery, SQLite migration, and blocking guards."""

from __future__ import annotations

import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_client import verify_receipt_protocol  # noqa: E402
from scripts.harvester_config import load_harvester_config  # noqa: E402
from scripts.harvester_receipts import validate_receipt_response  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402

from src.server.services.crawling.clients.job104_client import Job104Crawler, JobData  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from tests.server.lead_replay_helpers import (  # noqa: E402
    FakeSupabase,
    build_replay_env,
    create_app,
    sample_job,
)


class TestMiniSafeReplay:
    @pytest.fixture
    def replay_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
        return build_replay_env(tmp_path, monkeypatch)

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

        cfg = load_harvester_config()
        assert cfg.auto_replay is True

        c = Job104Crawler()
        session = MagicMock()
        session.get.return_value.status_code = 200
        monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(session))
        c._fetch_from_104_sync = MagicMock(return_value=[JobData(title="job", company="test", real_id="a", url="https://example.invalid/a")])
        c._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})
        c.check_job_is_open_sync = MagicMock(return_value=True)

        fake_db = FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)
        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = MagicMock(running=True)
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

        app = create_app()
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
                    await run_harvester(cfg, crawler=c, http_client=client, journal=journal)
                ingest_row = journal.db.execute("SELECT run_id, batch_id FROM batches WHERE action='ingest'").fetchone()
                assert ingest_row[0] == journal.run_id
                assert str(uuid.UUID(ingest_row[1])) == ingest_row[1]
                journal.db.close()

                drop_downstream = False
                journal = HarvestJournal(journal_path)
                res = await run_harvester(cfg, crawler=c, http_client=client, journal=journal)
                assert res["status"] == "success"
                assert res["saved"] == 1
                assert res["downstream_triggered"] is True
                journal.db.close()

        assert mock_scheduler.trigger_lead_downstream_events.call_count == 1

    @pytest.mark.asyncio
    async def test_pending_blocks_and_wrong_key_rejected(self, replay_env: SimpleNamespace) -> None:
        fake_db = FakeSupabase()
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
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
        journal.save(JobData.model_validate(job))
        journal.sending({"run_id": "run-p", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        app = create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="POST still pending on server"):
                    await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
            with pytest.raises(RuntimeError, match="unresolved batch run_id mismatch"):
                await reconcile_unresolved_posts(
                    journal, "http://testserver", "test-only", expected_run_id="other-run", http_client=client
                )
        journal.db.close()

    @pytest.mark.asyncio
    async def test_wrong_counts_and_contradictory_not_found_rejected(self, replay_env: SimpleNamespace) -> None:
        with pytest.raises(ValueError, match="Invalid ingest response"):
            validate_receipt_response("ingest", {"status": "success", "received": 1, "saved": 2}, expected_received=1)
        with pytest.raises(ValueError, match="Invalid ingest response"):
            validate_receipt_response("ingest", {"status": "success", "received": 2, "saved": 1}, expected_received=1)

        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
        journal.save(JobData.model_validate(job))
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
                await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        journal.db.close()

    @pytest.mark.asyncio
    async def test_503_404_and_pending_then_not_found_blocked(self, replay_env: SimpleNamespace) -> None:
        journal = HarvestJournal(replay_env.journal_path)
        journal.begin(replay_env.config)
        journal.page("one", 1)
        job = sample_job()
        canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]
        journal.save(JobData.model_validate(job))
        batch_pk = journal.sending({"run_id": "run-blk", "batch_id": "b-1", "jobs": canonical_jobs}, action="ingest")

        paths: list[str] = []

        async def record_path(request: httpx.Request) -> None:
            paths.append(request.url.path)

        hooks = {"request": [record_path]}
        for code in (404, 503):
            async with httpx.AsyncClient(
                event_hooks=hooks,
                transport=httpx.MockTransport(lambda _req, c=code: httpx.Response(c)),
                base_url="http://testserver",
            ) as client:
                with pytest.raises(RuntimeError, match=f"HTTP {code}"):
                    await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)

        fake_db = FakeSupabase()
        fake_db.rows[("ingest", "run-blk", "b-1")] = {
            "action": "ingest",
            "run_id": "run-blk",
            "batch_id": "b-1",
            "payload_hash": compute_payload_hash(canonical_jobs),
            "status": "pending",
            "response": None,
        }
        app = create_app()
        async with httpx.AsyncClient(event_hooks=hooks, transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="POST still pending"):
                    await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
            assert journal.db.execute("SELECT replay_blocked FROM batches WHERE id=?", (batch_pk,)).fetchone()[0] == 1

            fake_db.rows.clear()
            with patch("src.server.utils.get_supabase_client", return_value=fake_db):
                with pytest.raises(RuntimeError, match="Replay blocked"):
                    await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
        assert paths and set(paths) == {"/internal/leads/receipt-status"}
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
                await verify_receipt_protocol("http://testserver", "test-only", http_client=client)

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
            return_value=[JobData(title="job", company="test", real_id="a", url="https://example.invalid/a")]
        )
        replay_env.crawler._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})

        fake_db = FakeSupabase()
        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(side_effect=LeadTriageError("triage failed"))
        app = create_app()

        with (
            patch("src.server.utils.get_supabase_client", return_value=fake_db),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                journal = HarvestJournal(replay_env.journal_path)
                with pytest.raises(httpx.HTTPStatusError) as exc_info:
                    await run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
                assert exc_info.value.response.status_code == 503
                assert journal.db.execute("SELECT replay_blocked FROM batches WHERE action='ingest'").fetchone()[0] == 1
                journal.db.close()

                fake_db.rows.clear()
                journal = HarvestJournal(replay_env.journal_path)
                with pytest.raises(RuntimeError, match="Replay blocked"):
                    await run_harvester(replay_env.config, crawler=replay_env.crawler, http_client=client, journal=journal)
                journal.db.close()
