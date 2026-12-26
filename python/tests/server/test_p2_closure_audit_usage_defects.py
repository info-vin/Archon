"""Group 3 & Defects 3/5/6 TDD regression tests: run-audit token_usage integrity and consistency."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from tests.server.p2_review_closure_helpers import UsageMemDB, make_job, seed_batch_items_and_usage  # noqa: E402


@pytest.mark.asyncio
async def test_group3_run_audit_usage_integrity_and_valid_hyde() -> None:
    """Reject duplicate request_id, orphan batch/index, excess/missing calls, invalid cost/tokens; allow valid batch-level HyDE."""
    def _base_db() -> UsageMemDB:
        db = UsageMemDB()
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

    db_hyde = _base_db()
    db_hyde.usage.append({
        "id": "u-hyde", "request_id": "req-hyde", "run_id": "r3", "batch_id": "b1", "item_index": None,
        "input_tokens": 50, "output_tokens": 10, "total_tokens": 60,
        "cost_usd": 0.005, "context_type": "lead_evaluator_ALICE_HYDE_BASELINE",
    })
    rep_hyde = await build_run_reconciliation_report(lambda: db_hyde, "r3")
    assert rep_hyde["token_usage"]["usage_confirmed"] is True
    assert rep_hyde["token_usage"]["cost_usd"] == 0.015

    db_dup = _base_db()
    db_dup.usage.append({**db_dup.usage[0], "id": "u2"})
    rep_dup = await build_run_reconciliation_report(lambda: db_dup, "r3")
    assert rep_dup["token_usage"]["usage_confirmed"] is False
    assert rep_dup["token_usage"]["cost_usd"] is None

    db_ob = _base_db()
    db_ob.usage.append({**db_ob.usage[0], "id": "u2", "request_id": "req-2", "batch_id": "ghost-batch"})
    assert (await build_run_reconciliation_report(lambda: db_ob, "r3"))["token_usage"]["usage_confirmed"] is False

    db_oi = _base_db()
    db_oi.usage.append({**db_oi.usage[0], "id": "u2", "request_id": "req-2", "item_index": 99})
    assert (await build_run_reconciliation_report(lambda: db_oi, "r3"))["token_usage"]["usage_confirmed"] is False

    db_none_bad = _base_db()
    db_none_bad.usage.append({
        "id": "u2", "request_id": "req-2", "run_id": "r3", "batch_id": "b1", "item_index": None,
        "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "cost_usd": 0.001, "context_type": "other_call",
    })
    assert (await build_run_reconciliation_report(lambda: db_none_bad, "r3"))["token_usage"]["usage_confirmed"] is False

    db_ex = _base_db()
    db_ex.usage.append({**db_ex.usage[0], "id": "u2", "request_id": "req-2"})
    assert (await build_run_reconciliation_report(lambda: db_ex, "r3"))["token_usage"]["usage_confirmed"] is False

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
async def test_defect3_missing_hyde_or_mismatched_model_usage_blocks_confirmation() -> None:
    """Defect #3: Deleting the batch-level HyDE row (11 -> 10 calls) or mismatching model_usage summary fails closed."""
    db = UsageMemDB()
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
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
    seed_batch_items_and_usage(db, run_id="r-hyde", batch_id="b1", jobs=jobs, saved_count=0)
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
    db = UsageMemDB()
    jobs = [make_job(0).model_dump(mode="json")]
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-d56",
        "batch_id": "b1",
        "status": "completed",
        "response": {"status": "failed", "received": 1, "saved": 0, "failed": 1},
    })
    seed_batch_items_and_usage(db, run_id="r-d56", batch_id="b1", jobs=jobs, saved_count=0)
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
    db = UsageMemDB()
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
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
    seed_batch_items_and_usage(db, run_id="r-mu", batch_id="b1", jobs=jobs, saved_count=0)

    rep = await build_run_reconciliation_report(lambda: db, "r-mu")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert expected_reason in rep["receipts"][0]["unconfirmed_reasons"]


@pytest.mark.asyncio
async def test_defect6b_completed_success_receipt_with_failed_item_is_inconsistent() -> None:
    """Defect #6b: Outer completed + inner success receipt with any failed item must never report completed/confirmed."""
    db = UsageMemDB()
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    db.receipts.append({
        "action": "ingest",
        "run_id": "r-item-fail",
        "batch_id": "b1",
        "status": "completed",
        "response": {"status": "success", "received": 2, "saved": 0},
    })
    seed_batch_items_and_usage(db, run_id="r-item-fail", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)

    rep = await build_run_reconciliation_report(lambda: db, "r-item-fail")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert "contradictory_completed_item_failed:b1" in rep["receipts"][0]["unconfirmed_reasons"]
