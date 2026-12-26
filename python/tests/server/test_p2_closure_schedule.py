"""Group 2 TDD regression tests: unfinished-page schedule, cap protection, and downstream recovery."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvester_isolation import resume_unsent_for_run  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler  # noqa: E402
from tests.server.p2_review_closure_helpers import make_cfg, make_job, seed_isolated_run  # noqa: E402


@pytest.mark.asyncio
async def test_group2_normal_schedule_continues_unfinished_pages_across_restarts_and_next_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normal scheduled run_harvester continues unfinished pages safely (excluding sent/isolated URLs), finishes on 2nd restart, and runs fresh next day."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    j_path = tmp_path / "g2.sqlite3"
    journal, seeded = seed_isolated_run(j_path, day="2026-12-25", run_id="run-g2", completed_saved=1, max_pages=2, page1_done=1)
    with journal.db:
        journal.db.execute("INSERT INTO pages(day,keyword,page,done) VALUES('2026-12-25','AI',2,0)")

    cfg = make_cfg(max_pages=2, max_total=30, batch_size=10)
    detail_fetched: list[str] = []
    ingested_urls: list[str] = []
    ds_calls = 0
    fail_first_ingest = {"flag": True}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ds_calls
        path = request.url.path
        body = json.loads(request.content.decode()) if request.content else None
        if path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["iso_batch_id"]:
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
                    "status": "completed" if body["action"] == "ingest" and not fail_first_ingest["flag"] else "not_found",
                    "response": (
                        {"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])}
                        if body["action"] == "ingest" and not fail_first_ingest["flag"]
                        else None
                    ),
                },
            )
        if path == "/internal/leads/existing-urls":
            return httpx.Response(200, json={"existing_urls": []})
        if path == "/internal/leads/active-urls":
            return httpx.Response(200, json={"urls": []})
        if path == "/internal/leads/ingest":
            ingested_urls.extend(j["url"] for j in body["jobs"])
            if fail_first_ingest["flag"]:
                fail_first_ingest["flag"] = False
                raise httpx.RemoteProtocolError("lost response on restart 1")
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if path == "/internal/leads/trigger-downstream":
            ds_calls += 1
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice"]})
        raise AssertionError(f"Unexpected call: {path}")

    p2_jobs = [make_job(0), make_job(10), make_job(11), make_job(20), make_job(21)]
    crawler = Job104Crawler()
    sess = MagicMock()
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
    crawler._fetch_from_104_sync = MagicMock(return_value=p2_jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(
        side_effect=lambda _s, jid, *_a, **_kw: detail_fetched.append(jid) or {"description": f"d {jid}"}
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(httpx.RemoteProtocolError):
            await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert detail_fetched == ["r6-20", "r6-21"]
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0

        res2 = await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert res2["status"] == "completed_with_pending_audit"
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
        assert ds_calls == 1

        detail_fetched.clear()
        crawler._fetch_from_104_sync = MagicMock(side_effect=[[make_job(10), make_job(30)], [make_job(31)]])
        res_next = await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert detail_fetched == ["r6-30", "r6-31"]
        assert res_next["status"] == "success"
        assert res_next["saved"] == 2
    journal.db.close()


@pytest.mark.asyncio
async def test_group2b_isolated_cap_exhausted_no_recrawl_and_no_deadlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Isolated runs must count isolated items toward max_total, pure-send when pages done=1 with unsent, and never deadlock finished=0 when cap already reached."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    def _handler_ok(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": body.get("batch_id") or DOWNSTREAM_BATCH_ID,
                    "status": "pending" if body.get("batch_id") == "b2-iso" else "not_found",
                    "response": None,
                },
            )
        if request.url.path == "/internal/leads/ingest":
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if request.url.path == "/internal/leads/trigger-downstream":
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice"]})
        if request.url.path == "/internal/leads/active-urls":
            return httpx.Response(200, json={"urls": []})
        raise AssertionError(request.url.path)

    j_path_a = tmp_path / "cap_done.sqlite3"
    j_a, _ = seed_isolated_run(
        j_path_a, day="2026-12-25", run_id="run-cap-done", completed_saved=2, max_pages=3, page1_done=1, extra_unsent=10
    )
    cfg_cap = make_cfg(max_pages=3, max_total=30, batch_size=10)
    crawler_a = Job104Crawler()
    crawler_a._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must NOT re-crawl when pages done & cap reached"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_ok), base_url="http://testserver") as client:
        res_a = await run_harvester(cfg_cap, crawler=crawler_a, http_client=client, wait_for_ready=False, journal=j_a)
        assert res_a["status"] == "completed_with_pending_audit"
        assert res_a["mark_closed_skipped"] is True
        assert res_a["saved"] == 12
        assert j_a.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", ("run-cap-done",)).fetchone() == (1, 10)
        crawler_a._fetch_from_104_sync.assert_not_called()
    j_a.db.close()

    j_path_b = tmp_path / "cap_unfinished_row.sqlite3"
    j_b, _ = seed_isolated_run(
        j_path_b, day="2026-12-25", run_id="run-cap-unfin", completed_saved=2, max_pages=3, page1_done=1, extra_unsent=10
    )
    with j_b.db:
        j_b.db.execute("INSERT INTO pages(day,keyword,page,done) VALUES('2026-12-25','AI',2,0)")
    crawler_b = Job104Crawler()
    crawler_b._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must NOT crawl beyond max_total when isolated fills cap"))
    crawler_b._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("Must NOT fetch details beyond cap"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_ok), base_url="http://testserver") as client:
        res_b = await run_harvester(cfg_cap, crawler=crawler_b, http_client=client, wait_for_ready=False, journal=j_b)
        assert res_b["status"] == "completed_with_pending_audit"
        assert res_b["mark_closed_skipped"] is True
        assert res_b["saved"] == 12
        assert j_b.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", ("run-cap-unfin",)).fetchone() == (1, 10)
        crawler_b._fetch_from_104_sync.assert_not_called()

        crawler_b._fetch_from_104_sync = MagicMock(return_value=[])
        res_next = await run_harvester(cfg_cap, crawler=crawler_b, http_client=client, wait_for_ready=False, journal=j_b)
        assert res_next["status"] == "success"
    j_b.db.close()


@pytest.mark.asyncio
async def test_resume_unsent_for_run_recovers_server_completed_downstream_without_duplicate_post(tmp_path: Path) -> None:
    """When SQLite lacks a trigger-downstream row but server already completed it, resume_unsent_for_run must recover via receipt-status with 0 POSTs."""
    j_path = tmp_path / "resume_ds_recover.sqlite3"
    journal, seeded = seed_isolated_run(j_path, completed_saved=2, extra_unsent=0)
    ds_posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ds_posts
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            if body["action"] == "trigger-downstream" and body["run_id"] == seeded["run_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "trigger-downstream",
                        "run_id": seeded["run_id"],
                        "batch_id": DOWNSTREAM_BATCH_ID,
                        "status": "completed",
                        "response": {"status": "triggered", "triggered": ["alice_sales_radar"]},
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
        if request.url.path == "/internal/leads/trigger-downstream":
            ds_posts += 1
            raise AssertionError("Must NOT POST trigger-downstream when server receipt-status already says completed")
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        res = await resume_unsent_for_run(
            journal,
            "http://testserver",
            "tok-r6",
            run_id=seeded["run_id"],
            http_client=client,
            wait_for_ready=False,
        )
    assert ds_posts == 0
    assert res["downstream_triggered"] is True
    assert journal.acknowledged("trigger-downstream") is True
    journal.db.close()
