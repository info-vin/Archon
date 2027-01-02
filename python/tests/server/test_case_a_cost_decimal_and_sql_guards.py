"""Case A r3 tests: exact numeric(10,6) Decimal cost reconciliation and manual SQL consistency guards."""

from __future__ import annotations

import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvester_receipts import validate_receipt_response, validate_run_audit_batch_parity  # noqa: E402
from scripts.reconcile_lead_run_sql import generate_reconciliation_sql  # noqa: E402

from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from src.server.services.lead_receipt_validation import (  # noqa: E402
    COST_TOLERANCE_USD,
    costs_within_tolerance,
    parse_nonneg_cost_decimal,
    validate_model_usage_summary,
)
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.token_usage_service import ReceiptUsageRecord, ReceiptUsageTracker  # noqa: E402
from tests.server.p2_review_closure_helpers import UsageMemDB, make_job  # noqa: E402


def _make_batch12_five_request_db(
    *,
    receipt_cost_usd: Any,
    row_costs: list[Any],
    run_id: str = "run-b12-decimal",
    batch_id: str = "batch-12",
) -> tuple[UsageMemDB, list[dict[str, Any]], dict[str, Any]]:
    """Build an isolated 10-item failed batch matching production batch 12 (5 requests, 8307 in / 611 out)."""
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    urls = [str(j["url"]) for j in jobs]
    failed_idx = 9
    # 5 distinct requests: 1 batch HyDE + 4 item LLM judge calls summing to input=8307, output=611
    token_splits = [(1607, 111, None, "lead_evaluator_ALICE_HYDE_BASELINE"), (1700, 125, 6, "lead_evaluator_ALICE_LEAD_JUDGE"), (1700, 125, 7, "lead_evaluator_ALICE_LEAD_JUDGE"), (1650, 125, 8, "lead_evaluator_ALICE_LEAD_JUDGE"), (1650, 125, 9, "lead_evaluator_ALICE_LEAD_JUDGE")]
    assert len(row_costs) == len(token_splits)
    assert sum(t[0] for t in token_splits) == 8307 and sum(t[1] for t in token_splits) == 611

    resp: dict[str, Any] = {
        "status": "failed", "received": 10, "saved": 0, "rejected": 9, "skipped_existing": 0, "failed": 1,
        "has_unknown_side_effect": False, "error_code": "judge_invalid_json",
        "failed_items": [{"item_index": failed_idx, "url": urls[failed_idx], "stage": "layer2_llm_judge", "error_code": "judge_invalid_json", "has_unknown_side_effect": False}],
        "model_usage": {
            "total_calls": 5, "input_tokens": 8307, "output_tokens": 611, "total_tokens": 8918,
            "cost_usd": receipt_cost_usd, "cost_status": "confirmed", "usage_confirmed": True, "unconfirmed_reasons": [],
        },
    }
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": run_id, "batch_id": batch_id, "status": "failed", "response": resp})
    for idx in range(10):
        in_llm = idx >= 6
        db.items.append({
            "action": "ingest", "run_id": run_id, "batch_id": batch_id, "item_index": idx,
            "source_job_url": urls[idx], "item_status": "failed" if idx == failed_idx else "rejected",
            "decision": "technical_failure" if idx == failed_idx else "rejected",
            "stage": "layer2_llm_judge" if in_llm else "layer1_5_hard_filter",
            "error_code": "judge_invalid_json" if idx == failed_idx else None,
            "has_unknown_side_effect": False, "lead_id": None, "model_calls": 1 if in_llm else 0,
        })
    for i, ((in_t, out_t, item_idx, ctx), row_cost) in enumerate(zip(token_splits, row_costs, strict=True), start=1):
        db.usage.append({
            "id": f"u-{i}", "request_id": f"req-b12-{i}", "run_id": run_id, "batch_id": batch_id,
            "item_index": item_idx, "input_tokens": in_t, "output_tokens": out_t, "total_tokens": in_t + out_t,
            "cost_usd": row_cost, "context_type": ctx,
        })
    return db, jobs, resp


@pytest.mark.asyncio
async def test_batch12_real_numbers_exact_one_microdollar_passes_audit_and_parity() -> None:
    """Real batch 12 boundary: 0.003347 vs 0.003346 fails float math.isclose, must pass exact Decimal numeric(10,6) audit."""
    assert not math.isclose(0.003346, 0.003347, abs_tol=1e-6)
    assert COST_TOLERANCE_USD == Decimal("0.000001")

    # 5 numeric(10,6) rows summing exactly to 0.003347
    row_costs = [0.000669, 0.000670, 0.000669, 0.000670, 0.000669]
    db, jobs, resp = _make_batch12_five_request_db(receipt_cost_usd=0.003346, row_costs=row_costs)

    rep = await build_run_reconciliation_report(lambda: db, "run-b12-decimal")
    assert rep["run_status"] == "completed_with_failures"
    assert rep["token_usage"]["usage_confirmed"] is True
    assert rep["token_usage"]["unconfirmed_reasons"] == []
    assert rep["token_usage"]["input_tokens"] == 8307
    assert rep["token_usage"]["output_tokens"] == 611
    assert rep["token_usage"]["cost_usd"] == 0.003347
    assert rep["receipts"][0]["usage_confirmed"] is True
    assert rep["receipts"][0]["cost_usd"] == 0.003347

    # Adjacent mini parity validator must also accept exact 1-microdollar difference
    validate_run_audit_batch_parity(
        rep, run_id="run-b12-decimal", batch_id="batch-12", terminal_status="failed",
        expected_inner="failed", jobs=jobs, validated_resp=resp, checked_items=db.items,
    )


@pytest.mark.asyncio
async def test_float_accumulation_drift_eliminated_and_tracker_uses_exact_decimal() -> None:
    """Multi-row float drift (33*0.0001 + 0.000047) and ReceiptUsageTracker stay exact in Decimal."""
    float_sum = sum([0.0001] * 33) + 0.000047
    assert not math.isclose(0.003346, float_sum, abs_tol=1e-6)

    db = UsageMemDB()
    jobs = [make_job(0).model_dump(mode="json")]
    resp = {
        "status": "success", "received": 1, "saved": 1,
        "model_usage": {
            "total_calls": 34, "input_tokens": 3400, "output_tokens": 340, "total_tokens": 3740,
            "cost_usd": 0.003346, "usage_confirmed": True,
        },
    }
    db.receipts.append({"action": "ingest", "run_id": "run-acc", "batch_id": "b1", "status": "completed", "response": resp})
    db.items.append({
        "action": "ingest", "run_id": "run-acc", "batch_id": "b1", "item_index": 0,
        "source_job_url": jobs[0]["url"], "item_status": "saved", "stage": "persist_leads",
        "has_unknown_side_effect": False, "model_calls": 33,
    })
    db.usage.append({
        "id": "u-hyde", "request_id": "req-hyde", "run_id": "run-acc", "batch_id": "b1", "item_index": None,
        "input_tokens": 100, "output_tokens": 10, "total_tokens": 110, "cost_usd": 0.000047,
        "context_type": "lead_evaluator_ALICE_HYDE_BASELINE",
    })
    for i in range(33):
        db.usage.append({
            "id": f"u-{i}", "request_id": f"req-{i}", "run_id": "run-acc", "batch_id": "b1", "item_index": 0,
            "input_tokens": 100, "output_tokens": 10, "total_tokens": 110, "cost_usd": 0.0001,
            "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
        })

    rep = await build_run_reconciliation_report(lambda: db, "run-acc")
    assert rep["token_usage"]["usage_confirmed"] is True
    assert rep["token_usage"]["cost_usd"] == 0.003347

    tracker = ReceiptUsageTracker(
        records=[
            ReceiptUsageRecord(f"r-{i}", "m", "gemini", 100, 10, 0.0001, "ctx", "run-acc", "b1", 0)
            for i in range(33)
        ] + [ReceiptUsageRecord("r-h", "m", "gemini", 100, 10, 0.000047, "ctx", "run-acc", "b1", None)]
    )
    assert tracker.summary()["cost_usd"] == 0.003347


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt_cost,actual_cost,should_pass",
    [
        (0.003346, Decimal("0.003347"), True),
        (0.003347, Decimal("0.003346"), True),
        (0.003348, Decimal("0.003346"), False),
        (0.003345, Decimal("0.003347"), False),
        (0.0033471, Decimal("0.003346"), False),  # 1.1 microdollars -> must NOT loosen 1-microdollar tolerance
        (10000.000001, Decimal("10000.000000"), True),
        (10000.000002, Decimal("10000.000000"), False),  # math.isclose rel_tol=1e-9 falsely allowed up to 1e-5!
        (Decimal("1000000.000001"), Decimal("1000000.000000"), True),
        (Decimal("1000000.000002"), Decimal("1000000.000000"), False),
    ],
)
async def test_cost_tolerance_strict_one_microdollar_and_no_rel_tol_masking_on_large_amounts(
    receipt_cost: Any, actual_cost: Decimal, should_pass: bool
) -> None:
    """Reject diffs > 1 microdollar (including sub-microdollar excess and large amounts where rel_tol would mask errors)."""
    assert costs_within_tolerance(receipt_cost, actual_cost) is should_pass
    mu = {"total_calls": 5, "input_tokens": 8307, "output_tokens": 611, "total_tokens": 8918, "cost_usd": receipt_cost, "usage_confirmed": True}
    stats = {"calls": 5, "in_tok": 8307, "out_tok": 611, "cost": actual_cost}
    reasons = validate_model_usage_summary("b12", mu, stats, require_complete=True)
    if should_pass:
        assert reasons == []
    else:
        assert "batch_usage_cost_mismatch:b12" in reasons

    # Verify full run-audit also rejects 2-microdollar diff on batch 12
    if receipt_cost == 0.003345:
        db, jobs, resp = _make_batch12_five_request_db(receipt_cost_usd=0.003345, row_costs=[0.000669, 0.000670, 0.000669, 0.000670, 0.000669])
        rep = await build_run_reconciliation_report(lambda: db, "run-b12-decimal")
        assert rep["token_usage"]["usage_confirmed"] is False
        assert "batch_usage_cost_mismatch:batch-12" in rep["receipts"][0]["unconfirmed_reasons"]
        # Mini parity validator also blocks if a tampered audit_rec reports cost_usd differing by > 1 microdollar
        tampered = {**rep, "receipts": [{**rep["receipts"][0], "usage_confirmed": True, "unconfirmed_reasons": [], "cost_usd": 0.003347}]}
        with pytest.raises(RuntimeError, match="cost_usd"):
            validate_run_audit_batch_parity(
                tampered, run_id="run-b12-decimal", batch_id="batch-12", terminal_status="failed",
                expected_inner="failed", jobs=jobs, validated_resp=resp, checked_items=db.items,
            )


@pytest.mark.parametrize(
    "bad_val",
    [
        None, True, False, "0.003346", "", -0.000001, -1, Decimal("-0.000001"),
        float("nan"), float("inf"), float("-inf"),
        Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity"),
    ],
)
def test_invalid_cost_values_rejected_across_validators(bad_val: Any) -> None:
    """Reject NaN, sNaN, Inf, negatives, booleans, None, and strings in all cost validation helpers."""
    assert parse_nonneg_cost_decimal(bad_val) is None
    assert costs_within_tolerance(bad_val, Decimal("0.003346")) is False
    assert costs_within_tolerance(Decimal("0.003346"), bad_val) is False
    mu = {"total_calls": 1, "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "cost_usd": bad_val, "usage_confirmed": True}
    reasons = validate_model_usage_summary("b-inv", mu, {"calls": 1, "in_tok": 10, "out_tok": 5, "cost": Decimal("0")}, require_complete=True)
    assert "invalid_batch_usage_cost:b-inv" in reasons


def test_reconcile_lead_run_sql_blocks_contradictory_failed_stage_error_calls_and_unconfirmed_reasons() -> None:
    """reconcile_lead_run_sql must refuse UPDATE on failed stage/error contradiction, model_calls overflow, or unconfirmed_reasons."""
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    urls, p_hash = [str(j["url"]) for j in jobs], compute_payload_hash(jobs)

    def _base_items() -> list[dict[str, Any]]:
        return [
            {
                "item_index": i, "source_job_url": urls[i], "payload_hash": compute_payload_hash(jobs[i]),
                "item_status": "failed" if i == 9 else "rejected", "decision": "technical_failure" if i == 9 else "rejected",
                "stage": "layer2_llm_judge" if i >= 6 else "layer1_5_hard_filter",
                "error_code": "judge_invalid_json" if i == 9 else None,
                "has_unknown_side_effect": False, "model_calls": 1 if i >= 6 else 0,
            }
            for i in range(10)
        ]

    base_usage: dict[str, Any] = {
        "total_calls": 5, "input_tokens": 8307, "output_tokens": 611, "total_tokens": 8918,
        "cost_usd": 0.003346, "cost_status": "confirmed", "usage_confirmed": True, "unconfirmed_reasons": [],
    }

    def _call(items: list[dict[str, Any]], usage: dict[str, Any]) -> str:
        return generate_reconciliation_sql(
            run_id="run-1226", batch_id="b12", payload_hash=p_hash, urls=urls, day="2026-12-26",
            saved=0, rejected=9, skipped_existing=0, failed=1, failed_urls=[urls[9]],
            failed_stage="layer2_llm_judge", failed_error_code="judge_invalid_json",
            manual_audit_confirmed=True, usage_confirmed=True, item_audits=items, model_usage=usage,
        )

    # 1. Failed item stage contradicts summary failed_stage
    bad_stage = _base_items()
    bad_stage[9]["stage"] = "persist_leads"
    with pytest.raises(ValueError, match="failed stage"):
        _call(bad_stage, base_usage)

    # 2. Failed item error_code contradicts summary failed_error_code (wrong value or missing)
    for bad_ec in ("db_write_error", None, ""):
        bad_code_items = _base_items()
        bad_code_items[9]["error_code"] = bad_ec
        with pytest.raises(ValueError, match="error_code"):
            _call(bad_code_items, base_usage)

    # 3. Item model_calls sum exceeds summary total_calls (sum overflow & single-item overflow)
    overflow_sum = _base_items()
    for i in range(6):
        overflow_sum[i]["model_calls"] = 1  # total = 10 > total_calls=5
    with pytest.raises(ValueError, match="model_calls sum.*exceeds"):
        _call(overflow_sum, base_usage)

    overflow_single = _base_items()
    overflow_single[9]["model_calls"] = 6
    with pytest.raises(ValueError, match="model_calls sum.*exceeds"):
        _call(overflow_single, base_usage)

    # 4. usage_confirmed=True with non-empty or non-list unconfirmed_reasons, or non-confirmed cost_status
    for bad_usage in (
        {**base_usage, "unconfirmed_reasons": ["missing_pricing:gemini"]},
        {**base_usage, "unconfirmed_reasons": "missing_pricing"},
        {**base_usage, "unconfirmed_reasons": None},
        {**base_usage, "cost_status": "unknown"},
    ):
        with pytest.raises(ValueError, match="unconfirmed_reasons|cost_status"):
            _call(_base_items(), bad_usage)

    # Also verify receipt validators reject usage_confirmed=True + non-empty unconfirmed_reasons
    bad_mu_reasons = validate_model_usage_summary(
        "b12", {**base_usage, "unconfirmed_reasons": ["missing_pricing"]},
        {"calls": 5, "in_tok": 8307, "out_tok": 611, "cost": Decimal("0.003347")}, require_complete=True,
    )
    assert "unconfirmed_batch_usage:b12" in bad_mu_reasons
    with pytest.raises(ValueError, match="unconfirmed_reasons"):
        validate_receipt_response(
            "ingest",
            {
                "status": "failed", "received": 10, "saved": 0, "rejected": 9, "skipped_existing": 0, "failed": 1,
                "has_unknown_side_effect": False, "failed_items": [{"item_index": 9, "url": urls[9], "has_unknown_side_effect": False}],
                "model_usage": {**base_usage, "unconfirmed_reasons": ["missing_pricing"]},
            },
            expected_received=10, expected_status="failed", expected_jobs=jobs,
        )

    # 5. Valid consistent payload emits guarded transactional UPDATE + INSERT
    sql = _call(_base_items(), base_usage)
    assert "UPDATE public.lead_receipts" in sql and "INSERT INTO public.lead_receipt_items" in sql
    assert '"cost_usd": 0.003346' in sql


@pytest.mark.parametrize(
    "bad_cost",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        -1.0,
        -0.000001,
        True,
        False,
        None,
        "0.001",
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("-0.000001"),
    ],
)
def test_receipt_usage_tracker_invalid_cost_reports_unknown_and_none(bad_cost: Any) -> None:
    """r4: ReceiptUsageTracker.summary() must never coerce NaN/Inf/negative/bool/None record cost into 0.0."""
    tracker = ReceiptUsageTracker(
        records=[ReceiptUsageRecord("id", "m", "p", 1, 2, bad_cost, None, None, None, 0)]
    )
    summary = tracker.summary()
    assert summary["usage_confirmed"] is False
    assert summary["cost_status"] == "unknown"
    assert summary["cost_usd"] is None
    assert "invalid_record_cost" in summary["unconfirmed_reasons"]  # type: ignore[operator]
    assert tracker.has_unconfirmed_usage(0) is True
    assert tracker.has_unconfirmed_usage(None) is True


@pytest.mark.parametrize("zero_cost", [0, 0.0, Decimal("0")])
def test_receipt_usage_tracker_valid_zero_remains_confirmed(zero_cost: Any) -> None:
    """Valid zero-cost records (e.g., local ollama) remain confirmed with cost_usd=0.0."""
    tracker = ReceiptUsageTracker(
        records=[ReceiptUsageRecord("id-0", "llama3", "ollama", 100, 20, zero_cost, None, None, None, 0)]
    )
    summary = tracker.summary()
    assert summary["usage_confirmed"] is True
    assert summary["cost_status"] == "confirmed"
    assert summary["cost_usd"] == 0.0
    assert summary["unconfirmed_reasons"] == []
    assert tracker.has_unconfirmed_usage(0) is False
