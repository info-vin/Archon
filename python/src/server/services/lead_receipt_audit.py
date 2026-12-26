"""Auditable per-item receipt helpers, run reconciliation, and verifiable ROI metrics."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeGuard

from fastapi import HTTPException

from ..auth.internal_auth import TERMINAL_RECEIPT_ITEM_STATUSES
from ..repositories.lead_receipt_repository import (
    LeadReceiptUnavailableError,
    list_receipt_items,
    list_run_receipts,
    list_run_token_usage,
    upsert_receipt_items,
)
from .lead_receipts import compute_payload_hash
from .token_usage_service import ReceiptUsageTracker

_PRE_LLM_STAGES = frozenset(("dedup_existing_url", "layer1_5_hard_filter"))
_LLM_REQUIRED_STAGES = frozenset(("layer2_llm_judge", "layer2_dual_track_filter", "persist_leads"))


def init_receipt_item_record(
    *,
    run_id: str | None,
    batch_id: str | None,
    item_index: int,
    job: Any,
) -> dict[str, Any]:
    """Initialize a per-item receipt tracking record."""
    job_payload = job.model_dump(mode="json") if hasattr(job, "model_dump") else dict(job)
    return {
        "action": "ingest",
        "run_id": run_id or "",
        "batch_id": batch_id or "",
        "item_index": item_index,
        "source_job_url": getattr(job, "url", None),
        "payload_hash": compute_payload_hash(job_payload),
        "item_status": "pending",
        "decision": None,
        "stage": None,
        "error_code": None,
        "error_detail": None,
        "has_unknown_side_effect": False,
        "lead_id": None,
        "model_calls": 0,
    }


def set_receipt_item_state(
    record: dict[str, Any],
    *,
    item_status: str,
    decision: str | None = None,
    stage: str | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
    has_unknown_side_effect: bool = False,
    lead_id: str | None = None,
) -> None:
    """Update a tracked receipt item record in-place with terminal or failure state."""
    record["item_status"] = item_status
    record["decision"] = decision
    record["stage"] = stage
    record["error_code"] = error_code
    record["error_detail"] = error_detail
    record["has_unknown_side_effect"] = has_unknown_side_effect
    record["lead_id"] = lead_id


def apply_unconfirmed_usage_flags(
    item_records: list[dict[str, Any]],
    usage_tracker: ReceiptUsageTracker | None,
) -> None:
    """Propagate item/batch unconfirmed usage flags onto tracked item records."""
    if usage_tracker is None:
        return
    batch_unconfirmed = usage_tracker.has_unconfirmed_usage(None) and (None in usage_tracker.unconfirmed_items)
    for rec in item_records:
        idx = rec.get("item_index")
        item_unconfirmed = isinstance(idx, int) and usage_tracker.has_unconfirmed_usage(idx)
        batch_applies = batch_unconfirmed and rec.get("stage") not in _PRE_LLM_STAGES
        if item_unconfirmed or batch_applies:
            rec["has_unknown_side_effect"] = True


def build_failure_receipt(
    *,
    received: int,
    item_records: list[dict[str, Any]],
    usage_tracker: ReceiptUsageTracker | None = None,
    default_error_code: str = "lead_triage_error",
    force_unknown_side_effect: bool = False,
) -> dict[str, Any]:
    """Build a deterministic, non-leaky failure-closure receipt from per-item states."""
    apply_unconfirmed_usage_flags(item_records, usage_tracker)

    saved = sum(1 for r in item_records if r.get("item_status") == "saved")
    rejected = sum(1 for r in item_records if r.get("item_status") == "rejected")
    skipped_existing = sum(1 for r in item_records if r.get("item_status") == "skipped_existing")
    failed_rows = [r for r in item_records if r.get("item_status") == "failed"]
    usage_unconfirmed = usage_tracker is not None and bool(usage_tracker.unconfirmed_items)
    has_unknown_side_effect = (
        force_unknown_side_effect
        or usage_unconfirmed
        or any(bool(r.get("has_unknown_side_effect")) for r in item_records)
    )
    failed_items = [
        {
            "item_index": r.get("item_index"),
            "url": r.get("source_job_url"),
            "stage": r.get("stage"),
            "error_code": r.get("error_code") or default_error_code,
            "has_unknown_side_effect": bool(r.get("has_unknown_side_effect")),
        }
        for r in failed_rows
    ]
    model_usage = (
        usage_tracker.summary()
        if usage_tracker is not None
        else {"total_calls": 0, "cost_usd": None, "usage_confirmed": False, "unconfirmed_reasons": ["no_usage_tracker"]}
    )
    return {
        "status": "failed",
        "received": received,
        "saved": saved,
        "rejected": rejected,
        "skipped_existing": skipped_existing,
        "failed": len(failed_rows),
        "has_unknown_side_effect": has_unknown_side_effect,
        "error_code": failed_items[0]["error_code"] if failed_items else default_error_code,
        "failed_items": failed_items,
        "model_usage": model_usage,
    }


def persist_receipt_items_sync(
    supabase: Any,
    run_id: str | None,
    batch_id: str | None,
    item_records: list[dict[str, Any]],
    usage_tracker: ReceiptUsageTracker | None = None,
) -> None:
    """Attach correlated model_calls, unconfirmed flags, and persist lead_receipt_items."""
    if not (run_id and batch_id and item_records):
        return
    apply_unconfirmed_usage_flags(item_records, usage_tracker)
    if usage_tracker is not None:
        for rec in item_records:
            idx = rec.get("item_index")
            if isinstance(idx, int):
                rec["model_calls"] = usage_tracker.count_for_item(idx)
    upsert_receipt_items(supabase, item_records)


def compute_verifiable_roi(
    *,
    token_cost_usd: float | None,
    dev_deploy_hours: float | None = None,
    maintenance_hours: float | None = None,
    hourly_rate_usd: float | None = None,
    infra_incremental_cost_usd: float | None = None,
    saved_manual_hours: float | None = None,
    manual_hourly_rate_usd: float | None = None,
    avoided_duplicate_cost_usd: float = 0.0,
    usage_confirmed: bool = True,
) -> dict[str, Any]:
    """Compute verifiable ROI per Phase 7.3.2 PRP; returns insufficient_data when inputs/usage/denominator missing."""
    required = (
        token_cost_usd,
        dev_deploy_hours,
        maintenance_hours,
        hourly_rate_usd,
        infra_incremental_cost_usd,
        saved_manual_hours,
        manual_hourly_rate_usd,
    )
    if not usage_confirmed or any(v is None for v in required):
        return {
            "roi_status": "insufficient_data",
            "roi": None,
            "total_investment_usd": None,
            "total_benefit_usd": None,
            "token_cost_usd": round(token_cost_usd, 6) if (usage_confirmed and token_cost_usd is not None) else None,
            "avoided_duplicate_cost_usd": round(avoided_duplicate_cost_usd, 6),
        }
    assert token_cost_usd is not None
    assert dev_deploy_hours is not None and maintenance_hours is not None and hourly_rate_usd is not None
    assert infra_incremental_cost_usd is not None and saved_manual_hours is not None and manual_hourly_rate_usd is not None
    total_investment = (
        (dev_deploy_hours + maintenance_hours) * hourly_rate_usd
        + infra_incremental_cost_usd
        + token_cost_usd
    )
    total_benefit = saved_manual_hours * manual_hourly_rate_usd + max(0.0, avoided_duplicate_cost_usd)
    if total_investment <= 0:
        return {
            "roi_status": "insufficient_data",
            "roi": None,
            "total_investment_usd": round(total_investment, 6),
            "total_benefit_usd": round(total_benefit, 6),
            "token_cost_usd": round(token_cost_usd, 6),
            "avoided_duplicate_cost_usd": round(avoided_duplicate_cost_usd, 6),
        }
    roi = (total_benefit - total_investment) / total_investment
    return {
        "roi_status": "computed",
        "roi": round(roi, 6),
        "total_investment_usd": round(total_investment, 6),
        "total_benefit_usd": round(total_benefit, 6),
        "token_cost_usd": round(token_cost_usd, 6),
        "avoided_duplicate_cost_usd": round(avoided_duplicate_cost_usd, 6),
    }


def _is_non_bool_int(val: Any) -> TypeGuard[int]:
    return isinstance(val, int) and not isinstance(val, bool)


def _validate_batch_audit_integrity(
    receipt: dict[str, Any],
    batch_items: list[dict[str, Any]],
    usage_counts_by_item: dict[tuple[str | None, int | None], int],
) -> list[str]:
    """Validate receipt/item/usage consistency for a single ingest receipt."""
    reasons: list[str] = []
    bid = str(receipt.get("batch_id") or "")
    r_status = receipt.get("status")
    resp = receipt.get("response")
    if r_status not in ("completed", "failed"):
        reasons.append(f"ingest_not_closed:{bid}:{r_status}")
        return reasons
    if not isinstance(resp, dict):
        reasons.append(f"missing_response:{bid}")
        return reasons

    received = resp.get("received")
    saved = resp.get("saved")
    if not _is_non_bool_int(received) or not _is_non_bool_int(saved) or received < 1 or saved < 0 or saved > received:
        reasons.append(f"invalid_response_counts:{bid}")
        return reasons

    if r_status == "failed":
        mu = resp.get("model_usage")
        if resp.get("has_unknown_side_effect") is not False:
            reasons.append(f"unknown_side_effect:{bid}")
        if not isinstance(mu, dict) or mu.get("usage_confirmed") is not True:
            reasons.append(f"unconfirmed_batch_usage:{bid}")

    if len(batch_items) != received:
        reasons.append(f"missing_or_incomplete_items:{bid}")
        return reasons

    seen_indices: set[int] = set()
    saved_in_items = 0
    for it in batch_items:
        idx = it.get("item_index")
        if not _is_non_bool_int(idx) or not (0 <= idx < received) or idx in seen_indices:
            reasons.append(f"invalid_item_index:{bid}:{idx}")
            continue
        seen_indices.add(idx)
        st = it.get("item_status")
        if st not in TERMINAL_RECEIPT_ITEM_STATUSES:
            reasons.append(f"non_terminal_item:{bid}:{idx}:{st}")
        if it.get("has_unknown_side_effect") is not False:
            reasons.append(f"item_unknown_side_effect:{bid}:{idx}")
        if st == "saved":
            saved_in_items += 1
        recorded_calls = int(it.get("model_calls") or 0)
        actual_usage_rows = usage_counts_by_item.get((bid, idx), 0)
        if recorded_calls > 0 and actual_usage_rows < recorded_calls:
            reasons.append(f"missing_token_usage_rows:{bid}:{idx}")
        elif recorded_calls == 0 and it.get("stage") in _LLM_REQUIRED_STAGES and actual_usage_rows == 0:
            reasons.append(f"untracked_llm_stage:{bid}:{idx}")

    if saved_in_items != saved:
        reasons.append(f"saved_count_mismatch:{bid}")
    return reasons


async def build_run_reconciliation_report(
    supabase_factory: Callable[[], Any],
    run_id: str,
) -> dict[str, Any]:
    """Read-only reconciliation report aggregating receipts, items, downstream count, and token usage."""
    try:
        supabase = supabase_factory()
        receipts = await asyncio.to_thread(list_run_receipts, supabase, run_id)
        items = await asyncio.to_thread(list_receipt_items, supabase, "ingest", run_id, None)
        usage_rows = await asyncio.to_thread(list_run_token_usage, supabase, run_id)
    except LeadReceiptUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc

    ingest_receipts = [r for r in receipts if r.get("action") == "ingest"]
    downstream_receipts = [r for r in receipts if r.get("action") == "trigger-downstream"]
    downstream_completed = sum(1 for r in downstream_receipts if r.get("status") == "completed")

    unique_saved_urls = {
        str(item["source_job_url"])
        for item in items
        if item.get("item_status") == "saved" and item.get("source_job_url")
    }

    unconfirmed_reasons: list[str] = []
    if not receipts and not items and not usage_rows:
        unconfirmed_reasons.append("run_not_found")
    for ds in downstream_receipts:
        if ds.get("status") not in ("completed", "failed"):
            unconfirmed_reasons.append(f"downstream_not_closed:{ds.get('status')}")

    items_by_batch: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        items_by_batch.setdefault(str(it.get("batch_id") or ""), []).append(it)
    usage_counts_by_item: dict[tuple[str | None, int | None], int] = {}
    for u in usage_rows:
        key = (u.get("batch_id"), u.get("item_index"))
        usage_counts_by_item[key] = usage_counts_by_item.get(key, 0) + 1
        cost_val = u.get("cost_usd")
        if cost_val is None or isinstance(cost_val, bool) or not isinstance(cost_val, (int, float)):
            unconfirmed_reasons.append("null_or_invalid_token_cost")

    for rec in ingest_receipts:
        bid = str(rec.get("batch_id") or "")
        unconfirmed_reasons.extend(
            _validate_batch_audit_integrity(rec, items_by_batch.get(bid, []), usage_counts_by_item)
        )

    if not ingest_receipts and (items or usage_rows):
        unconfirmed_reasons.append("missing_ingest_receipts")

    usage_confirmed = len(unconfirmed_reasons) == 0
    raw_cost = sum(float(u["cost_usd"]) for u in usage_rows if isinstance(u.get("cost_usd"), (int, float)) and not isinstance(u.get("cost_usd"), bool))
    token_cost_usd: float | None = round(raw_cost, 6) if usage_confirmed else None
    total_input_tokens = sum(int(u.get("input_tokens") or 0) for u in usage_rows)
    total_output_tokens = sum(int(u.get("output_tokens") or 0) for u in usage_rows)

    if not receipts and not items and not usage_rows:
        run_status = "not_found"
    elif any(r.get("status") == "pending" for r in receipts):
        run_status = "pending"
    elif any(r.get("status") == "failed" for r in ingest_receipts):
        run_status = "completed_with_failures"
    else:
        run_status = "completed"

    return {
        "run_id": run_id,
        "run_status": run_status,
        "batch_count": len(ingest_receipts),
        "receipts": ingest_receipts,
        "items": items,
        "unique_saved_leads": len(unique_saved_urls),
        "downstream_trigger_count": downstream_completed,
        "token_usage": {
            "calls": len(usage_rows),
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_tokens": total_input_tokens + total_output_tokens,
            "cost_usd": token_cost_usd,
            "usage_confirmed": usage_confirmed,
            "unconfirmed_reasons": sorted(set(unconfirmed_reasons)),
            "rows": usage_rows,
        },
        "roi": compute_verifiable_roi(token_cost_usd=token_cost_usd, usage_confirmed=usage_confirmed),
    }
