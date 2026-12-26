"""Tests for Phase 7.3.2 P2 explicit pending batch isolation and safe unsent-item resume."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS  # noqa: E402
from scripts.harvester_cli import exit_code_for_result  # noqa: E402
from scripts.harvester_config import (  # noqa: E402
    EXIT_COMPLETED_WITH_PENDING_AUDIT,
    EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT,
)
from scripts.harvester_isolation import isolate_pending_batch, resume_unsent_for_run  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler  # noqa: E402
from tests.server.p2_pending_isolation_helpers import (  # noqa: E402
    make_config,
    make_job,
    seed_20_completed_10_pending_20_unsent,
)


@pytest.mark.asyncio
async def test_isolate_and_resume_unsent_20_completed_10_pending_20_unsent_and_cross_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """20 completed + 10 old pending + 20 unsent: manual isolate -> safe resume -> re-entrant -> cross-day excludes isolated URLs."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path, day="2026-12-25")
    cfg = make_config()

    events: list[tuple[str, str, dict[str, Any] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content.decode()) if request.content else None
        events.append((request.method, path, body))
        if path == "/internal/leads/receipt-status":
            action = body["action"]
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if action == "ingest" and bid == seeded["pending_batch_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": bid,
                        "status": "pending",
                        "response": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": action,
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "not_found",
                    "response": None,
                },
            )
        if path == "/internal/leads/existing-urls":
            return httpx.Response(200, json={"existing_urls": []})
        if path == "/internal/leads/ingest":
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if path == "/internal/leads/trigger-downstream":
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice_sales_radar"]})
        if path == "/internal/leads/active-urls":
            return httpx.Response(200, json={"urls": []})
        raise AssertionError(f"Unexpected endpoint called: {path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        # 1. Before manual isolation, BOTH normal run_harvester and resume_unsent_for_run MUST block
        with pytest.raises(RuntimeError, match="pending on server"):
            await run_harvester(cfg, http_client=client, wait_for_ready=False, journal=journal)
        with pytest.raises(RuntimeError, match="no explicitly isolated pending batch"):
            await resume_unsent_for_run(
                journal, cfg.api_url, cfg.internal_token, run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )

        # 2. Explicit manual isolation checks HF receipt-status (pending + response None) without sending ingest/downstream
        events.clear()
        iso_res = await isolate_pending_batch(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            batch_id=seeded["pending_batch_id"],
            audit_reason="12/26 batch-3 pending on server (9 rejected + 1 judge 503); isolate pending audit",
            http_client=client,
        )
        assert iso_res["status"] == "isolated_pending"
        assert iso_res["response"] is None
        assert iso_res["usage_confirmed"] is False
        assert iso_res["isolated_items"] == 10
        assert [(m, p) for m, p, _ in events] == [("POST", "/internal/leads/receipt-status")]

        # Verify SQLite keeps response IS NULL and inspect_journal separates completed vs isolated_pending vs unsent
        raw_row = journal.db.execute(
            "SELECT response, terminal_status, replay_blocked, isolation_reason FROM batches WHERE id=?",
            (seeded["pending_batch_pk"],),
        ).fetchone()
        assert raw_row[0] is None and raw_row[1] == ISOLATED_PENDING_STATUS and raw_row[2] == 1
        report_mid = inspect_journal(j_path)
        assert report_mid["unresolved_posts"] == []
        assert len(report_mid["isolated_pending_batches"]) == 1
        assert report_mid["isolated_pending_batches"][0]["item_count"] == 10
        assert report_mid["isolated_pending_batches"][0]["response"] is None
        assert report_mid["summary"]["saved_leads"] == 20
        assert report_mid["summary"]["isolated_pending_items"] == 10
        assert report_mid["summary"]["unsent_items"] == 20

        # 3. Safe resume sends ONLY the 20 unsent items under original run_id (no crawl, no mark-closed, 1 downstream)
        events.clear()
        caplog.clear()
        resume_res = await resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            batch_size=10,
            http_client=client,
            wait_for_ready=False,
        )
        assert resume_res["status"] == "completed_with_pending_audit"
        assert exit_code_for_result(resume_res) == EXIT_COMPLETED_WITH_PENDING_AUDIT
        assert resume_res["received"] == 40
        assert resume_res["saved"] == 40
        assert resume_res["isolated_pending_batches"] == 1
        assert resume_res["isolated_pending_items"] == 10
        assert resume_res["downstream_triggered"] is True
        assert resume_res["mark_closed_skipped"] is True
        assert any("Pending manual audit remains" in rec.message for rec in caplog.records)

        paths_called = [p for _, p, _ in events]
        assert "/internal/leads/mark-closed" not in paths_called
        assert "/internal/leads/active-urls" not in paths_called
        assert paths_called.count("/internal/leads/ingest") == 2
        assert paths_called.count("/internal/leads/trigger-downstream") == 1
        sent_urls = [
            j["url"] for _, p, b in events if p == "/internal/leads/ingest" and b for j in b["jobs"]
        ]
        assert sent_urls == [job.url for job in seeded["all_jobs"][30:50]]
        for p_job in seeded["pending_jobs"]:
            assert p_job["url"] not in sent_urls

        # 4. Re-entrant call does zero ingest & zero downstream
        events.clear()
        reenter_res = await resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            http_client=client,
            wait_for_ready=False,
        )
        assert reenter_res["status"] == "already_completed_with_pending_audit"
        assert exit_code_for_result(reenter_res) == EXIT_COMPLETED_WITH_PENDING_AUDIT
        assert "/internal/leads/ingest" not in [p for _, p, _ in events]
        assert "/internal/leads/trigger-downstream" not in [p for _, p, _ in events]
        assert "/internal/leads/mark-closed" not in [p for _, p, _ in events]

        # 5. Next-day new crawl MUST exclude the 10 isolated URLs even when 104 returns them again!
        next_day_jobs = [make_job(i) for i in range(20, 30)] + [make_job(100), make_job(101)]
        detail_fetched_ids: list[str] = []
        crawler = Job104Crawler()
        sess = MagicMock()
        monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
        crawler._fetch_from_104_sync = MagicMock(return_value=next_day_jobs)
        crawler._fetch_job_detail_payload_sync = MagicMock(
            side_effect=lambda _s, jid, *_args, **_kw: detail_fetched_ids.append(jid) or {"description": f"desc {jid}"}
        )
        events.clear()
        next_res = await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert detail_fetched_ids == ["iso-100", "iso-101"]
        assert next_res["status"] == "success"
        assert next_res["saved"] == 2
        next_sent = [
            j["url"] for _, p, b in events if p == "/internal/leads/ingest" and b for j in b["jobs"]
        ]
        assert next_sent == ["https://www.104.com.tw/job/iso-100", "https://www.104.com.tw/job/iso-101"]
        journal.db.close()


@pytest.mark.asyncio
async def test_same_day_restart_with_unfinished_isolated_run_uses_safe_resume_no_crawl_no_mark_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normal scheduled run_harvester on an unfinished isolated run does NOT re-crawl or mark-closed and keeps finished=0 if pages unfinished."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    j_path = tmp_path / "same_day.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)
    cfg = make_config()
    journal.day, cfg_key, _ = journal.validate_config(cfg)
    with journal.db:
        journal.db.execute("UPDATE runs SET day=?, config=?", (journal.day, cfg_key))
        journal.db.execute("UPDATE pages SET day=?, done=0", (journal.day,))
        journal.db.execute("UPDATE items SET day=?", (journal.day,))
        journal.db.execute("UPDATE batches SET day=?", (journal.day,))

    called_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        called_paths.append(path)
        body = json.loads(request.content.decode()) if request.content else None
        if path == "/internal/leads/receipt-status":
            if body["action"] == "ingest" and body.get("batch_id") == seeded["pending_batch_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": seeded["pending_batch_id"],
                        "status": "pending",
                        "response": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": body.get("batch_id") or DOWNSTREAM_BATCH_ID,
                    "status": "not_found",
                    "response": None,
                },
            )
        if path == "/internal/leads/existing-urls":
            return httpx.Response(200, json={"existing_urls": []})
        if path == "/internal/leads/ingest":
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if path == "/internal/leads/trigger-downstream":
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice"]})
        raise AssertionError(f"Unexpected call: {path}")

    crawler = Job104Crawler()
    sess = MagicMock()
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
    crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("--resume-unsent must NOT crawl"))
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("--resume-unsent must NOT fetch details"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await isolate_pending_batch(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            batch_id=seeded["pending_batch_id"],
            audit_reason="same day audit",
            http_client=client,
        )
        res_resume = await resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            http_client=client,
            wait_for_ready=False,
        )
        assert res_resume["status"] == "paused_unfinished_pages_with_pending_audit"
        assert exit_code_for_result(res_resume) == EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT
        assert res_resume["unfinished_pages"] is True
        assert res_resume["mark_closed_skipped"] is True
        assert res_resume["saved"] == 40
        assert res_resume["isolated_pending_items"] == 10
        assert "/internal/leads/mark-closed" not in called_paths
        assert "/internal/leads/active-urls" not in called_paths
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0
        crawler._fetch_from_104_sync.assert_not_called()
        crawler._fetch_job_detail_payload_sync.assert_not_called()

        crawler._fetch_from_104_sync = MagicMock(return_value=[])
        res_sched = await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert res_sched["status"] == "completed_with_pending_audit"
        assert res_sched["mark_closed_skipped"] is True
        assert "/internal/leads/mark-closed" not in called_paths
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
    journal.db.close()


@pytest.mark.asyncio
async def test_resume_unsent_zero_saved_does_not_trigger_downstream(tmp_path: Path) -> None:
    """When saved total is 0 across completed + resumed unsent items, trigger-downstream must NOT fire."""
    j_path = tmp_path / "zero_saved.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path, saved_per_completed_batch=0)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            if body.get("batch_id") == seeded["pending_batch_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": seeded["pending_batch_id"],
                        "status": "pending",
                        "response": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": body.get("batch_id") or DOWNSTREAM_BATCH_ID,
                    "status": "not_found",
                    "response": None,
                },
            )
        if request.url.path == "/internal/leads/ingest":
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": 0})
        raise AssertionError(f"Unexpected call: {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await isolate_pending_batch(
            journal,
            "http://testserver",
            "tok",
            run_id=seeded["run_id"],
            batch_id=seeded["pending_batch_id"],
            audit_reason="manual audit",
            http_client=client,
        )
        res = await resume_unsent_for_run(
            journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
        )
    assert res["saved"] == 0
    assert res["downstream_triggered"] is False
    assert res["status"] == "completed_with_pending_audit"
    assert "/internal/leads/trigger-downstream" not in calls
    journal.db.close()
