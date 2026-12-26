"""Group 1 TDD regression tests for P2 closure: close-isolated-batch ASGI & audit contract."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvester_closure import close_isolated_batch  # noqa: E402
from scripts.mac_run_harvester import build_child_args  # noqa: E402
from scripts.reconcile_lead_run import extract_unresolved_batch_details  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from tests.server.p2_review_closure_helpers import (  # noqa: E402
    UsageMemDB,
    make_receipt_asgi_app,
    seed_batch_items_and_usage,
    seed_isolated_run,
)


@pytest.mark.asyncio
async def test_group1_close_isolated_batch_validation_atomicity_downstream_and_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ASGI integration with real build_run_reconciliation_report + query_receipt_status: mixed pending/legacy batch, cross-batch duplicate request_id, persist-before-POST downstream recovery, and tool sync."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    j_path = tmp_path / "g1.sqlite3"
    journal, seeded = seed_isolated_run(j_path, completed_saved=0)
    db = UsageMemDB()
    b1_jobs = [job.model_dump(mode="json") for job in seeded["all_jobs"][:10]]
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

    app = make_receipt_asgi_app()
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
            with pytest.raises(RuntimeError, match="server status is 'pending'"):
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="still pending", http_client=client,
                )
            assert journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])

            iso_receipt = db.receipts[1]
            iso_receipt["status"] = "completed"
            iso_receipt["response"] = {"status": "success", "received": 10, "saved": 2}
            with pytest.raises(RuntimeError):
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="no items", http_client=client,
                )

            seed_batch_items_and_usage(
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
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="dup req", http_client=client,
                )

            db.usage.pop()
            mixed_audit = await build_run_reconciliation_report(lambda: db, seeded["run_id"])
            assert mixed_audit["token_usage"]["usage_confirmed"] is False
            assert mixed_audit["token_usage"]["cost_usd"] is None
            b2_audit_ok = next(r for r in mixed_audit["receipts"] if r["batch_id"] == seeded["iso_batch_id"])
            assert b2_audit_ok["usage_confirmed"] is True
            assert b2_audit_ok["cost_usd"] == 0.012

            with pytest.raises(httpx.HTTPStatusError):
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
                )
            assert not journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])
            assert journal.totals() == {"received": 20, "saved": 2}
            ds_row = journal.get_batch_by_action("trigger-downstream")
            assert ds_row is not None and ds_row["response"] is None and ds_row["replay_blocked"] is True
            assert ds_post_attempts == 0

            mock_sched._scheduler.running = True
            with pytest.raises(RuntimeError, match="Unresolved trigger-downstream batch remains blocked"):
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
                )
            assert ds_post_attempts == 0

            db.receipts.append({
                "action": "trigger-downstream",
                "run_id": seeded["run_id"],
                "batch_id": DOWNSTREAM_BATCH_ID,
                "payload_hash": compute_payload_hash({"action": "trigger-downstream", "run_id": seeded["run_id"]}),
                "status": "completed",
                "response": {"status": "triggered", "triggered": ["alice"]},
            })
            res = await close_isolated_batch(
                journal, "http://testserver", "tok-r6",
                run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
            )
            assert res["already_closed"] is True
            assert res["status"] == "completed"
            assert res["saved"] == 2
            assert res["downstream_triggered"] is True
            assert ds_post_attempts == 0

            res_again = await close_isolated_batch(
                journal, "http://testserver", "tok-r6",
                run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="verified on supabase", http_client=client,
            )
            assert res_again["already_closed"] is True
            assert res_again["downstream_triggered"] is True
            assert ds_post_attempts == 0

    inspected = inspect_journal(j_path)
    assert inspected["isolated_pending_batches"] == []
    assert inspected["summary"]["isolated_pending_batches"] == 0
    assert inspected["summary"]["closed_isolated_batches"] == 1
    assert inspected["summary"]["saved_leads"] == 2
    assert extract_unresolved_batch_details(j_path) == []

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
    journal, seeded = seed_isolated_run(j_path, completed_saved=0)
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
                await close_isolated_batch(
                    journal, "http://testserver", "tok-r6",
                    run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], audit_reason="check contract", http_client=client,
                )
            assert journal.has_isolated_pending(run_id=seeded["run_id"], day=seeded["day"])
    journal.db.close()
