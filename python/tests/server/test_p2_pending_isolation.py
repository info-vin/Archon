"""Tests for Phase 7.3.2 P2 explicit pending batch isolation and safe unsent-item resume."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import (  # noqa: E402
    ISOLATED_PENDING_STATUS,
    HarvestJournal,
    harvester_lock,
    inspect_journal,
)
from scripts.mac_run_harvester import build_child_args  # noqa: E402
from scripts.reconcile_lead_run import extract_unresolved_batch_details  # noqa: E402
from scripts.reconcile_lead_run import main as reconcile_main  # noqa: E402

from scripts import grok_vm_lead_harvester as h  # noqa: E402
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402


def _job(idx: int, *, title: str = "AI Engineer") -> JobData:
    return JobData(
        title=f"{title}::j{idx}",
        company=f"Corp {idx}",
        location="台北市大安區",
        salary="月薪 80,000元",
        url=f"https://www.104.com.tw/job/iso-{idx}",
        real_id=f"iso-{idx}",
        description="Build LLM workflow automation.",
        source="104",
        keyword="AI",
    )


def _config(api_url: str = "http://testserver", *, max_total: int = 50, batch_size: int = 10) -> h.HarvesterConfig:
    return h.HarvesterConfig(
        api_url=api_url,
        internal_token="test-token",
        keywords=["AI"],
        area_codes="",
        limit=50,
        max_pages=1,
        max_total=max_total,
        batch_size=batch_size,
        ingest_timeout_secs=5.0,
        delay_min=0.0,
        delay_max=0.0,
        dry_run=False,
        auto_replay=True,
    )


def _seed_20_completed_10_pending_20_unsent(
    journal_path: Path,
    *,
    day: str = "2026-12-26",
    run_id: str = "run-1226-prod",
    pending_batch_id: str = "batch-3-pending",
    saved_per_completed_batch: int = 10,
) -> tuple[HarvestJournal, dict[str, Any]]:
    cfg = _config()
    j = HarvestJournal(journal_path)
    config_json = json.dumps(
        [cfg.api_url, cfg.keywords, cfg.area_codes, cfg.limit, cfg.max_pages, cfg.max_total, cfg.batch_size]
    )
    with j.db:
        j.db.execute(
            "INSERT INTO runs(day, config, finished, run_id) VALUES(?,?,0,?)",
            (day, config_json, run_id),
        )
    j.day = day
    j.run_id = run_id
    j.page("AI", 1)
    all_jobs = [_job(i) for i in range(50)]
    for job in all_jobs:
        j.save(job)
    j.mark()

    # Batch 1 & 2: 20 completed
    for b_idx, start in enumerate((0, 10), start=1):
        chunk = [job.model_dump(mode="json") for job in all_jobs[start : start + 10]]
        pk = j.sending({"run_id": run_id, "batch_id": f"batch-{b_idx}-ok", "jobs": chunk}, action="ingest")
        j.received(pk, {"status": "success", "received": 10, "saved": saved_per_completed_batch})

    # Batch 3: 10 old pending (response IS NULL)
    pending_jobs = [job.model_dump(mode="json") for job in all_jobs[20:30]]
    pending_pk = j.sending({"run_id": run_id, "batch_id": pending_batch_id, "jobs": pending_jobs}, action="ingest")
    return j, {
        "run_id": run_id,
        "day": day,
        "pending_batch_pk": pending_pk,
        "pending_batch_id": pending_batch_id,
        "pending_jobs": pending_jobs,
        "all_jobs": all_jobs,
    }


@pytest.mark.asyncio
async def test_isolate_and_resume_unsent_20_completed_10_pending_20_unsent_and_cross_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """20 completed + 10 old pending + 20 unsent: manual isolate -> safe resume -> re-entrant -> cross-day excludes isolated URLs."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path, day="2026-12-25")
    cfg = _config()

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
            await h.run_harvester(cfg, http_client=client, wait_for_ready=False, journal=journal)
        with pytest.raises(RuntimeError, match="no explicitly isolated pending batch"):
            await h.resume_unsent_for_run(
                journal, cfg.api_url, cfg.internal_token, run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )

        # 2. Explicit manual isolation checks HF receipt-status (pending + response None) without sending ingest/downstream
        events.clear()
        iso_res = await h.isolate_pending_batch(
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
        resume_res = await h.resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            batch_size=10,
            http_client=client,
            wait_for_ready=False,
        )
        assert resume_res["status"] == "completed_with_pending_audit"
        assert h._exit_code_for_result(resume_res) == h.EXIT_COMPLETED_WITH_PENDING_AUDIT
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
        reenter_res = await h.resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            http_client=client,
            wait_for_ready=False,
        )
        assert reenter_res["status"] == "already_completed_with_pending_audit"
        assert h._exit_code_for_result(reenter_res) == h.EXIT_COMPLETED_WITH_PENDING_AUDIT
        assert "/internal/leads/ingest" not in [p for _, p, _ in events]
        assert "/internal/leads/trigger-downstream" not in [p for _, p, _ in events]
        assert "/internal/leads/mark-closed" not in [p for _, p, _ in events]

        # 5. Next-day new crawl MUST exclude the 10 isolated URLs even when 104 returns them again!
        next_day_jobs = [_job(i) for i in range(20, 30)] + [_job(100), _job(101)]
        detail_fetched_ids: list[str] = []
        crawler = h.Job104Crawler()
        sess = MagicMock()
        monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
        crawler._fetch_from_104_sync = MagicMock(return_value=next_day_jobs)
        crawler._fetch_job_detail_payload_sync = MagicMock(
            side_effect=lambda _s, jid, *_args, **_kw: detail_fetched_ids.append(jid) or {"description": f"desc {jid}"}
        )
        events.clear()
        next_res = await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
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
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)
    cfg = _config()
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

    crawler = h.Job104Crawler()
    sess = MagicMock()
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
    crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("--resume-unsent must NOT crawl"))
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("--resume-unsent must NOT fetch details"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await h.isolate_pending_batch(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            batch_id=seeded["pending_batch_id"],
            audit_reason="same day audit",
            http_client=client,
        )
        res_resume = await h.resume_unsent_for_run(
            journal,
            cfg.api_url,
            cfg.internal_token,
            run_id=seeded["run_id"],
            http_client=client,
            wait_for_ready=False,
        )
        # Unfinished pages under --resume-unsent -> runs.finished must stay 0! No crawl, no mark-closed!
        assert res_resume["status"] == "paused_unfinished_pages_with_pending_audit"
        assert h._exit_code_for_result(res_resume) == h.EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT
        assert res_resume["unfinished_pages"] is True
        assert res_resume["mark_closed_skipped"] is True
        assert res_resume["saved"] == 40
        assert res_resume["isolated_pending_items"] == 10
        assert "/internal/leads/mark-closed" not in called_paths
        assert "/internal/leads/active-urls" not in called_paths
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0
        crawler._fetch_from_104_sync.assert_not_called()
        crawler._fetch_job_detail_payload_sync.assert_not_called()

        # Normal run_harvester resumes ONLY unfinished page safely and skips mark-closed
        crawler._fetch_from_104_sync = MagicMock(return_value=[])
        res_sched = await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert res_sched["status"] == "completed_with_pending_audit"
        assert res_sched["mark_closed_skipped"] is True
        assert "/internal/leads/mark-closed" not in called_paths
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
    journal.db.close()


@pytest.mark.asyncio
async def test_resume_unsent_zero_saved_does_not_trigger_downstream(tmp_path: Path) -> None:
    """When saved total is 0 across completed + resumed unsent items, trigger-downstream must NOT fire."""
    j_path = tmp_path / "zero_saved.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path, saved_per_completed_batch=0)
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
        await h.isolate_pending_batch(
            journal,
            "http://testserver",
            "tok",
            run_id=seeded["run_id"],
            batch_id=seeded["pending_batch_id"],
            audit_reason="manual audit",
            http_client=client,
        )
        res = await h.resume_unsent_for_run(
            journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
        )
    assert res["saved"] == 0
    assert res["downstream_triggered"] is False
    assert res["status"] == "completed_with_pending_audit"
    assert "/internal/leads/trigger-downstream" not in calls
    journal.db.close()


@pytest.mark.asyncio
async def test_isolation_rejection_counterexamples_and_tamper_guards(tmp_path: Path) -> None:
    """Reject missing IDs/reason, downstream action, local mismatch, non-pending server status, other unresolved, and tampered isolation rows."""
    j_path = tmp_path / "guards.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)

    # Insert a pending trigger-downstream batch to verify downstream isolation is refused
    ds_pk = journal.sending({"run_id": seeded["run_id"]}, action="trigger-downstream")

    def make_handler(server_status: str = "pending", server_resp: Any = None, http_code: int = 200):
        def _h(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode())
            if http_code != 200:
                return httpx.Response(http_code, json={"detail": "conflict or unavailable"})
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": body.get("batch_id") or DOWNSTREAM_BATCH_ID,
                    "status": server_status,
                    "response": server_resp,
                },
            )

        return _h

    async with httpx.AsyncClient(transport=httpx.MockTransport(make_handler()), base_url="http://testserver") as ok_client:
        # 1. Missing run_id / batch_id / audit_reason
        for kwargs in (
            {"run_id": "", "batch_id": seeded["pending_batch_id"], "audit_reason": "r"},
            {"run_id": seeded["run_id"], "batch_id": " ", "audit_reason": "r"},
            {"run_id": seeded["run_id"], "batch_id": seeded["pending_batch_id"], "audit_reason": "   "},
        ):
            with pytest.raises(ValueError, match="required"):
                await h.isolate_pending_batch(journal, "http://testserver", "tok", http_client=ok_client, **kwargs)

        # 2. Downstream cannot be isolated
        with journal.db:
            journal.db.execute("UPDATE batches SET batch_id=? WHERE id=?", (DOWNSTREAM_BATCH_ID, ds_pk))
        with pytest.raises(RuntimeError, match="Only ingest batches"):
            await h.isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=DOWNSTREAM_BATCH_ID, audit_reason="nope", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute("DELETE FROM batches WHERE id=?", (ds_pk,))

        # 3. Payload run_id mismatch / local items count mismatch rejected
        orig_payload = journal.db.execute("SELECT payload FROM batches WHERE id=?", (seeded["pending_batch_pk"],)).fetchone()[0]
        bad_payload = json.dumps({**json.loads(orig_payload), "run_id": "wrong-run"})
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (bad_payload, seeded["pending_batch_pk"]))
        with pytest.raises(RuntimeError, match="payload run_id/batch_id mismatch"):
            await h.isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (orig_payload, seeded["pending_batch_pk"]))

        # Missing 1 local item row -> rejected
        removed_row = journal.db.execute(
            "SELECT day, url, detail, batch FROM items WHERE batch=? LIMIT 1", (seeded["pending_batch_pk"],)
        ).fetchone()
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE day=? AND url=?", (removed_row[0], removed_row[1]))
        with pytest.raises(RuntimeError, match="items count does not match"):
            await h.isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute(
                "INSERT INTO items(day,url,detail,batch) VALUES(?,?,?,?)", removed_row
            )

    # 4. Server rejects isolation if non-pending, 409, 503, or pending with non-null response
    for status_name, resp_obj, code in (
        ("completed", {"status": "success", "received": 10, "saved": 10}, 200),
        ("failed", {"status": "failed", "received": 10, "saved": 0, "failed": 1}, 200),
        ("not_found", None, 200),
        ("pending", {"unexpected": True}, 200),
        ("pending", None, 409),
        ("pending", None, 503),
    ):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(make_handler(status_name, resp_obj, code)), base_url="http://testserver"
        ) as bad_client:
            with pytest.raises(RuntimeError):
                await h.isolate_pending_batch(
                    journal, "http://testserver", "tok",
                    run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=bad_client,
                )
        row_after = journal.db.execute(
            "SELECT response, terminal_status FROM batches WHERE id=?", (seeded["pending_batch_pk"],)
        ).fetchone()
        assert row_after == (None, None)

    # 5. Isolate batch 3 cleanly, then verify tampering or another unknown batch STILL blocks
    async with httpx.AsyncClient(transport=httpx.MockTransport(make_handler()), base_url="http://testserver") as ok_client:
        await h.isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="verified", http_client=ok_client,
        )
        # Re-isolating already isolated batch fails
        with pytest.raises(RuntimeError, match="already isolated"):
            await h.isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="verified2", http_client=ok_client,
            )

    # Tamper: clearing replay_blocked=0 causes unresolved_batches() to treat it as blocking again!
    with journal.db:
        journal.db.execute("UPDATE batches SET replay_blocked=0 WHERE id=?", (seeded["pending_batch_pk"],))
    assert len(journal.unresolved_batches()) == 1
    with journal.db:
        journal.db.execute("UPDATE batches SET replay_blocked=1 WHERE id=?", (seeded["pending_batch_pk"],))
    assert len(journal.unresolved_batches()) == 0

    # Another unresolved batch in the same run STILL blocks
    other_chunk = [j.model_dump(mode="json") for j in seeded["all_jobs"][30:40]]
    journal.sending({"run_id": seeded["run_id"], "batch_id": "batch-4-other", "jobs": other_chunk}, action="ingest")
    assert len(journal.unresolved_batches()) == 1
    journal.db.close()


@pytest.mark.asyncio
async def test_concurrency_flock_and_mid_resume_interruption_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Harvester lock prevents concurrent CLI mutation; mid-resume drop recovers cleanly without touching isolated batch."""
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)

    # 1. Simulate active process holding harvester.lock -> CLI --isolate-pending / --resume-unsent fail immediately!
    lock_file = tmp_path / "harvester.lock"
    fd = os.open(lock_file, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--isolate-pending",
                "--journal",
                str(j_path),
                "--run-id",
                seeded["run_id"],
                "--batch-id",
                seeded["pending_batch_id"],
                "--audit-reason",
                "locked test",
            ],
        )
        with pytest.raises(RuntimeError, match="Another harvest or maintenance command is running"):
            h.main()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    # 2. Mid-resume interruption on batch 4 (1st unsent batch):
    #    - 1st --resume-unsent drops response on batch 4 (runs.finished remains 0)
    #    - 2nd --resume-unsent NEVER replays not_found automatically -> blocks!
    #    - Only if receipt-status shows batch 4 actually completed on server can 2nd --resume-unsent finish batch 5!
    drop_once = {"batch4": True}
    batch4_server_state = {"status": "not_found"}
    ingested_urls: list[str] = []
    downstream_calls = 0

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        nonlocal downstream_calls
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["pending_batch_id"]:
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
            if body["action"] == "ingest" and batch4_server_state["status"] == "completed":
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": bid,
                        "status": "completed",
                        "response": {"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "not_found",
                    "response": None,
                },
            )
        if request.url.path == "/internal/leads/ingest":
            if drop_once["batch4"]:
                drop_once["batch4"] = False
                raise httpx.RemoteProtocolError("simulated response lost")
            ingested_urls.extend(j["url"] for j in body["jobs"])
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if request.url.path == "/internal/leads/trigger-downstream":
            downstream_calls += 1
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice"]})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky_handler), base_url="http://testserver") as client:
        await h.isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="audited", http_client=client,
        )
        with pytest.raises(httpx.RemoteProtocolError):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0
        assert downstream_calls == 1

        # Item 1: With server still returning not_found for dropped batch 4, --resume-unsent MUST NOT auto-replay!
        with pytest.raises(RuntimeError, match="automatic replay disabled in resume-unsent"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert ingested_urls == []
        assert downstream_calls == 1

        # Once server confirms batch 4 completed (lost response recovered), --resume-unsent completes batch 5 cleanly!
        batch4_server_state["status"] = "completed"
        ingested_urls.extend(j.url for j in seeded["all_jobs"][30:40])
        recovered = await h.resume_unsent_for_run(
            journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
        )
        assert recovered["saved"] == 40
        assert recovered["status"] == "completed_with_pending_audit"
        assert downstream_calls == 1
        assert sorted(ingested_urls) == sorted(j.url for j in seeded["all_jobs"][30:50])
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
    journal.db.close()


def test_cli_exit_codes_for_isolate_resume_and_combined_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI main() routes --isolate-pending (exit 0), --resume-unsent (exit 5), and failures+pending (exit 6)."""
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)
    journal.db.close()

    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")

    # Reject mutually exclusive flags
    monkeypatch.setattr(sys, "argv", ["grok_vm_lead_harvester.py", "--isolate-pending", "--resume-unsent"])
    with pytest.raises(ValueError, match="mutually exclusive"):
        h.main()

    with patch(
        "scripts.grok_vm_lead_harvester.isolate_pending_batch",
        AsyncMock(return_value={"status": "isolated_pending"}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--isolate-pending",
                "--journal",
                str(j_path),
                "--run-id",
                seeded["run_id"],
                "--batch-id",
                seeded["pending_batch_id"],
                "--audit-reason",
                "cli test",
            ],
        )
        assert h.main() == 0

    with patch(
        "scripts.grok_vm_lead_harvester.resume_unsent_for_run",
        AsyncMock(return_value={"status": "completed_with_pending_audit", "isolated_pending_batches": 1}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            ["grok_vm_lead_harvester.py", "--resume-unsent", "--journal", str(j_path), "--run-id", seeded["run_id"]],
        )
        assert h.main() == 5

    with patch(
        "scripts.grok_vm_lead_harvester.resume_unsent_for_run",
        AsyncMock(return_value={"status": "completed_with_failures_and_pending_audit", "failed": 1, "isolated_pending_batches": 1}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            ["grok_vm_lead_harvester.py", "--resume-unsent", "--journal", str(j_path), "--run-id", seeded["run_id"]],
        )
        assert h.main() == 6


@pytest.mark.asyncio
async def test_5b_contract_guards_full_json_overlap_downstream_lock_and_reconcile_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Items 1-5 counterexamples: config/batch_size mismatch, no-isolation refusal, failed downstream no-retrigger, full JSON & overlap checks, lock OSError propagation, mac passthrough, reconcile visibility."""
    j_path = tmp_path / "guards5b.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)
    downstream_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal downstream_calls
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["pending_batch_id"]:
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
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "failed" if body["action"] == "ingest" else "not_found",
                    "response": (
                        {
                            "status": "failed",
                            "received": 1,
                            "saved": 0,
                            "rejected": 0,
                            "skipped_existing": 0,
                            "failed": 1,
                            "has_unknown_side_effect": False,
                            "failed_items": [{"item_index": 0, "url": "u", "has_unknown_side_effect": False}],
                            "model_usage": {"usage_confirmed": True},
                        }
                        if body["action"] == "ingest"
                        else None
                    ),
                },
            )
        if request.url.path == "/internal/leads/trigger-downstream":
            downstream_calls += 1
            return httpx.Response(503, json={"detail": "down"})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        # Item 2: resume-unsent refuses when NO batch is explicitly isolated yet (even if run matches)
        with pytest.raises(RuntimeError, match="no explicitly isolated pending batch"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )

        # Item 2: isolate-pending refuses destination api_url mismatch against runs.config
        with pytest.raises(RuntimeError, match="Destination api_url mismatch"):
            await h.isolate_pending_batch(
                journal, "https://other.invalid", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=client,
            )

        # Item 3: Full JSON mismatch between payload and local item detail (same URL!) must reject isolation
        orig_payload = journal.db.execute("SELECT payload FROM batches WHERE id=?", (seeded["pending_batch_pk"],)).fetchone()[0]
        tampered_obj = json.loads(orig_payload)
        tampered_obj["jobs"][0]["title"] = "Tampered Title"
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (json.dumps(tampered_obj), seeded["pending_batch_pk"]))
        with pytest.raises(RuntimeError, match="does not match local SQLite item detail"):
            await h.isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=client,
            )
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (orig_payload, seeded["pending_batch_pk"]))

        # Isolate cleanly now
        await h.isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="audit 5b", http_client=client,
        )

        # Item 5: reconcile_lead_run must still see the isolated_pending batch (never lose visibility!)
        details = extract_unresolved_batch_details(j_path)
        assert len(details) == 1
        assert details[0]["batch_id"] == seeded["pending_batch_id"]
        assert details[0]["isolated_pending"] is True
        assert details[0]["isolation_reason"] == "audit 5b"
        monkeypatch.setattr(sys, "argv", ["reconcile_lead_run.py", "--journal", str(j_path)])
        assert reconcile_main() == 0
        out_json = json.loads(capsys.readouterr().out)
        assert len(out_json["journal"]["isolated_pending_batches"]) == 1
        assert len(out_json["unresolved_batches"]) == 1
        assert "lead_receipt_items" in out_json["reconciliation_sql"]

        # Item 2: resume-unsent refuses api_url mismatch and batch_size mismatch
        with pytest.raises(RuntimeError, match="Destination api_url mismatch"):
            await h.resume_unsent_for_run(
                journal, "https://wrong.invalid", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with pytest.raises(RuntimeError, match="batch_size mismatch"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], batch_size=25, http_client=client, wait_for_ready=False
            )

        # Item 3: unsent item field/URL mismatch & historical batch overlap must be rejected
        dup_url = seeded["all_jobs"][0].url
        dup_detail = seeded["all_jobs"][0].model_dump_json()
        with journal.db:
            journal.db.execute(
                "INSERT OR REPLACE INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,NULL,0)",
                (seeded["day"], dup_url + "#never", dup_detail),
            )
        with pytest.raises(RuntimeError, match="fields or URL mismatch"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE url=?", (dup_url + "#never",))
            journal.db.execute("DELETE FROM items WHERE url=?", (seeded["all_jobs"][0].url,))
            journal.db.execute(
                "INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,NULL,0)",
                (seeded["day"], seeded["all_jobs"][0].url, dup_detail),
            )
        with pytest.raises(RuntimeError, match="overlaps with historical ingest batch"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE url=?", (seeded["all_jobs"][0].url,))
            journal.db.execute(
                "INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,1,0)",
                (seeded["day"], seeded["all_jobs"][0].url, dup_detail),
            )

        # Item 1: Existing failed/unknown trigger-downstream row MUST prevent re-triggering downstream
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE day=? AND batch IS NULL", (seeded["day"],))
            journal.db.execute(
                "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked) VALUES(?,?,?,?,?,?,1)",
                (seeded["day"], "trigger-downstream", json.dumps({"run_id": seeded["run_id"]}), None, seeded["run_id"], DOWNSTREAM_BATCH_ID),
            )
        with pytest.raises(RuntimeError, match="automatic replay disabled"):
            await h.resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert downstream_calls == 0

    journal.db.close()

    # Item 4: harvester_lock propagates caller OSError cleanly with HARVESTER_LOCK_FD set (no except-wrapped yield!)
    lock_path = tmp_path / "harvester.lock"
    lfd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        monkeypatch.setenv("HARVESTER_LOCK_FD", str(lfd))
        with pytest.raises(FileNotFoundError, match="caller OSError must propagate"):
            with harvester_lock(tmp_path):
                raise FileNotFoundError("caller OSError must propagate")
    finally:
        fcntl.flock(lfd, fcntl.LOCK_UN)
        os.close(lfd)

    # Item 4: mac_run_harvester build_child_args allows safe passthrough and blocks arbitrary overrides
    assert build_child_args(["--run"]) == ["scripts/grok_vm_lead_harvester.py", "--batch-size", "10", "--ingest-timeout", "180"]
    assert build_child_args(
        ["--isolate-pending", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "why"]
    ) == [
        "scripts/grok_vm_lead_harvester.py", "--isolate-pending",
        "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "why", "--ingest-timeout", "180",
    ]
    assert build_child_args(["--resume-unsent", "--run-id", "r1"]) == [
        "scripts/grok_vm_lead_harvester.py", "--resume-unsent", "--run-id", "r1", "--batch-size", "10", "--ingest-timeout", "180",
    ]
    for bad_argv in (
        ["--isolate-pending", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "w", "--journal", "/tmp/x"],
        ["--resume-unsent", "--run-id", "r1", "--batch-size", "99"],
        ["--resume-unsent", "--run-id", "r1", "--ingest-timeout", "1"],
        ["--resume-unsent", "--run-id", "r1", "--api-url", "https://evil"],
        ["--run", "--extra"],
    ):
        with pytest.raises(SystemExit):
            build_child_args(bad_argv)


@pytest.mark.asyncio
async def test_5c_scheduled_run_harvester_on_isolated_run_never_replays_not_found(tmp_path: Path) -> None:
    """Ordinary scheduled run_harvester MUST branch to safe resume BEFORE general reconcile so not_found is never replayed."""
    j_path = tmp_path / "harvest5c.sqlite3"
    journal, seeded = _seed_20_completed_10_pending_20_unsent(j_path)
    cfg = _config()
    posted_actions: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content.decode()) if request.content else None
        if path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["pending_batch_id"]:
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
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "not_found",
                    "response": None,
                },
            )
        posted_actions.append(path)
        return httpx.Response(200, json={})

    # Isolate batch 3, then simulate interrupted batch 4 (items 30..40) left response=NULL with server=not_found
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await h.isolate_pending_batch(
            journal, cfg.api_url, cfg.internal_token,
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="5c audit", http_client=client,
        )
        batch4_jobs = [j.model_dump(mode="json") for j in seeded["all_jobs"][30:40]]
        journal.sending({"run_id": seeded["run_id"], "batch_id": "batch-4-dropped", "jobs": batch4_jobs}, action="ingest")

        crawler = h.Job104Crawler()
        crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must not crawl"))
        crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("Must not fetch details"))

        with pytest.raises(RuntimeError, match="automatic replay disabled in resume-unsent"):
            await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)

    assert posted_actions == []
    crawler._fetch_from_104_sync.assert_not_called()
    journal.db.close()
