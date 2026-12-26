"""Round 6 TDD regression suite for P2 closure: close-isolated-batch, unfinished-page schedule, run-audit usage invariants, and strict not_found replay."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from fastapi import FastAPI  # noqa: E402
from scripts.harvest_journal import HarvestJournal, inspect_journal  # noqa: E402
from scripts.mac_run_harvester import build_child_args  # noqa: E402
from scripts.reconcile_lead_run import extract_unresolved_batch_details  # noqa: E402

from scripts import grok_vm_lead_harvester as h  # noqa: E402
from src.server.api_routes.internal_leads_api import router as internal_leads_router  # noqa: E402
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402
from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402


def _job(idx: int, *, title: str = "AI Engineer") -> JobData:
    return JobData(
        title=f"{title}::j{idx}",
        company=f"Corp {idx}",
        location="台北市大安區",
        salary="月薪 80,000元",
        url=f"https://www.104.com.tw/job/r6-{idx}",
        real_id=f"r6-{idx}",
        description="Build LLM workflow automation.",
        source="104",
        keyword="AI",
    )


def _cfg(*, max_pages: int = 1, max_total: int = 30, batch_size: int = 10) -> h.HarvesterConfig:
    return h.HarvesterConfig(
        api_url="http://testserver",
        internal_token="tok-r6",
        keywords=["AI"],
        area_codes="",
        limit=15,
        max_pages=max_pages,
        max_total=max_total,
        batch_size=batch_size,
        ingest_timeout_secs=5.0,
        delay_min=0.0,
        delay_max=0.0,
        dry_run=False,
        auto_replay=True,
    )


def _seed_isolated_run(
    j_path: Path,
    *,
    day: str = "2026-12-26",
    run_id: str = "run-r6-close",
    completed_saved: int = 0,
    max_pages: int = 1,
    page1_done: int = 1,
    extra_unsent: int = 0,
) -> tuple[HarvestJournal, dict[str, Any]]:
    cfg = _cfg(max_pages=max_pages, max_total=30)
    j = HarvestJournal(j_path)
    cfg_json = json.dumps([cfg.api_url, cfg.keywords, cfg.area_codes, cfg.limit, cfg.max_pages, cfg.max_total, cfg.batch_size])
    with j.db:
        j.db.execute("INSERT INTO runs(day, config, finished, run_id) VALUES(?,?,0,?)", (day, cfg_json, run_id))
    j.day = day
    j.run_id = run_id
    j.page("AI", 1)
    all_jobs = [_job(i) for i in range(10 + 10 + extra_unsent)]
    for job in all_jobs:
        j.save(job)
    if page1_done:
        j.mark()

    b1_jobs = [job.model_dump(mode="json") for job in all_jobs[:10]]
    b1_pk = j.sending({"run_id": run_id, "batch_id": "b1-ok", "jobs": b1_jobs}, action="ingest")
    j.received(b1_pk, {"status": "success", "received": 10, "saved": completed_saved})

    iso_jobs = [job.model_dump(mode="json") for job in all_jobs[10:20]]
    iso_pk = j.sending({"run_id": run_id, "batch_id": "b2-iso", "jobs": iso_jobs}, action="ingest")
    cand = j.validate_isolation_candidate(run_id=run_id, batch_id="b2-iso", audit_reason="prior 503 pending")
    j.commit_isolation(
        batch_pk=cand["batch_pk"],
        day=day,
        run_id=run_id,
        batch_id="b2-iso",
        audit_reason="prior 503 pending",
        expected_urls=cand["item_urls"],
    )
    return j, {"run_id": run_id, "day": day, "iso_pk": iso_pk, "iso_batch_id": "b2-iso", "iso_jobs": iso_jobs, "all_jobs": all_jobs}


class _UsageMemDB:
    """Minimal Supabase double for testing build_run_reconciliation_report."""

    def __init__(self) -> None:
        self.receipts: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.usage: list[dict[str, Any]] = []

    def table(self, name: str) -> Any:
        db = self

        class _Q:
            def __init__(self) -> None:
                self._filters: dict[str, Any] = {}
                self._range: tuple[int, int] | None = None
                self._op = "select"
                self._payload: Any = None
                self._want_count = False

            def select(self, *_a: Any, count: str | None = None) -> _Q:
                self._want_count = count == "exact"
                return self

            def insert(self, payload: Any) -> _Q:
                self._op = "insert"
                self._payload = payload
                return self

            def upsert(self, payload: Any, **_kw: Any) -> _Q:
                self._op = "upsert"
                self._payload = payload
                return self

            def update(self, payload: dict[str, Any]) -> _Q:
                self._op = "update"
                self._payload = payload
                return self

            def delete(self) -> _Q:
                self._op = "delete"
                return self

            def eq(self, k: str, v: Any) -> _Q:
                self._filters[k] = v
                return self

            def order(self, *_a: Any) -> _Q:
                return self

            def range(self, s: int, e: int) -> _Q:
                self._range = (s, e)
                return self

            def execute(self) -> Any:
                src = db.receipts if name == "lead_receipts" else db.items if name == "lead_receipt_items" else db.usage
                if self._op == "insert":
                    items_in = self._payload if isinstance(self._payload, list) else [self._payload]
                    if name == "lead_receipts":
                        for rec in items_in:
                            if any(
                                r.get("action") == rec.get("action")
                                and r.get("run_id") == rec.get("run_id")
                                and r.get("batch_id") == rec.get("batch_id")
                                for r in src
                            ):
                                raise RuntimeError("duplicate key value violates unique constraint")
                    src.extend(dict(r) for r in items_in)
                    return type("R", (), {"data": [dict(r) for r in items_in], "count": len(items_in)})()
                if self._op == "update":
                    updated = []
                    for r in src:
                        if all(r.get(k) == v for k, v in self._filters.items()):
                            r.update(self._payload)
                            updated.append(dict(r))
                    return type("R", (), {"data": updated, "count": len(updated)})()
                if self._op == "delete":
                    kept, deleted = [], []
                    for r in src:
                        if all(r.get(k) == v for k, v in self._filters.items()):
                            deleted.append(dict(r))
                        else:
                            kept.append(r)
                    src[:] = kept
                    return type("R", (), {"data": deleted, "count": len(deleted)})()
                if self._op == "upsert":
                    items_in = self._payload if isinstance(self._payload, list) else [self._payload]
                    src.extend(dict(r) for r in items_in)
                    return type("R", (), {"data": [dict(r) for r in items_in], "count": len(items_in)})()
                rows = [dict(r) for r in src if all(r.get(k) == v for k, v in self._filters.items())]
                total_cnt = len(rows) if self._want_count else None
                if self._range is not None:
                    rows = rows[self._range[0] : self._range[1] + 1]
                return type("R", (), {"data": rows, "count": total_cnt})()

        return _Q()


def _make_receipt_asgi_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_leads_router, prefix="/internal")
    return app


def _seed_batch_items_and_usage(
    db: _UsageMemDB,
    *,
    run_id: str,
    batch_id: str,
    jobs: list[dict[str, Any]],
    saved_count: int = 0,
    failed_index: int | None = None,
    req_prefix: str = "req",
) -> None:
    """Populate realistic lead_receipt_items + token_usage rows (1 call per item + 1 batch HyDE)."""
    for i, job in enumerate(jobs):
        if failed_index is not None and i == failed_index:
            st, dec, stage = "failed", None, "layer2_llm_judge"
        elif i < saved_count:
            st, dec, stage = "saved", "A", "persist_leads"
        else:
            st, dec, stage = "rejected", "X", "layer2_llm_judge"
        db.items.append({
            "action": "ingest",
            "run_id": run_id,
            "batch_id": batch_id,
            "item_index": i,
            "source_job_url": job["url"],
            "item_status": st,
            "decision": dec,
            "stage": stage,
            "has_unknown_side_effect": False,
            "model_calls": 1,
        })
        db.usage.append({
            "id": f"u-{req_prefix}-{batch_id}-{i}",
            "request_id": f"{req_prefix}-{batch_id}-{i}",
            "run_id": run_id,
            "batch_id": batch_id,
            "item_index": i,
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "cost_usd": 0.001,
            "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
        })
    db.usage.append({
        "id": f"u-{req_prefix}-{batch_id}-hyde",
        "request_id": f"{req_prefix}-{batch_id}-hyde",
        "run_id": run_id,
        "batch_id": batch_id,
        "item_index": None,
        "input_tokens": 50,
        "output_tokens": 10,
        "total_tokens": 60,
        "cost_usd": 0.002,
        "context_type": "lead_evaluator_ALICE_HYDE_BASELINE",
    })


# ---------------------------------------------------------------------------
# Group 1: Explicit closure of isolated_pending batch + REAL ASGI run-audit/downstream
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_group1_close_isolated_batch_validation_atomicity_downstream_and_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ASGI integration with real build_run_reconciliation_report + query_receipt_status: mixed pending/legacy batch, cross-batch duplicate request_id, persist-before-POST downstream recovery, and tool sync."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    j_path = tmp_path / "g1.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=0)
    db = _UsageMemDB()
    b1_jobs = [job.model_dump(mode="json") for job in seeded["all_jobs"][:10]]
    # Batch 1 in DB is intentionally unfinished/legacy (pending, missing items) to verify mixed-run isolation vs whole-run status!
    db.receipts.append({
        "action": "ingest",
        "run_id": seeded["run_id"],
        "batch_id": "b1-ok",
        "payload_hash": compute_payload_hash(b1_jobs),
        "status": "pending",
        "response": None,
    })
    db.receipts.append({
        "action": "ingest",
        "run_id": seeded["run_id"],
        "batch_id": seeded["iso_batch_id"],
        "payload_hash": compute_payload_hash(seeded["iso_jobs"]),
        "status": "pending",
        "response": None,
    })

    app = _make_receipt_asgi_app()
    mock_sched = MagicMock()
    mock_sched._scheduler = MagicMock(running=False)
    ds_post_attempts = 0

    def _trigger_ds() -> list[str]:
        nonlocal ds_post_attempts
        ds_post_attempts += 1
        return ["alice"]

    mock_sched.trigger_lead_downstream_events = _trigger_ds

    transport = httpx.ASGITransport(app=app)
    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.scheduler_service.scheduler_service", mock_sched),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Batch still pending on server -> reject closure, remain isolated
            with pytest.raises(RuntimeError, match="server status is 'pending'"):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="still pending", http_client=client,
                )
            assert journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])

            # 2. Completed on server BUT missing lead_receipt_items -> real build_run_reconciliation_report rejects b2-iso!
            iso_receipt = db.receipts[1]
            iso_receipt["status"] = "completed"
            iso_receipt["response"] = {"status": "success", "received": 10, "saved": 2}
            with pytest.raises(RuntimeError):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="no items", http_client=client,
                )

            # 3. Populate full items & usage for b2-iso, PLUS inject cross-batch duplicate request_id on b1-ok -> MUST reject!
            _seed_batch_items_and_usage(
                db, run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], jobs=seeded["iso_jobs"], saved_count=2
            )
            dup_req_id = db.usage[0]["request_id"]
            db.usage.append({
                "id": "u-dup-other",
                "request_id": dup_req_id,
                "run_id": seeded["run_id"],
                "batch_id": "b1-ok",
                "item_index": 0,
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
                "cost_usd": 0.001,
                "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
            })
            audit_with_dup = await build_run_reconciliation_report(lambda: db, seeded["run_id"])
            assert audit_with_dup["token_usage"]["usage_confirmed"] is False
            b2_audit_dup = next(r for r in audit_with_dup["receipts"] if r["batch_id"] == seeded["iso_batch_id"])
            assert b2_audit_dup["usage_confirmed"] is False
            assert f"duplicate_token_usage_request_id:{dup_req_id}" in b2_audit_dup["unconfirmed_reasons"]
            with pytest.raises(RuntimeError, match="per-batch usage not confirmed"):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="dup req", http_client=client,
                )

            # 4. Remove duplicate row so b2-iso is fully verified while b1-ok remains pending (run-level usage_confirmed stays False!)
            db.usage.pop()
            mixed_audit = await build_run_reconciliation_report(lambda: db, seeded["run_id"])
            assert mixed_audit["token_usage"]["usage_confirmed"] is False
            assert mixed_audit["token_usage"]["cost_usd"] is None
            b2_audit_ok = next(r for r in mixed_audit["receipts"] if r["batch_id"] == seeded["iso_batch_id"])
            assert b2_audit_ok["usage_confirmed"] is True
            assert b2_audit_ok["cost_usd"] == 0.012

            # Downstream scheduler disabled -> POST returns 503:
            # Local closure MUST already be committed AND trigger-downstream batch MUST be persisted BEFORE POST!
            with pytest.raises(httpx.HTTPStatusError):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
                )
            assert not journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])
            assert journal.totals() == {"received": 20, "saved": 2}
            ds_row = journal.get_batch_by_action("trigger-downstream")
            assert ds_row is not None and ds_row["response"] is None and ds_row["replay_blocked"] is True
            assert ds_post_attempts == 0  # FastAPI rejected 503 before scheduler method

            # Retry BEFORE server confirms downstream (still not_found) MUST stay blocked and NOT re-POST!
            mock_sched._scheduler.running = True
            with pytest.raises(RuntimeError, match="Unresolved trigger-downstream batch remains blocked"):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
                )
            assert ds_post_attempts == 0

            # Once server downstream receipt is confirmed completed (recovering from 503/lost response), retry recovers cleanly!
            db.receipts.append({
                "action": "trigger-downstream",
                "run_id": seeded["run_id"],
                "batch_id": DOWNSTREAM_BATCH_ID,
                "payload_hash": compute_payload_hash({"action": "trigger-downstream", "run_id": seeded["run_id"]}),
                "status": "completed",
                "response": {"status": "triggered", "triggered": ["alice"]},
            })
            res = await h.close_isolated_batch(
                journal, "http://testserver", "tok-r6",
                run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
            )
            assert res["already_closed"] is True
            assert res["status"] == "completed"
            assert res["saved"] == 2
            assert res["downstream_triggered"] is True
            assert ds_post_attempts == 0

            # Subsequent re-entry is idempotent
            res_again = await h.close_isolated_batch(
                journal, "http://testserver", "tok-r6",
                run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
            )
            assert res_again["already_closed"] is True
            assert res_again["downstream_triggered"] is True
            assert ds_post_attempts == 0

    # inspect_journal & reconcile_lead_run stay in sync
    inspected = inspect_journal(j_path)
    assert inspected["isolated_pending_batches"] == []
    assert inspected["summary"]["isolated_pending_batches"] == 0
    assert inspected["summary"]["closed_isolated_batches"] == 1
    assert inspected["summary"]["saved_leads"] == 2
    assert extract_unresolved_batch_details(j_path) == []

    # mac_run_harvester whitelists --close-isolated-batch
    assert build_child_args(
        ["--close-isolated-batch", "--run-id", seeded["run_id"], "--batch-id", seeded["iso_batch_id"], "--audit-reason", "ok"]
    ) == [
        "scripts/grok_vm_lead_harvester.py",
        "--close-isolated-batch",
        "--run-id", seeded["run_id"],
        "--batch-id", seeded["iso_batch_id"],
        "--audit-reason", "ok",
        "--ingest-timeout", "180",
    ]
    journal.db.close()


@pytest.mark.asyncio
async def test_group1c_close_isolated_batch_rejects_missing_or_contradictory_audit_contract(tmp_path: Path) -> None:
    """Mini must reject run-audit responses missing receipts/items or contradicting receipt-status (no optional field skipping)."""
    j_path = tmp_path / "g1_contract.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=0)
    valid_items = [
        {"item_index": i, "source_job_url": j["url"], "item_status": "saved" if i == 0 else "rejected", "has_unknown_side_effect": False}
        for i, j in enumerate(seeded["iso_jobs"])
    ]
    bad_audit_mode = {"mode": "no_receipts"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": "ingest",
                    "run_id": seeded["run_id"],
                    "batch_id": seeded["iso_batch_id"],
                    "status": "completed",
                    "response": {"status": "success", "received": 10, "saved": 1},
                    "items": valid_items,
                },
            )
        if request.url.path == f"/internal/leads/run-audit/{seeded['run_id']}":
            base_rec = {
                "action": "ingest",
                "run_id": seeded["run_id"],
                "batch_id": seeded["iso_batch_id"],
                "status": "completed",
                "response": {"status": "success", "received": 10, "saved": 1},
                "usage_confirmed": True,
                "unconfirmed_reasons": [],
                "cost_usd": 0.01,
            }
            if bad_audit_mode["mode"] == "no_receipts":
                return httpx.Response(200, json={"run_id": seeded["run_id"], "token_usage": {"usage_confirmed": True, "cost_usd": 0.01}})
            if bad_audit_mode["mode"] == "wrong_action":
                return httpx.Response(
                    200,
                    json={"run_id": seeded["run_id"], "token_usage": {}, "receipts": [{**base_rec, "action": "other"}], "items": []},
                )
            if bad_audit_mode["mode"] == "mismatched_saved":
                return httpx.Response(
                    200,
                    json={
                        "run_id": seeded["run_id"],
                        "token_usage": {},
                        "receipts": [{**base_rec, "response": {"status": "success", "received": 10, "saved": 9}}],
                        "items": [{**it, "batch_id": seeded["iso_batch_id"]} for it in valid_items],
                    },
                )
            if bad_audit_mode["mode"] == "missing_items":
                return httpx.Response(200, json={"run_id": seeded["run_id"], "token_usage": {}, "receipts": [base_rec], "items": []})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        for mode in ("no_receipts", "wrong_action", "mismatched_saved", "missing_items"):
            bad_audit_mode["mode"] = mode
            with pytest.raises((RuntimeError, ValueError)):
                await h.close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="check contract", http_client=client,
                )
            assert journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])
    journal.db.close()


# ---------------------------------------------------------------------------
# Group 2: Normal schedule finishes unfinished pages safely across restarts & next day
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_group2_normal_schedule_continues_unfinished_pages_across_restarts_and_next_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normal scheduled run_harvester continues unfinished pages safely (excluding sent/isolated URLs), finishes on 2nd restart, and runs fresh next day."""
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    j_path = tmp_path / "g2.sqlite3"
    # Seed yesterday (2026-12-25) with 10 completed + 10 isolated pending on page 1 (done=1), page 2 still unfinished!
    journal, seeded = _seed_isolated_run(j_path, day="2026-12-25", run_id="run-g2", completed_saved=1, max_pages=2, page1_done=1)
    with journal.db:
        journal.db.execute("INSERT INTO pages(day,keyword,page,done) VALUES('2026-12-25','AI',2,0)")

    cfg = _cfg(max_pages=2, max_total=30, batch_size=10)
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

    # Page 2 returns isolated URLs (10..12) + already-sent URL (0) + fresh URLs (20..22)
    p2_jobs = [_job(0), _job(10), _job(11), _job(20), _job(21)]
    crawler = h.Job104Crawler()
    sess = MagicMock()
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(sess))
    crawler._fetch_from_104_sync = MagicMock(return_value=p2_jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(
        side_effect=lambda _s, jid, *_a, **_kw: detail_fetched.append(jid) or {"description": f"d {jid}"}
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        # Restart #1: continues unfinished page 2 (only fetches r6-20, r6-21!), loses response -> runs.finished stays 0
        with pytest.raises(httpx.RemoteProtocolError):
            await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert detail_fetched == ["r6-20", "r6-21"]
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0

        # Restart #2: must NOT auto-replay not_found if server had not_found; once server says completed, run finishes cleanly!
        res2 = await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert res2["status"] == "completed_with_pending_audit"
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
        assert ds_calls == 1

        # Next day (today = 2026-12-26): new run excludes yesterday's isolated URLs and runs normally!
        detail_fetched.clear()
        crawler._fetch_from_104_sync = MagicMock(side_effect=[[_job(10), _job(30)], [_job(31)]])
        res_next = await h.run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)
        assert detail_fetched == ["r6-30", "r6-31"]
        assert res_next["status"] == "success"
        assert res_next["saved"] == 2
    journal.db.close()


# ---------------------------------------------------------------------------
# Group 3: run-audit token_usage integrity & legal batch-level HyDE
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_group3_run_audit_usage_integrity_and_valid_hyde() -> None:
    """Reject duplicate request_id, orphan batch/index, excess/missing calls, invalid cost/tokens; allow valid batch-level HyDE."""
    def _base_db() -> _UsageMemDB:
        db = _UsageMemDB()
        db.receipts.append({
            "action": "ingest", "run_id": "r3", "batch_id": "b1",
            "status": "completed", "response": {"status": "success", "received": 1, "saved": 1},
        })
        db.items.append({
            "action": "ingest", "run_id": "r3", "batch_id": "b1", "item_index": 0,
            "source_job_url": "https://www.104.com.tw/job/1", "item_status": "saved",
            "stage": "persist_leads", "has_unknown_side_effect": False, "model_calls": 1,
        })
        db.usage.append({
            "id": "u1", "request_id": "req-1", "run_id": "r3", "batch_id": "b1", "item_index": 0,
            "input_tokens": 100, "output_tokens": 20, "total_tokens": 120,
            "cost_usd": 0.01, "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
        })
        return db

    # Valid baseline + 1 legal batch-level HyDE (item_index=None, context_type=lead_evaluator_ALICE_HYDE_BASELINE)
    db_hyde = _base_db()
    db_hyde.usage.append({
        "id": "u-hyde", "request_id": "req-hyde", "run_id": "r3", "batch_id": "b1", "item_index": None,
        "input_tokens": 50, "output_tokens": 10, "total_tokens": 60,
        "cost_usd": 0.005, "context_type": "lead_evaluator_ALICE_HYDE_BASELINE",
    })
    rep_hyde = await build_run_reconciliation_report(lambda: db_hyde, "r3")
    assert rep_hyde["token_usage"]["usage_confirmed"] is True
    assert rep_hyde["token_usage"]["cost_usd"] == 0.015

    # 1. Duplicate request_id
    db_dup = _base_db()
    db_dup.usage.append({**db_dup.usage[0], "id": "u2"})
    rep_dup = await build_run_reconciliation_report(lambda: db_dup, "r3")
    assert rep_dup["token_usage"]["usage_confirmed"] is False
    assert rep_dup["token_usage"]["cost_usd"] is None

    # 2. Orphan batch_id
    db_ob = _base_db()
    db_ob.usage.append({**db_ob.usage[0], "id": "u2", "request_id": "req-2", "batch_id": "ghost-batch"})
    assert (await build_run_reconciliation_report(lambda: db_ob, "r3"))["token_usage"]["usage_confirmed"] is False

    # 3. Orphan item_index (out-of-range or non-HyDE None)
    db_oi = _base_db()
    db_oi.usage.append({**db_oi.usage[0], "id": "u2", "request_id": "req-2", "item_index": 99})
    assert (await build_run_reconciliation_report(lambda: db_oi, "r3"))["token_usage"]["usage_confirmed"] is False

    db_none_bad = _base_db()
    db_none_bad.usage.append({
        "id": "u2", "request_id": "req-2", "run_id": "r3", "batch_id": "b1", "item_index": None,
        "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "cost_usd": 0.001, "context_type": "other_call",
    })
    assert (await build_run_reconciliation_report(lambda: db_none_bad, "r3"))["token_usage"]["usage_confirmed"] is False

    # 4. Excess usage (2 rows when model_calls=1)
    db_ex = _base_db()
    db_ex.usage.append({**db_ex.usage[0], "id": "u2", "request_id": "req-2"})
    assert (await build_run_reconciliation_report(lambda: db_ex, "r3"))["token_usage"]["usage_confirmed"] is False

    # 5. Invalid cost (negative / NaN / inf) & invalid token counts (mismatch / negative)
    for bad_cost in (-0.01, float("nan"), float("inf")):
        db_bad = _base_db()
        db_bad.usage[0]["cost_usd"] = bad_cost
        rep_bad = await build_run_reconciliation_report(lambda db=db_bad: db, "r3")
        assert rep_bad["token_usage"]["usage_confirmed"] is False
        assert rep_bad["token_usage"]["cost_usd"] is None

    for tok_override in ({"total_tokens": 999}, {"input_tokens": -1, "total_tokens": 19}):
        db_tok = _base_db()
        db_tok.usage[0].update(tok_override)
        rep_tok = await build_run_reconciliation_report(lambda db=db_tok: db, "r3")
        assert rep_tok["token_usage"]["usage_confirmed"] is False


@pytest.mark.asyncio
async def test_group1b_close_isolated_batch_failed_terminal_preserves_audit_no_downstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ASGI integration for failed terminal closure: updates runs.failed_count, preserves isolation trail, skips downstream when saved==0."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    j_path = tmp_path / "g1_fail.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=0)
    db = _UsageMemDB()
    db.receipts.append({
        "action": "ingest",
        "run_id": seeded["run_id"],
        "batch_id": seeded["iso_batch_id"],
        "payload_hash": compute_payload_hash(seeded["iso_jobs"]),
        "status": "failed",
        "response": {
            "status": "failed",
            "received": 10,
            "saved": 0,
            "rejected": 9,
            "skipped_existing": 0,
            "failed": 1,
            "has_unknown_side_effect": False,
            "failed_items": [
                {
                    "item_index": 0,
                    "url": seeded["iso_jobs"][0]["url"],
                    "stage": "layer2_llm_judge",
                    "error_code": "judge_err",
                    "has_unknown_side_effect": False,
                }
            ],
            "model_usage": {
                "total_calls": 11,
                "input_tokens": 1050,
                "output_tokens": 210,
                "total_tokens": 1260,
                "cost_usd": 0.012,
                "usage_confirmed": True,
            },
        },
    })
    _seed_batch_items_and_usage(
        db, run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], jobs=seeded["iso_jobs"], saved_count=0, failed_index=0
    )

    app = _make_receipt_asgi_app()
    mock_sched = MagicMock()
    mock_sched._scheduler = MagicMock(running=True)
    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.scheduler_service.scheduler_service", mock_sched),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            res = await h.close_isolated_batch(
                journal,
                "http://testserver",
                "tok-r6",
                run_id=seeded["run_id"],
                batch_id=seeded["iso_batch_id"],
                audit_reason="verified judge failure",
                http_client=client,
            )
            assert res["status"] == "failed"
            assert res["downstream_triggered"] is False
            mock_sched.trigger_lead_downstream_events.assert_not_called()
            assert res["isolation_reason"] == "prior 503 pending"
            assert res["closed_audit_reason"] == "verified judge failure"
            assert journal.db.execute("SELECT failed_count, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 0)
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

    # Case A: page 1 done=1, 10 completed + 10 isolated + 10 unsent = 30 == max_total (with max_pages=3!) -> pure send, ZERO crawl!
    j_path_a = tmp_path / "cap_done.sqlite3"
    j_a, _ = _seed_isolated_run(
        j_path_a, day="2026-12-25", run_id="run-cap-done", completed_saved=2, max_pages=3, page1_done=1, extra_unsent=10
    )
    cfg_cap = _cfg(max_pages=3, max_total=30, batch_size=10)
    crawler_a = h.Job104Crawler()
    crawler_a._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must NOT re-crawl when pages done & cap reached"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_ok), base_url="http://testserver") as client:
        res_a = await h.run_harvester(cfg_cap, crawler=crawler_a, http_client=client, wait_for_ready=False, journal=j_a)
        assert res_a["status"] == "completed_with_pending_audit"
        assert res_a["mark_closed_skipped"] is True
        assert res_a["saved"] == 12
        assert j_a.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", ("run-cap-done",)).fetchone() == (1, 10)
        crawler_a._fetch_from_104_sync.assert_not_called()
    j_a.db.close()

    # Case B: page 2 done=0 BUT already reached cap (10 completed + 10 isolated + 10 unsent = 30 == max_total) -> ZERO crawl & NOT deadlocked finished=0!
    j_path_b = tmp_path / "cap_unfinished_row.sqlite3"
    j_b, _ = _seed_isolated_run(
        j_path_b, day="2026-12-25", run_id="run-cap-unfin", completed_saved=2, max_pages=3, page1_done=1, extra_unsent=10
    )
    with j_b.db:
        j_b.db.execute("INSERT INTO pages(day,keyword,page,done) VALUES('2026-12-25','AI',2,0)")
    crawler_b = h.Job104Crawler()
    crawler_b._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must NOT crawl beyond max_total when isolated fills cap"))
    crawler_b._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("Must NOT fetch details beyond cap"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_ok), base_url="http://testserver") as client:
        res_b = await h.run_harvester(cfg_cap, crawler=crawler_b, http_client=client, wait_for_ready=False, journal=j_b)
        assert res_b["status"] == "completed_with_pending_audit"
        assert res_b["mark_closed_skipped"] is True
        assert res_b["saved"] == 12
        assert j_b.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", ("run-cap-unfin",)).fetchone() == (1, 10)
        crawler_b._fetch_from_104_sync.assert_not_called()

        # Next day (2026-12-26) runs cleanly instead of getting blocked on finished=0!
        crawler_b._fetch_from_104_sync = MagicMock(return_value=[])
        res_next = await h.run_harvester(cfg_cap, crawler=crawler_b, http_client=client, wait_for_ready=False, journal=j_b)
        assert res_next["status"] == "success"
    j_b.db.close()


def test_group1b_cli_exit_code_for_failed_closure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI --close-isolated-batch returns EXIT_COMPLETED_WITH_FAILURES when server terminal status is failed."""
    j_path = tmp_path / "g1_fail_cli.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=0)
    journal.db.close()
    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    with patch("scripts.grok_vm_lead_harvester.close_isolated_batch", AsyncMock(return_value={"status": "failed"})):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--close-isolated-batch",
                "--journal", str(j_path),
                "--run-id", seeded["run_id"],
                "--batch-id", seeded["iso_batch_id"],
                "--audit-reason", "cli fail check",
            ],
        )
        assert h.main() == h.EXIT_COMPLETED_WITH_FAILURES


# ---------------------------------------------------------------------------
# Group 4: Strict validation on not_found replay (ingest + trigger-downstream)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replay_body",
    [
        {"status": "failed", "received": 1, "saved": 0},
        {
            "status": "failed",
            "received": 1,
            "saved": 0,
            "rejected": 0,
            "skipped_existing": 0,
            "failed": 1,
            "has_unknown_side_effect": False,
            "failed_items": [
                {
                    "item_index": 0,
                    "url": "https://www.104.com.tw/job/r6-0",
                    "stage": "layer2_llm_judge",
                    "error_code": "judge_err",
                    "has_unknown_side_effect": False,
                }
            ],
            "model_usage": {
                "total_calls": 11,
                "input_tokens": 1050,
                "output_tokens": 210,
                "total_tokens": 1260,
                "cost_usd": 0.012,
                "usage_confirmed": True,
            },
        },
        {"status": "success", "received": 1, "saved": 1, "failed": 1},
        {"status": "success", "received": 1, "saved": 1, "has_unknown_side_effect": True},
    ],
)
async def test_group4_not_found_replay_rejects_failed_or_contradictory_200(
    tmp_path: Path, replay_body: dict[str, Any]
) -> None:
    """ingest not_found replay shares first-send strict success contract and rejects HTTP 200 failed or contradictory payloads."""
    action = "ingest"
    j_path = tmp_path / "g4.sqlite3"
    j = HarvestJournal(j_path)
    cfg = _cfg()
    j.begin(cfg)
    j.page("AI", 1)
    job = _job(0)
    j.save(job)
    j.mark()
    payload = {"run_id": j.run_id, "batch_id": "b-nf", "jobs": [job.model_dump(mode="json")]}
    bpk = j.sending(payload, action=action)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": action,
                    "run_id": j.run_id,
                    "batch_id": "b-nf",
                    "status": "not_found",
                    "response": None,
                },
            )
        return httpx.Response(200, json=replay_body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(ValueError):
            await h.reconcile_unresolved_posts(
                j, cfg.api_url, cfg.internal_token, expected_run_id=j.run_id, http_client=client
            )
    row = j.db.execute("SELECT response, replay_blocked FROM batches WHERE id=?", (bpk,)).fetchone()
    assert row == (None, 1)
    j.db.close()


@pytest.mark.parametrize(
    "bad_ds_body",
    [
        {"status": "failed", "triggered": []},
        {"status": "triggered", "triggered": ["alice"], "error": "partial_fail"},
    ],
)
def test_group4_trigger_downstream_validator_rejects_contradictory_200(bad_ds_body: dict[str, Any]) -> None:
    """Shared _validate_live_post_success rejects failed or contradictory trigger-downstream HTTP 200 payloads."""
    with pytest.raises(ValueError):
        h._validate_live_post_success("trigger-downstream", bad_ds_body)


@pytest.mark.asyncio
async def test_defect1_trigger_downstream_crash_never_auto_replays_on_not_found(tmp_path: Path) -> None:
    """Defect #1: Even after a hard crash right after sending(), trigger-downstream is replay_blocked=1 and never auto-replays on not_found."""
    j_path = tmp_path / "d1.sqlite3"
    j = HarvestJournal(j_path)
    cfg = _cfg()
    j.begin(cfg)
    bpk = j.sending({"run_id": j.run_id}, action="trigger-downstream")
    assert j.db.execute("SELECT replay_blocked FROM batches WHERE id=?", (bpk,)).fetchone() == (1,)

    ds_posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ds_posts
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": "trigger-downstream",
                    "run_id": j.run_id,
                    "batch_id": DOWNSTREAM_BATCH_ID,
                    "status": "not_found",
                    "response": None,
                },
            )
        ds_posts += 1
        raise AssertionError("Must NEVER send a second trigger-downstream POST on not_found")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(RuntimeError, match="automatic replay disabled"):
            await h.reconcile_unresolved_posts(
                j, cfg.api_url, cfg.internal_token, expected_run_id=j.run_id, http_client=client
            )
    assert ds_posts == 0
    j.db.close()


@pytest.mark.asyncio
async def test_defect2_finished_run_unresolved_downstream_reconciles_without_run_id_mismatch(tmp_path: Path) -> None:
    """Defect #2: A finished historical run with an unresolved trigger-downstream reconciles via receipt-status instead of failing with run_id mismatch."""
    j_path = tmp_path / "d2.sqlite3"
    j = HarvestJournal(j_path)
    cfg = _cfg()
    j.begin(cfg)
    old_run_id = j.run_id
    ds_pk = j.sending({"run_id": old_run_id}, action="trigger-downstream")
    j.finish()

    queried_run_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        queried_run_ids.append(body["run_id"])
        return httpx.Response(
            200,
            json={
                "protocol_version": RECEIPT_PROTOCOL_VERSION,
                "action": "trigger-downstream",
                "run_id": old_run_id,
                "batch_id": DOWNSTREAM_BATCH_ID,
                "status": "completed",
                "response": {"status": "triggered", "triggered": ["alice_sales_radar"]},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await h.reconcile_unresolved_posts(
            j, cfg.api_url, cfg.internal_token, expected_run_id="run-new-next-day", http_client=client
        )
    assert queried_run_ids == [old_run_id]
    assert j.db.execute("SELECT response, terminal_status FROM batches WHERE id=?", (ds_pk,)).fetchone()[0] is not None
    j.db.close()


@pytest.mark.asyncio
async def test_defect3_missing_hyde_or_mismatched_model_usage_blocks_confirmation() -> None:
    """Defect #3: Deleting the batch-level HyDE row (11 -> 10 calls) or mismatching model_usage summary fails closed."""
    db = _UsageMemDB()
    jobs = [_job(i).model_dump(mode="json") for i in range(10)]
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-hyde",
        "batch_id": "b1",
        "status": "completed",
        "response": {
            "status": "success",
            "received": 10,
            "saved": 0,
            "model_usage": {"total_calls": 11, "cost_usd": 0.012, "usage_confirmed": True},
        },
    })
    _seed_batch_items_and_usage(db, run_id="r-hyde", batch_id="b1", jobs=jobs, saved_count=0)
    # Remove the batch-level HyDE usage row (11 -> 10 calls, 0.012 -> 0.010)
    db.usage = [u for u in db.usage if u.get("item_index") is not None]

    rep = await build_run_reconciliation_report(lambda: db, "r-hyde")
    assert rep["token_usage"]["calls"] == 10
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    reasons = set(rep["receipts"][0]["unconfirmed_reasons"])
    assert "missing_hyde_usage:b1" in reasons
    assert "batch_usage_calls_mismatch:b1" in reasons
    assert "batch_usage_cost_mismatch:b1" in reasons


@pytest.mark.asyncio
async def test_defect5_and_6_orphan_items_and_outer_inner_status_contradiction() -> None:
    """Defects #5 & #6: Orphan lead_receipt_items are excluded from unique_saved_leads and outer/inner status mismatch never reports completed."""
    db = _UsageMemDB()
    jobs = [_job(0).model_dump(mode="json")]
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-d56",
        "batch_id": "b1",
        "status": "completed",
        "response": {"status": "failed", "received": 1, "saved": 0, "failed": 1},
    })
    _seed_batch_items_and_usage(db, run_id="r-d56", batch_id="b1", jobs=jobs, saved_count=0)
    # Inject orphan saved item belonging to nonexistent batch
    db.items.append({
        "action": "ingest",
        "run_id": "r-d56",
        "batch_id": "ghost-batch",
        "item_index": 0,
        "source_job_url": "https://www.104.com.tw/job/orphan-1",
        "item_status": "saved",
        "stage": "persist_leads",
        "has_unknown_side_effect": False,
        "model_calls": 0,
    })

    rep = await build_run_reconciliation_report(lambda: db, "r-d56")
    assert rep["unique_saved_leads"] == 0
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    reasons = set(rep["token_usage"]["unconfirmed_reasons"])
    assert "orphan_receipt_item_batch:ghost-batch" in reasons
    assert "receipt_status_mismatch:b1:completed:failed" in reasons
    assert "contradictory_completed_receipt:b1" in reasons


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mu_override,expected_reason",
    [
        ({"total_tokens": 2260}, "batch_usage_total_tokens_mismatch:b1"),
        ({"input_tokens": 210, "output_tokens": 1050, "total_tokens": 1260}, "batch_usage_input_tokens_mismatch:b1"),
        ({"cost_usd": -0.012}, "invalid_batch_usage_cost:b1"),
        ({"total_calls": "11"}, "invalid_batch_usage_calls:b1"),
        ({"total_calls": None}, "invalid_batch_usage_calls:b1"),
        ({"cost_usd": None}, "invalid_batch_usage_cost:b1"),
        ({"total_tokens": None}, "invalid_batch_usage_total_tokens:b1"),
        ({"usage_confirmed": False}, "unconfirmed_batch_usage:b1"),
    ],
)
async def test_defect3b_model_usage_summary_tokens_and_invalid_types_fail_closed(
    mu_override: dict[str, Any], expected_reason: str
) -> None:
    """Defect #3b: model_usage summary must strictly validate input/output/total tokens, negative cost, and non-int calls."""
    db = _UsageMemDB()
    jobs = [_job(i).model_dump(mode="json") for i in range(10)]
    mu = {
        "total_calls": 11,
        "input_tokens": 1050,
        "output_tokens": 210,
        "total_tokens": 1260,
        "cost_usd": 0.012,
        "usage_confirmed": True,
        **mu_override,
    }
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-mu",
        "batch_id": "b1",
        "status": "completed",
        "response": {"status": "success", "received": 10, "saved": 0, "model_usage": mu},
    })
    _seed_batch_items_and_usage(db, run_id="r-mu", batch_id="b1", jobs=jobs, saved_count=0)

    rep = await build_run_reconciliation_report(lambda: db, "r-mu")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert expected_reason in rep["receipts"][0]["unconfirmed_reasons"]


@pytest.mark.asyncio
async def test_defect6b_completed_success_receipt_with_failed_item_is_inconsistent() -> None:
    """Defect #6b: Outer completed + inner success receipt with any failed item must never report completed/confirmed."""
    db = _UsageMemDB()
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-item-fail",
        "batch_id": "b1",
        "status": "completed",
        "response": {"status": "success", "received": 2, "saved": 0},
    })
    _seed_batch_items_and_usage(db, run_id="r-item-fail", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)

    rep = await build_run_reconciliation_report(lambda: db, "r-item-fail")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert "contradictory_completed_item_failed:b1" in rep["receipts"][0]["unconfirmed_reasons"]


# ---------------------------------------------------------------------------
# Final contract parity tests: failed_items + complete 6-field model_usage
# ---------------------------------------------------------------------------


def _full_failed_receipt(
    jobs: list[dict[str, Any]],
    *,
    failed_indices: list[int] | None = None,
    mu_override: dict[str, Any] | None = None,
    drop_mu_key: str | None = None,
    failed_items_override: list[dict[str, Any]] | None = None,
    failed_count_override: int | None = None,
) -> dict[str, Any]:
    f_idx = [1] if failed_indices is None else failed_indices
    f_items = (
        [
            {
                "item_index": idx,
                "url": jobs[idx]["url"],
                "stage": "layer2_llm_judge",
                "error_code": "judge_err",
                "has_unknown_side_effect": False,
            }
            for idx in f_idx
        ]
        if failed_items_override is None
        else failed_items_override
    )
    n = len(jobs)
    f_cnt = len(f_idx) if failed_count_override is None else failed_count_override
    mu: dict[str, Any] = {
        "total_calls": n + 1,
        "input_tokens": n * 100 + 50,
        "output_tokens": n * 20 + 10,
        "total_tokens": n * 120 + 60,
        "cost_usd": round(n * 0.001 + 0.002, 6),
        "usage_confirmed": True,
    }
    if mu_override:
        mu.update(mu_override)
    if drop_mu_key is not None:
        mu.pop(drop_mu_key, None)
    return {
        "status": "failed",
        "received": n,
        "saved": 0,
        "rejected": n - f_cnt,
        "skipped_existing": 0,
        "failed": f_cnt,
        "has_unknown_side_effect": False,
        "failed_items": f_items,
        "model_usage": mu,
    }


def _check_mini_failed(resp: dict[str, Any], items: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> bool:
    try:
        validated = h._validate_receipt_response(
            "ingest", resp, expected_received=len(jobs), expected_status="failed", expected_jobs=jobs
        )
        h._validate_receipt_items_list(items, jobs, expected_response=validated)
        return True
    except ValueError:
        return False


@pytest.mark.asyncio
async def test_final_contract_valid_complete_failed_receipt_passes_both_backend_and_mini() -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-ok", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id="r-ok", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-ok")
    assert rep["run_status"] == "completed_with_failures"
    assert rep["token_usage"]["usage_confirmed"] is True
    assert _check_mini_failed(resp, db.items, jobs) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case_name,override_kwargs",
    [
        ("wrong_index", {"failed_items_override": [{"item_index": 0, "url": "https://www.104.com.tw/job/r6-0", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("duplicate_index", {"failed_count_override": 2, "failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}, {"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("out_of_range_index", {"failed_items_override": [{"item_index": 9, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("url_mismatch", {"failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/wrong", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("missing_url", {"failed_items_override": [{"item_index": 1, "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("item_unknown_se_batch_false", {"failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": True}]}),
        ("count_mismatch", {"failed_count_override": 2}),
    ],
)
async def test_final_contract_failed_items_parity_backend_and_mini(
    case_name: str, override_kwargs: dict[str, Any]
) -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], **override_kwargs)
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-fi-{case_name}", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id=f"r-fi-{case_name}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-fi-{case_name}")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_count_key", ["rejected", "skipped_existing"])
async def test_final_contract_failed_receipt_missing_category_counts_rejected_both_ends(
    missing_count_key: str,
) -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    resp.pop(missing_count_key)
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-mc-{missing_count_key}", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id=f"r-mc-{missing_count_key}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-mc-{missing_count_key}")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing_key",
    ["total_calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd", "usage_confirmed"],
)
async def test_final_contract_normal_failed_receipt_missing_any_usage_key_rejected(missing_key: str) -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], drop_mu_key=missing_key)
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-miss-{missing_key}", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id=f"r-miss-{missing_key}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-miss-{missing_key}")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_mu",
    [
        {"cost_usd": float("nan")},
        {"cost_usd": float("inf")},
        {"cost_usd": -0.001},
        {"total_calls": True},
        {"input_tokens": "250"},
    ],
)
async def test_final_contract_invalid_usage_types_rejected_both_ends(bad_mu: dict[str, Any]) -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], mu_override=bad_mu)
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-bad-mu", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id="r-bad-mu", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-bad-mu")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item_idx,url_mode",
    [
        (1, "null"),
        (1, "missing"),
        (0, "null"),
        (0, "missing"),
    ],
)
async def test_final_contract_item_source_job_url_required_for_all_items(item_idx: int, url_mode: str) -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-url-{item_idx}-{url_mode}", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id=f"r-url-{item_idx}-{url_mode}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    if url_mode == "null":
        db.items[item_idx]["source_job_url"] = None
    else:
        db.items[item_idx].pop("source_job_url", None)

    rep = await build_run_reconciliation_report(lambda: db, f"r-url-{item_idx}-{url_mode}")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert f"invalid_item_url:b1:{item_idx}" in rep["receipts"][0]["unconfirmed_reasons"]
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
async def test_final_contract_manual_reconcile_requires_explicit_flags() -> None:
    jobs = [_job(0).model_dump(mode="json"), _job(1).model_dump(mode="json")]
    # Missing manual_audit=True on reconciled_manually=True receipt must NOT be treated as confirmed!
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    resp["reconciled_manually"] = True
    resp["model_usage"] = {"usage_confirmed": True}
    db = _UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-man-bad", "batch_id": "b1", "status": "failed", "response": resp})
    _seed_batch_items_and_usage(db, run_id="r-man-bad", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-man-bad")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("contradiction", [{"stage": "hard_filter"}, {"model_calls": 2}])
async def test_close_isolated_batch_rejects_contradictory_items_between_status_and_audit(
    tmp_path: Path, contradiction: dict[str, Any]
) -> None:
    """Defect #4: close_isolated_batch must fail closed if receipt-status.items and run-audit.items disagree on stage or model_calls."""
    j_path = tmp_path / "contradict_items.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=0)
    resp_body = {"status": "success", "received": 10, "saved": 0}
    status_items = [
        {
            "item_index": i,
            "source_job_url": job["url"],
            "item_status": "rejected",
            "stage": "layer2_llm_judge",
            "decision": "X",
            "has_unknown_side_effect": False,
            "model_calls": 1,
        }
        for i, job in enumerate(seeded["iso_jobs"])
    ]
    # Same URLs and total counts (saved=0, rejected=10), but item 0 contradicts receipt-status!
    audit_items = [
        {**it, "batch_id": seeded["iso_batch_id"], **contradiction}
        if i == 0
        else {**it, "batch_id": seeded["iso_batch_id"]}
        for i, it in enumerate(status_items)
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": "ingest",
                    "run_id": seeded["run_id"],
                    "batch_id": seeded["iso_batch_id"],
                    "status": "completed",
                    "response": resp_body,
                    "items": status_items,
                },
            )
        if request.url.path == f"/internal/leads/run-audit/{seeded['run_id']}":
            return httpx.Response(
                200,
                json={
                    "run_id": seeded["run_id"],
                    "run_status": "completed",
                    "receipts": [
                        {
                            "action": "ingest",
                            "run_id": seeded["run_id"],
                            "batch_id": seeded["iso_batch_id"],
                            "status": "completed",
                            "response": resp_body,
                            "usage_confirmed": True,
                            "unconfirmed_reasons": [],
                            "cost_usd": 0.01,
                        }
                    ],
                    "items": audit_items,
                    "token_usage": {"usage_confirmed": True, "cost_usd": 0.01},
                },
            )
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(RuntimeError, match="contradict receipt-status items"):
            await h.close_isolated_batch(
                journal,
                "http://testserver",
                "tok-r6",
                run_id=seeded["run_id"],
                batch_id=seeded["iso_batch_id"],
                audit_reason="mismatch check",
                http_client=client,
            )
    assert journal.db.execute("SELECT terminal_status, response FROM batches WHERE id=?", (seeded["iso_pk"],)).fetchone() == (
        "isolated_pending",
        None,
    )
    journal.db.close()


@pytest.mark.asyncio
async def test_resume_unsent_for_run_recovers_server_completed_downstream_without_duplicate_post(tmp_path: Path) -> None:
    """When SQLite lacks a trigger-downstream row but server already completed it, resume_unsent_for_run must recover via receipt-status with 0 POSTs."""
    j_path = tmp_path / "resume_ds_recover.sqlite3"
    journal, seeded = _seed_isolated_run(j_path, completed_saved=2, extra_unsent=0)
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
        res = await h.resume_unsent_for_run(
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
