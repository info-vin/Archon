"""Auditable per-item receipt helpers, run reconciliation, and verifiable ROI metrics."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from ..auth.internal_auth import TERMINAL_RECEIPT_ITEM_STATUSES
from ..repositories.lead_receipt_repository import (
    list_receipt_items,
    list_run_receipts,
    list_run_token_usage,
    upsert_receipt_items,
)
from .lead_receipt_validation import (
    INCONSISTENT_REASON_PREFIXES,
    is_manual_reconciled_receipt,
    is_non_bool_int,
    is_non_empty_str,
    parse_nonneg_cost_decimal,
    quantize_cost_usd,
    validate_failed_items_contract,
    validate_model_usage_summary,
)
from .lead_receipts import compute_payload_hash, log_receipt_store_failure
from .token_usage_service import ReceiptUsageTracker

_PRE_LLM_STAGES = frozenset(("dedup_existing_url", "layer1_5_hard_filter"))
_LLM_REQUIRED_STAGES = frozenset(("layer2_llm_judge", "layer2_dual_track_filter", "persist_leads"))


def init_receipt_item_record(
    *, run_id: str | None, batch_id: str | None, item_index: int, job: Any,
) -> dict[str, Any]:
    """Initialize a per-item receipt tracking record."""
    job_payload = job.model_dump(mode="json") if hasattr(job, "model_dump") else dict(job)
    return {
        "action": "ingest", "run_id": run_id or "", "batch_id": batch_id or "",
        "item_index": item_index, "source_job_url": getattr(job, "url", None),
        "payload_hash": compute_payload_hash(job_payload), "item_status": "pending",
        "decision": None, "stage": None, "error_code": None, "error_detail": None,
        "has_unknown_side_effect": False, "lead_id": None, "model_calls": 0,
    }


def set_receipt_item_state(
    record: dict[str, Any], *, item_status: str, decision: str | None = None,
    stage: str | None = None, error_code: str | None = None, error_detail: str | None = None,
    has_unknown_side_effect: bool = False, lead_id: str | None = None,
) -> None:
    """Update a tracked receipt item record in-place with terminal or failure state."""
    record.update(
        item_status=item_status, decision=decision, stage=stage, error_code=error_code,
        error_detail=error_detail, has_unknown_side_effect=has_unknown_side_effect, lead_id=lead_id,
    )


def apply_unconfirmed_usage_flags(item_records: list[dict[str, Any]], usage_tracker: ReceiptUsageTracker | None) -> None:
    """Propagate item/batch unconfirmed usage flags onto tracked item records."""
    if usage_tracker is None:
        return
    batch_unconfirmed = usage_tracker.has_unconfirmed_usage(None) and (None in usage_tracker.unconfirmed_items)
    for rec in item_records:
        idx = rec.get("item_index")
        if (isinstance(idx, int) and usage_tracker.has_unconfirmed_usage(idx)) or (batch_unconfirmed and rec.get("stage") not in _PRE_LLM_STAGES):
            rec["has_unknown_side_effect"] = True


def build_failure_receipt(
    *, received: int, item_records: list[dict[str, Any]], usage_tracker: ReceiptUsageTracker | None = None,
    default_error_code: str = "lead_triage_error", force_unknown_side_effect: bool = False,
) -> dict[str, Any]:
    """Build a deterministic, non-leaky failure-closure receipt from per-item states."""
    apply_unconfirmed_usage_flags(item_records, usage_tracker)
    saved = sum(1 for r in item_records if r.get("item_status") == "saved")
    rejected = sum(1 for r in item_records if r.get("item_status") == "rejected")
    skipped_existing = sum(1 for r in item_records if r.get("item_status") == "skipped_existing")
    failed_rows = [r for r in item_records if r.get("item_status") == "failed"]
    usage_unconfirmed = usage_tracker is not None and bool(usage_tracker.unconfirmed_items)
    has_unknown_side_effect = force_unknown_side_effect or usage_unconfirmed or any(bool(r.get("has_unknown_side_effect")) for r in item_records)
    failed_items = [
        {
            "item_index": r.get("item_index"), "url": r.get("source_job_url"), "stage": r.get("stage"),
            "error_code": r.get("error_code") or default_error_code, "has_unknown_side_effect": bool(r.get("has_unknown_side_effect")),
        }
        for r in failed_rows
    ]
    model_usage = (
        usage_tracker.summary() if usage_tracker is not None
        else {"total_calls": 0, "cost_usd": None, "usage_confirmed": False, "unconfirmed_reasons": ["no_usage_tracker"]}
    )
    return {
        "status": "failed", "received": received, "saved": saved, "rejected": rejected, "skipped_existing": skipped_existing,
        "failed": len(failed_rows), "has_unknown_side_effect": has_unknown_side_effect,
        "error_code": failed_items[0]["error_code"] if failed_items else default_error_code, "failed_items": failed_items, "model_usage": model_usage,
    }


def persist_receipt_items_sync(
    supabase: Any, run_id: str | None, batch_id: str | None,
    item_records: list[dict[str, Any]], usage_tracker: ReceiptUsageTracker | None = None,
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
    *, token_cost_usd: float | None, dev_deploy_hours: float | None = None,
    maintenance_hours: float | None = None, hourly_rate_usd: float | None = None,
    infra_incremental_cost_usd: float | None = None, saved_manual_hours: float | None = None,
    manual_hourly_rate_usd: float | None = None, avoided_duplicate_cost_usd: float = 0.0,
    usage_confirmed: bool = True,
) -> dict[str, Any]:
    """Compute verifiable ROI per Phase 7.3.2 PRP; returns insufficient_data when inputs/usage/denominator missing."""
    required = (
        token_cost_usd, dev_deploy_hours, maintenance_hours, hourly_rate_usd,
        infra_incremental_cost_usd, saved_manual_hours, manual_hourly_rate_usd,
    )
    tok_out = round(token_cost_usd, 6) if (usage_confirmed and token_cost_usd is not None) else None
    dup_out = round(avoided_duplicate_cost_usd, 6)
    if not usage_confirmed or any(v is None for v in required):
        return {
            "roi_status": "insufficient_data", "roi": None,
            "total_investment_usd": None, "total_benefit_usd": None,
            "token_cost_usd": tok_out, "avoided_duplicate_cost_usd": dup_out,
        }
    assert token_cost_usd is not None and hourly_rate_usd is not None and infra_incremental_cost_usd is not None and dev_deploy_hours is not None and maintenance_hours is not None and saved_manual_hours is not None and manual_hourly_rate_usd is not None
    total_investment = (dev_deploy_hours + maintenance_hours) * hourly_rate_usd + infra_incremental_cost_usd + token_cost_usd
    total_benefit = saved_manual_hours * manual_hourly_rate_usd + max(0.0, avoided_duplicate_cost_usd)
    roi_val = round((total_benefit - total_investment) / total_investment, 6) if total_investment > 0 else None
    return {
        "roi_status": "computed" if roi_val is not None else "insufficient_data", "roi": roi_val,
        "total_investment_usd": round(total_investment, 6), "total_benefit_usd": round(total_benefit, 6),
        "token_cost_usd": tok_out, "avoided_duplicate_cost_usd": dup_out,
    }


def _audit_token_usage_rows(
    usage_rows: list[dict[str, Any]], valid_batch_ids: set[str],
    valid_item_keys: set[tuple[str, int]], active_llm_batches: set[str],
) -> tuple[dict[tuple[str, int], int], dict[str, dict[str, Any]], dict[str, list[str]], list[str]]:
    """Validate token_usage correlation, request_id uniqueness, amounts, token counts, and HyDE."""
    usage_counts_by_item: dict[tuple[str, int], int] = {}
    hyde_counts_by_batch: dict[str, int] = {}
    per_batch_reasons: dict[str, list[str]] = {}
    batch_stats: dict[str, dict[str, Any]] = {}
    req_batches: dict[str, set[str | None]] = {}
    req_counts: dict[str, int] = {}
    reasons: list[str] = []

    def _add_reason(reason: str, batch_id: Any) -> None:
        reasons.append(reason)
        if isinstance(batch_id, str) and batch_id in valid_batch_ids:
            per_batch_reasons.setdefault(batch_id, []).append(reason)

    for u in usage_rows:
        u_bid, req_id = u.get("batch_id"), u.get("request_id")
        bid_key: str | None = u_bid if isinstance(u_bid, str) and bool(u_bid) and u_bid in valid_batch_ids else None
        if not isinstance(req_id, str) or not req_id.strip():
            _add_reason("missing_token_usage_request_id", u_bid)
        else:
            req_counts[req_id] = req_counts.get(req_id, 0) + 1
            req_batches.setdefault(req_id, set()).add(bid_key)
        st = batch_stats.setdefault(bid_key, {"calls": 0, "cost": Decimal("0"), "in_tok": 0, "out_tok": 0}) if bid_key is not None else None
        row_cost = parse_nonneg_cost_decimal(u.get("cost_usd"))
        if row_cost is None:
            _add_reason("null_or_invalid_token_cost", u_bid)
        elif st is not None:
            st["cost"] += row_cost
        in_tok, out_tok, tot_tok = u.get("input_tokens"), u.get("output_tokens"), u.get("total_tokens")
        if not is_non_bool_int(in_tok) or in_tok < 0 or not is_non_bool_int(out_tok) or out_tok < 0 or (
            tot_tok is not None and (not is_non_bool_int(tot_tok) or tot_tok != in_tok + out_tok)
        ):
            _add_reason("null_or_invalid_token_counts", u_bid)
        elif st is not None:
            st["in_tok"] += in_tok
            st["out_tok"] += out_tok
        if bid_key is None or st is None:
            reasons.append(f"orphan_token_usage_batch:{u_bid}")
            continue
        st["calls"] += 1
        u_idx = u.get("item_index")
        if u_idx is None:
            if u.get("context_type") == "lead_evaluator_ALICE_HYDE_BASELINE" and bid_key in active_llm_batches:
                hyde_counts_by_batch[bid_key] = hyde_counts_by_batch.get(bid_key, 0) + 1
                if hyde_counts_by_batch[bid_key] > 1:
                    _add_reason(f"excess_hyde_usage:{bid_key}", bid_key)
            else:
                _add_reason(f"orphan_token_usage_index:{bid_key}:None", bid_key)
        elif not is_non_bool_int(u_idx) or (bid_key, u_idx) not in valid_item_keys:
            _add_reason(f"orphan_token_usage_index:{bid_key}:{u_idx}", bid_key)
        else:
            key = (bid_key, u_idx)
            usage_counts_by_item[key] = usage_counts_by_item.get(key, 0) + 1

    for b_id in active_llm_batches:
        if b_id in valid_batch_ids and hyde_counts_by_batch.get(b_id, 0) < 1:
            _add_reason(f"missing_hyde_usage:{b_id}", b_id)
    for req_id, count in req_counts.items():
        if count > 1:
            dup_reason = f"duplicate_token_usage_request_id:{req_id}"
            reasons.append(dup_reason)
            for b in req_batches.get(req_id, ()):
                if isinstance(b, str) and b in valid_batch_ids:
                    per_batch_reasons.setdefault(b, []).append(dup_reason)
    return usage_counts_by_item, batch_stats, per_batch_reasons, reasons


def _validate_batch_audit_integrity(
    receipt: dict[str, Any], batch_items: list[dict[str, Any]],
    usage_counts_by_item: dict[tuple[str, int], int], batch_stats: dict[str, Any],
) -> list[str]:
    """Validate receipt/item/usage consistency for a single ingest receipt."""
    reasons: list[str] = []
    bid, r_status, resp = str(receipt.get("batch_id") or ""), receipt.get("status"), receipt.get("response")
    if r_status not in ("completed", "failed"):
        return [f"ingest_not_closed:{bid}:{r_status}"]
    if not isinstance(resp, dict):
        return [f"missing_response:{bid}"]
    expected_inner = "success" if r_status == "completed" else "failed"
    if resp.get("status") != expected_inner:
        reasons.append(f"receipt_status_mismatch:{bid}:{r_status}:{resp.get('status')}")
    if r_status == "completed" and (
        resp.get("failed") not in (None, 0) or resp.get("failed_items") not in (None, []) or resp.get("has_unknown_side_effect") is True
    ):
        reasons.append(f"contradictory_completed_receipt:{bid}")
    received, saved = resp.get("received"), resp.get("saved")
    if not is_non_bool_int(received) or not is_non_bool_int(saved) or received < 1 or saved < 0 or saved > received:
        return [*reasons, f"invalid_response_counts:{bid}"]
    mu = resp.get("model_usage")
    is_manual = is_manual_reconciled_receipt(resp)
    declared_manual = resp.get("reconciled_manually") is True
    if r_status == "failed" and resp.get("has_unknown_side_effect") is not False:
        reasons.append(f"unknown_side_effect:{bid}")
    if r_status == "failed" or "model_usage" in resp:
        reasons.extend(validate_model_usage_summary(
            bid, mu, batch_stats, require_complete=(r_status == "failed"),
            is_manual=is_manual, declared_manual_flag=declared_manual,
        ))
    if len(batch_items) != received:
        return [*reasons, f"missing_or_incomplete_items:{bid}"]
    seen_indices: set[int] = set()
    item_url_by_idx: dict[int, Any] = {}
    failed_item_indices: set[int] = set()
    status_counts = {"saved": 0, "rejected": 0, "skipped_existing": 0, "failed": 0}
    for it in batch_items:
        idx = it.get("item_index")
        if not is_non_bool_int(idx) or not (0 <= idx < received) or idx in seen_indices:
            reasons.append(f"invalid_item_index:{bid}:{idx}")
            continue
        seen_indices.add(idx)
        item_url_by_idx[idx] = it.get("source_job_url")
        if not is_non_empty_str(item_url_by_idx[idx]):
            reasons.append(f"invalid_item_url:{bid}:{idx}")
        st = it.get("item_status")
        if st not in TERMINAL_RECEIPT_ITEM_STATUSES:
            reasons.append(f"non_terminal_item:{bid}:{idx}:{st}")
        else:
            status_counts[str(st)] += 1
            if st == "failed":
                failed_item_indices.add(idx)
        if it.get("has_unknown_side_effect") is not False:
            reasons.append(f"item_unknown_side_effect:{bid}:{idx}")
        recorded_calls = int(it.get("model_calls") or 0)
        actual_usage_rows = usage_counts_by_item.get((bid, idx), 0)
        if actual_usage_rows != recorded_calls:
            reasons.append(f"{'missing' if actual_usage_rows < recorded_calls else 'excess'}_token_usage_rows:{bid}:{idx}")
        elif recorded_calls == 0 and it.get("stage") in _LLM_REQUIRED_STAGES:
            reasons.append(f"untracked_llm_stage:{bid}:{idx}")
    if status_counts["saved"] != saved:
        reasons.append(f"saved_count_mismatch:{bid}")
    for cat in ("rejected", "skipped_existing", "failed"):
        if r_status == "failed" and (cat not in resp or resp[cat] is None):
            reasons.append(f"{cat}_count_mismatch:{bid}")
        elif cat in resp and resp[cat] is not None and (not is_non_bool_int(resp[cat]) or resp[cat] != status_counts[cat]):
            reasons.append(f"{cat}_count_mismatch:{bid}")
    if r_status == "completed" and status_counts["failed"] > 0:
        reasons.append(f"contradictory_completed_item_failed:{bid}")
    if r_status == "failed":
        if status_counts["failed"] < 1:
            reasons.append(f"failed_receipt_missing_failed_items:{bid}")
        reasons.extend(validate_failed_items_contract(
            bid, received, resp.get("failed"), resp.get("failed_items"),
            item_url_by_idx, failed_item_indices, batch_unknown_side_effect=resp.get("has_unknown_side_effect"),
        ))
    return reasons


async def build_run_reconciliation_report(
    supabase_factory: Callable[[], Any],
    run_id: str,
) -> dict[str, Any]:
    """Read-only reconciliation report aggregating receipts, items, downstream count, and token usage."""
    op = "supabase_factory"
    try:
        supabase = supabase_factory()
        op = "list_run_receipts"
        receipts = await asyncio.to_thread(list_run_receipts, supabase, run_id)
        op = "list_receipt_items"
        items = await asyncio.to_thread(list_receipt_items, supabase, "ingest", run_id, None)
        op = "list_run_token_usage"
        usage_rows = await asyncio.to_thread(list_run_token_usage, supabase, run_id)
    except Exception as exc:
        log_receipt_store_failure(operation=op, action="run-audit", run_id=run_id, exc=exc)
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc

    ingest_receipts = [r for r in receipts if r.get("action") == "ingest"]
    downstream_receipts = [r for r in receipts if r.get("action") == "trigger-downstream"]
    downstream_completed = sum(1 for r in downstream_receipts if r.get("status") == "completed")

    valid_batch_ids = {str(r.get("batch_id") or "") for r in ingest_receipts if r.get("batch_id")}
    unique_saved_urls = {
        str(item["source_job_url"]) for item in items
        if item.get("item_status") == "saved" and item.get("source_job_url") and str(item.get("batch_id") or "") in valid_batch_ids
    }
    unconfirmed_reasons: list[str] = ["run_not_found"] if not (receipts or items or usage_rows) else []
    for ds in downstream_receipts:
        if ds.get("status") not in ("completed", "failed"):
            unconfirmed_reasons.append(f"downstream_not_closed:{ds.get('status')}")

    items_by_batch: dict[str, list[dict[str, Any]]] = {}
    valid_item_keys: set[tuple[str, int]] = set()
    active_llm_batches: set[str] = set()
    for it in items:
        bid_str = str(it.get("batch_id") or "")
        if not bid_str or bid_str not in valid_batch_ids:
            unconfirmed_reasons.append(f"orphan_receipt_item_batch:{bid_str}")
            continue
        items_by_batch.setdefault(bid_str, []).append(it)
        idx_val = it.get("item_index")
        if is_non_bool_int(idx_val):
            valid_item_keys.add((bid_str, idx_val))
        if it.get("stage") not in _PRE_LLM_STAGES:
            active_llm_batches.add(bid_str)

    usage_counts_by_item, batch_stats_map, per_batch_reasons, usage_reasons = _audit_token_usage_rows(
        usage_rows, valid_batch_ids, valid_item_keys, active_llm_batches
    )
    unconfirmed_reasons.extend(usage_reasons)

    audited_receipts: list[dict[str, Any]] = []
    empty_stats: dict[str, Any] = {"calls": 0, "cost": Decimal("0"), "in_tok": 0, "out_tok": 0}
    for rec in ingest_receipts:
        bid = str(rec.get("batch_id") or "")
        b_stats = batch_stats_map.get(bid, empty_stats)
        b_reasons = sorted(set(
            _validate_batch_audit_integrity(rec, items_by_batch.get(bid, []), usage_counts_by_item, b_stats)
            + per_batch_reasons.get(bid, [])
        ))
        unconfirmed_reasons.extend(b_reasons)
        b_confirmed = not b_reasons
        audited_receipts.append({
            **rec, "usage_confirmed": b_confirmed, "unconfirmed_reasons": b_reasons,
            "cost_usd": quantize_cost_usd(b_stats["cost"]) if b_confirmed else None,
        })

    if not ingest_receipts and (items or usage_rows):
        unconfirmed_reasons.append("missing_ingest_receipts")

    usage_confirmed = not unconfirmed_reasons
    raw_cost = sum((c for u in usage_rows if (c := parse_nonneg_cost_decimal(u.get("cost_usd"))) is not None), Decimal("0"))
    token_cost_usd: float | None = quantize_cost_usd(raw_cost) if usage_confirmed else None
    total_input_tokens = sum(u["input_tokens"] for u in usage_rows if is_non_bool_int(u.get("input_tokens")) and u["input_tokens"] >= 0)
    total_output_tokens = sum(u["output_tokens"] for u in usage_rows if is_non_bool_int(u.get("output_tokens")) and u["output_tokens"] >= 0)

    has_status_mismatch = any(r.startswith(INCONSISTENT_REASON_PREFIXES) for r in unconfirmed_reasons)
    run_status = (
        "not_found" if not (receipts or items or usage_rows)
        else "inconsistent" if has_status_mismatch
        else "pending" if any(r.get("status") == "pending" for r in receipts)
        else "completed_with_failures" if any(r.get("status") == "failed" for r in ingest_receipts)
        else "completed"
    )

    return {
        "run_id": run_id, "run_status": run_status, "batch_count": len(ingest_receipts),
        "receipts": audited_receipts, "items": items, "unique_saved_leads": len(unique_saved_urls), "downstream_trigger_count": downstream_completed,
        "token_usage": {
            "calls": len(usage_rows), "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "total_tokens": total_input_tokens + total_output_tokens,
            "cost_usd": token_cost_usd, "usage_confirmed": usage_confirmed, "unconfirmed_reasons": sorted(set(unconfirmed_reasons)), "rows": usage_rows,
        },
        "roi": compute_verifiable_roi(token_cost_usd=token_cost_usd, usage_confirmed=usage_confirmed),
    }
