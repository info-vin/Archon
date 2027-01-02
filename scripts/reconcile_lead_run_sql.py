"""Audited SQL generation and strict closure validation for scripts/reconcile_lead_run.py."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo


def _sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_nullable_str(val: str | None) -> str:
    return "NULL" if val is None else _sql_quote(val)


def _taipei_day_utc_window(day_str: str) -> tuple[str, str]:
    tz = ZoneInfo("Asia/Taipei")
    start_local = datetime.fromisoformat(f"{day_str}T00:00:00").replace(tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    utc = ZoneInfo("UTC")
    return start_local.astimezone(utc).isoformat(), end_local.astimezone(utc).isoformat()


def _validate_closure_item_audits(
    item_audits: list[dict[str, Any]] | None,
    *,
    urls: list[str],
    saved: int,
    rejected: int,
    skipped_existing: int,
    failed: int,
    failed_indices: set[int],
    failed_stage: str,
    failed_error_code: str,
) -> list[dict[str, Any]]:
    """Require complete per-item evidence (0..N-1) matching counts, URLs, and zero unknown side effects."""
    from src.server.auth.internal_auth import TERMINAL_RECEIPT_ITEM_STATUSES

    if not isinstance(item_audits, list) or len(item_audits) != len(urls):
        raise ValueError(f"Complete per-item item_audits ({len(urls)} entries) is required before emitting closure SQL")
    seen: set[int] = set()
    counts = {"saved": 0, "rejected": 0, "skipped_existing": 0, "failed": 0}
    audit_failed_indices: set[int] = set()
    normalized: list[dict[str, Any]] = []
    for entry in item_audits:
        if not isinstance(entry, dict):
            raise ValueError("Invalid item_audits entry")
        idx = entry.get("item_index")
        if isinstance(idx, bool) or not isinstance(idx, int) or not (0 <= idx < len(urls)) or idx in seen:
            raise ValueError(f"Invalid or duplicate item_index in item_audits: {idx!r}")
        seen.add(idx)
        url = str(entry.get("source_job_url") or "").strip()
        if url != urls[idx]:
            raise ValueError(f"item_audits[{idx}] source_job_url mismatch")
        item_status = str(entry.get("item_status") or "")
        if item_status not in TERMINAL_RECEIPT_ITEM_STATUSES:
            raise ValueError(f"Non-terminal item_status in item_audits[{idx}]: {item_status!r}")
        if entry.get("has_unknown_side_effect") is not False:
            raise ValueError(f"item_audits[{idx}] must explicitly confirm has_unknown_side_effect=False")
        stage = str(entry.get("stage") or "").strip()
        if not stage:
            raise ValueError(f"item_audits[{idx}] requires non-empty stage")
        model_calls = entry.get("model_calls")
        if isinstance(model_calls, bool) or not isinstance(model_calls, int) or model_calls < 0:
            raise ValueError(f"item_audits[{idx}] requires non-negative integer model_calls")
        p_hash = str(entry.get("payload_hash") or "").strip()
        if not p_hash:
            raise ValueError(f"item_audits[{idx}] requires non-empty payload_hash")
        raw_error_code = entry.get("error_code")
        if raw_error_code is not None and (not isinstance(raw_error_code, str) or not raw_error_code.strip()):
            raise ValueError(f"item_audits[{idx}] has invalid error_code: {raw_error_code!r}")
        item_error_code = raw_error_code.strip() if isinstance(raw_error_code, str) else None
        counts[item_status] += 1
        if item_status == "failed":
            if stage != failed_stage:
                raise ValueError(
                    f"item_audits[{idx}] failed stage {stage!r} contradicts summary failed_stage {failed_stage!r}"
                )
            if item_error_code != failed_error_code:
                raise ValueError(
                    f"item_audits[{idx}] failed error_code {item_error_code!r} contradicts summary failed_error_code {failed_error_code!r}"
                )
            audit_failed_indices.add(idx)
        normalized.append({
            "item_index": idx,
            "source_job_url": url,
            "payload_hash": p_hash,
            "item_status": item_status,
            "decision": str(entry.get("decision") or item_status),
            "stage": stage,
            "error_code": item_error_code,
            "error_detail": str(entry["error_detail"]).strip() if entry.get("error_detail") else None,
            "has_unknown_side_effect": False,
            "lead_id": str(entry["lead_id"]).strip() if entry.get("lead_id") else None,
            "model_calls": model_calls,
        })
    if (
        counts["saved"] != saved
        or counts["rejected"] != rejected
        or counts["skipped_existing"] != skipped_existing
        or counts["failed"] != failed
        or audit_failed_indices != failed_indices
    ):
        raise ValueError("item_audits counts or failed indices do not match confirmed batch totals")
    normalized.sort(key=lambda r: int(r["item_index"]))
    return normalized


def _validate_confirmed_model_usage(model_usage: dict[str, Any] | None) -> dict[str, Any]:
    """Require complete, confirmed model_usage metrics before emitting closure SQL."""
    from src.server.services.lead_receipt_validation import (
        REQUIRED_MODEL_USAGE_KEYS,
        is_non_bool_int,
        parse_nonneg_cost_decimal,
        quantize_cost_usd,
    )

    if not isinstance(model_usage, dict):
        raise ValueError("Complete confirmed model_usage dict is required before emitting closure SQL")
    for req_key in REQUIRED_MODEL_USAGE_KEYS:
        if req_key not in model_usage:
            raise ValueError(f"model_usage missing required key: {req_key}")
    if model_usage.get("usage_confirmed") is not True:
        raise ValueError("model_usage.usage_confirmed must be True")
    if "unconfirmed_reasons" in model_usage:
        reasons = model_usage["unconfirmed_reasons"]
        if not isinstance(reasons, list) or len(reasons) > 0:
            raise ValueError("model_usage.usage_confirmed=True cannot have non-empty or invalid unconfirmed_reasons")
    if "cost_status" in model_usage and model_usage["cost_status"] != "confirmed":
        raise ValueError(f"model_usage.cost_status must be 'confirmed', got {model_usage['cost_status']!r}")
    for tok_key in ("total_calls", "input_tokens", "output_tokens", "total_tokens"):
        if not is_non_bool_int(model_usage[tok_key]) or model_usage[tok_key] < 0:
            raise ValueError(f"Invalid model_usage.{tok_key}")
    if model_usage["total_tokens"] != model_usage["input_tokens"] + model_usage["output_tokens"]:
        raise ValueError("model_usage.total_tokens must equal input_tokens + output_tokens")
    cost_dec = parse_nonneg_cost_decimal(model_usage["cost_usd"])
    if cost_dec is None:
        raise ValueError("Invalid model_usage.cost_usd")
    return {
        "total_calls": model_usage["total_calls"],
        "input_tokens": model_usage["input_tokens"],
        "output_tokens": model_usage["output_tokens"],
        "total_tokens": model_usage["total_tokens"],
        "cost_usd": quantize_cost_usd(cost_dec),
        "cost_status": "confirmed",
        "usage_confirmed": True,
        "unconfirmed_reasons": [],
    }


def generate_reconciliation_sql(
    *,
    run_id: str,
    batch_id: str,
    payload_hash: str,
    urls: list[str],
    day: str | None = None,
    window_start: str | None = None,
    window_end: str | None = None,
    saved: int | None = None,
    rejected: int | None = None,
    skipped_existing: int = 0,
    failed: int | None = None,
    failed_urls: list[str] | None = None,
    failed_stage: str | None = None,
    failed_error_code: str | None = None,
    manual_audit_confirmed: bool = False,
    usage_confirmed: bool = False,
    item_audits: list[dict[str, Any]] | None = None,
    model_usage: dict[str, Any] | None = None,
) -> str:
    """Generate read-only audit queries and, ONLY with verified usage + per-item evidence, guarded transactional closure SQL."""
    if not payload_hash:
        raise ValueError("payload_hash is required to select exact lead_receipts row")
    quoted_urls = ", ".join(_sql_quote(u) for u in urls) if urls else "''"
    if window_start and window_end:
        w_start, w_end = window_start, window_end
    elif day:
        w_start, w_end = _taipei_day_utc_window(day)
    else:
        w_start, w_end = "<UTC_START_ISO>", "<UTC_END_ISO>"

    lines = [
        "-- Step 1: Read-only audit queries for Supabase SQL Editor",
        (
            "SELECT action, run_id, batch_id, payload_hash, status, response, created_at "
            f"FROM public.lead_receipts WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
            f"AND batch_id = {_sql_quote(batch_id)} AND payload_hash = {_sql_quote(payload_hash)};"
        ),
        (
            "SELECT item_index, source_job_url, item_status, decision, stage, error_code, "
            "has_unknown_side_effect, lead_id, model_calls "
            f"FROM public.lead_receipt_items WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
            f"AND batch_id = {_sql_quote(batch_id)} ORDER BY item_index;"
        ),
        f"SELECT id, company_name, job_title, status, source_job_url, created_at FROM public.leads WHERE source_job_url IN ({quoted_urls});",
        (
            "SELECT created_at, level, message, details->>'stage' AS stage, details->>'url' AS url, "
            "details->>'reason' AS reason FROM public.archon_logs "
            f"WHERE source = 'job_board_service_triage' AND details->>'url' IN ({quoted_urls}) "
            f"AND created_at >= {_sql_quote(w_start)} AND created_at < {_sql_quote(w_end)} ORDER BY created_at;"
        ),
        (
            "-- Correlated usage for this run/batch (exact key; unpaginated):"
            "\nSELECT created_at, model, provider, input_tokens, output_tokens, cost_usd, "
            "context_type, run_id, batch_id, item_index FROM public.token_usage "
            f"WHERE run_id = {_sql_quote(run_id)} AND batch_id = {_sql_quote(batch_id)} ORDER BY created_at;"
        ),
        (
            "-- Legacy uncorrelated usage in window (run_id IS NULL remains UNKNOWN unless manually verified):"
            "\nSELECT created_at, model, provider, input_tokens, output_tokens, cost_usd, context_type "
            "FROM public.token_usage WHERE run_id IS NULL AND context_type LIKE 'lead_evaluator_%' "
            f"AND created_at >= {_sql_quote(w_start)} AND created_at < {_sql_quote(w_end)} ORDER BY created_at;"
        ),
    ]

    has_counts = saved is not None and rejected is not None and failed is not None
    if manual_audit_confirmed or has_counts:
        if not manual_audit_confirmed:
            raise ValueError("Explicit --confirm-manual-audit is required before emitting closure SQL")
        if not usage_confirmed:
            raise ValueError("Explicit --confirm-usage is required before emitting closure SQL; keep batch isolated while charges are unknown")
        if saved is None or rejected is None or failed is None:
            raise ValueError("--confirm-saved, --confirm-rejected, and --confirm-failed are required")
        if saved < 0 or rejected < 0 or skipped_existing < 0 or failed < 1:
            raise ValueError("Counts must be non-negative and failed must be >= 1 for failed closure")
        received = saved + rejected + skipped_existing + failed
        if not urls or received != len(urls):
            raise ValueError(f"Four-category sum ({received}) must equal batch URL count ({len(urls)})")
        failed_url_list = list(failed_urls or [])
        if len(failed_url_list) != failed:
            raise ValueError(f"Expected {failed} --failed-url entries, got {len(failed_url_list)}")
        if not failed_stage or not failed_stage.strip() or not failed_error_code or not failed_error_code.strip():
            raise ValueError("Explicit --failed-stage and --failed-error-code are required (never hardcoded)")

        failed_items = []
        used_indices: set[int] = set()
        for u in failed_url_list:
            matched_idx = next((i for i, candidate in enumerate(urls) if candidate == u and i not in used_indices), None)
            if matched_idx is None:
                raise ValueError(f"Failed URL not found (or duplicated) in batch URLs: {u}")
            used_indices.add(matched_idx)
            failed_items.append({
                "item_index": matched_idx,
                "url": u,
                "stage": failed_stage.strip(),
                "error_code": failed_error_code.strip(),
                "has_unknown_side_effect": False,
            })

        norm_items = _validate_closure_item_audits(
            item_audits, urls=urls, saved=saved, rejected=rejected,
            skipped_existing=skipped_existing, failed=failed, failed_indices=used_indices,
            failed_stage=failed_stage.strip(), failed_error_code=failed_error_code.strip(),
        )
        norm_usage = _validate_confirmed_model_usage(model_usage)
        total_item_calls = sum(int(it["model_calls"]) for it in norm_items)
        if total_item_calls > norm_usage["total_calls"]:
            raise ValueError(
                f"item_audits model_calls sum ({total_item_calls}) exceeds model_usage.total_calls ({norm_usage['total_calls']})"
            )
        closure_json = json.dumps(
            {
                "status": "failed",
                "received": received,
                "saved": saved,
                "rejected": rejected,
                "skipped_existing": skipped_existing,
                "failed": failed,
                "has_unknown_side_effect": False,
                "error_code": failed_error_code.strip(),
                "failed_items": failed_items,
                "model_usage": norm_usage,
            },
            ensure_ascii=False,
        )
        item_values_sql = ",\n    ".join(
            "("
            f"'ingest', {_sql_quote(run_id)}, {_sql_quote(batch_id)}, {it['item_index']}, "
            f"{_sql_quote(it['source_job_url'])}, {_sql_quote(it['payload_hash'])}, "
            f"{_sql_quote(it['item_status'])}, {_sql_quote(it['decision'])}, {_sql_quote(it['stage'])}, "
            f"{_sql_nullable_str(it['error_code'])}, {_sql_nullable_str(it['error_detail'])}, "
            f"false, {_sql_nullable_str(it['lead_id'])}, {it['model_calls']}"
            ")"
            for it in norm_items
        )
        lines.extend([
            "",
            "-- Step 2: Audited transactional closure SQL (requires 100% per-item + confirmed usage; rolls back on precondition mismatch)",
            "BEGIN;",
            "DO $$",
            "DECLARE",
            "  v_receipts_updated INTEGER;",
            "  v_items_written INTEGER;",
            "BEGIN",
            "  UPDATE public.lead_receipts",
            f"  SET status = 'failed', response = {_sql_quote(closure_json)}::jsonb, updated_at = now()",
            (
                f"  WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
                f"AND batch_id = {_sql_quote(batch_id)} "
                f"AND payload_hash = {_sql_quote(payload_hash)} "
                "AND status = 'pending' AND response IS NULL;"
            ),
            "  GET DIAGNOSTICS v_receipts_updated = ROW_COUNT;",
            "  IF v_receipts_updated <> 1 THEN",
            "    RAISE EXCEPTION 'Expected exactly 1 pending receipt row with NULL response, updated %', v_receipts_updated;",
            "  END IF;",
            "  INSERT INTO public.lead_receipt_items (action, run_id, batch_id, item_index, source_job_url, payload_hash, item_status, decision, stage, error_code, error_detail, has_unknown_side_effect, lead_id, model_calls)",
            f"  VALUES\n    {item_values_sql}",
            "  ON CONFLICT (action, run_id, batch_id, item_index) DO NOTHING;",
            "  GET DIAGNOSTICS v_items_written = ROW_COUNT;",
            f"  IF v_items_written <> {len(norm_items)} THEN",
            f"    RAISE EXCEPTION 'Expected {len(norm_items)} inserted lead_receipt_items rows, wrote %', v_items_written;",
            "  END IF;",
            "END $$;",
            "COMMIT;",
        ])
    return "\n".join(lines)
