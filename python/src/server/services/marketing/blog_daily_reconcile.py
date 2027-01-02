"""Read-only exact reconciliation for legacy pending Bob daily candidate receipts without checkpoints."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ...repositories.blog_daily_checkpoint_repository import (
    get_daily_candidate_receipt,
    list_candidate_token_usage_rows,
)
from ...repositories.blog_daily_receipt_repository import (
    find_legacy_task_blog_posts,
    match_legacy_posts_for_candidate,
)
from ..lead_receipt_validation import is_non_bool_int, parse_nonneg_cost_decimal, quantize_cost_usd

_ALLOWED_BLOG_USAGE_STAGES: frozenset[str] = frozenset({"draft", "rewrite", "eeat_judge"})  # 合法
_CHECKPOINT_SCHEMA_KEYS: tuple[str, ...] = (
    "draft_checkpoint", "checkpoint_stage", "recovery_lock_owner", "recovery_claimed_at",
)


def build_candidate_correlation_id(task_id: str, candidate_index: int) -> str:
    return f"blog:{task_id}:{candidate_index}"


def reconcile_pending_candidate_evidence(
    *,
    task_id: str,
    candidate_key: str,
    candidate_index: Any,
    lead_id: str | None,
    company_name: str,
    receipt_row: dict[str, Any] | None,
    blog_posts: list[dict[str, Any]],
    token_usage_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pure read-only reconciliation of receipt, blog_posts, and exact token_usage rows.

    Never declares success or zero cost from token_usage alone; excludes wrong candidate_key/index
    and flags ambiguity on conflicting keys, invalid indices, or non-compliant usage.
    """
    clean_task_id = str(task_id or "").strip()
    clean_key = str(candidate_key or "").strip()
    ambiguities: list[str] = []
    excluded_wrong_key_usage = 0
    excluded_wrong_task_posts = 0
    excluded_wrong_key_posts = 0

    valid_idx = is_non_bool_int(candidate_index) and candidate_index >= 0
    if not clean_task_id:
        ambiguities.append("missing_task_id")
    if not clean_key:
        ambiguities.append("missing_candidate_key")
    if not valid_idx:
        ambiguities.append("invalid_candidate_index")

    expected_cid = build_candidate_correlation_id(clean_task_id, candidate_index) if (clean_task_id and valid_idx) else ""

    if not isinstance(receipt_row, dict):
        ambiguities.append("receipt_not_found")
    else:
        if str(receipt_row.get("task_id") or "") != clean_task_id:
            ambiguities.append("receipt_task_id_mismatch")
        if str(receipt_row.get("candidate_key") or "") != clean_key:
            ambiguities.append("receipt_candidate_key_mismatch")
        rec_idx = receipt_row.get("candidate_index")
        if not is_non_bool_int(rec_idx) or rec_idx < 0 or (valid_idx and rec_idx != candidate_index):
            ambiguities.append("receipt_candidate_index_mismatch")
        rec_lead = str(receipt_row.get("lead_id") or "").strip() or None
        exp_lead = str(lead_id or "").strip() or None
        if exp_lead is not None and rec_lead is not None and rec_lead != exp_lead:
            ambiguities.append("receipt_lead_id_mismatch")

    # 1. Exact blog_posts reconciliation (strict task_id + candidate_key + candidate_index + lead_id)
    task_posts: list[dict[str, Any]] = []
    for post in blog_posts:
        if not isinstance(post, dict):
            continue
        raw_meta = post.get("generation_metadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        if str(meta.get("task_id") or "") != clean_task_id:
            excluded_wrong_task_posts += 1
            continue
        meta_key = str(meta.get("candidate_key") or "").strip()
        if clean_key and meta_key and meta_key != clean_key:
            excluded_wrong_key_posts += 1
            continue
        meta_idx = meta.get("candidate_index")
        if is_non_bool_int(meta_idx) and valid_idx and meta_idx != candidate_index:
            excluded_wrong_key_posts += 1
            continue
        task_posts.append(post)

    matched_posts = (
        match_legacy_posts_for_candidate(
            task_posts,
            lead_id=lead_id,
            company_name=company_name,
            candidate_index=candidate_index,
            candidate_key=clean_key,
        )
        if valid_idx
        else []
    )
    if len(matched_posts) > 1:
        ambiguities.append(f"ambiguous_posts_match:{len(matched_posts)}")

    # 2. Exact token_usage reconciliation (strict run_id == blog:{task_id}:{candidate_index})
    seen_req_ids: set[str] = set()
    dup_req_ids: set[str] = set()
    valid_usage_rows: list[dict[str, Any]] = []
    observed_cost = Decimal("0")
    observed_in = 0
    observed_out = 0
    observed_stages: list[str] = []
    invalid_usage_rows = 0

    for row in token_usage_rows:
        if not isinstance(row, dict):
            continue
        if not expected_cid or str(row.get("run_id") or "").strip() != expected_cid:
            excluded_wrong_key_usage += 1
            continue
        req_id = str(row.get("request_id") or "").strip()
        if not req_id:
            invalid_usage_rows += 1
            ambiguities.append("missing_token_usage_request_id")
            continue
        if req_id in seen_req_ids:
            dup_req_ids.add(req_id)
            continue
        seen_req_ids.add(req_id)

        row_item_idx = row.get("item_index")
        if row_item_idx is not None and (not is_non_bool_int(row_item_idx) or row_item_idx != candidate_index):
            invalid_usage_rows += 1
            ambiguities.append(f"mismatched_token_usage_item_index:{req_id}")
            continue

        ctx_type = str(row.get("context_type") or "").strip()
        if ctx_type and not ctx_type.startswith("blog_generation"):
            invalid_usage_rows += 1
            ambiguities.append(f"unexpected_usage_context_type:{req_id}")
            continue

        in_t, out_t = row.get("input_tokens"), row.get("output_tokens")
        cost_dec = parse_nonneg_cost_decimal(row.get("cost_usd"))
        stage = str(row.get("batch_id") or "").strip()
        if not is_non_bool_int(in_t) or in_t < 0 or not is_non_bool_int(out_t) or out_t < 0 or cost_dec is None:
            invalid_usage_rows += 1
            ambiguities.append(f"invalid_token_usage_row:{req_id}")
            continue
        if not stage or stage not in _ALLOWED_BLOG_USAGE_STAGES:
            invalid_usage_rows += 1
            ambiguities.append(f"unexpected_usage_stage:{stage or 'missing'}")
            continue

        observed_in += in_t
        observed_out += out_t
        observed_cost += cost_dec
        observed_stages.append(stage)
        valid_usage_rows.append(row)

    if dup_req_ids:
        ambiguities.append(f"duplicate_token_usage_request_ids:{','.join(sorted(dup_req_ids))}")

    has_checkpoint_cols = isinstance(receipt_row, dict) and any(k in receipt_row for k in _CHECKPOINT_SCHEMA_KEYS)
    has_checkpoint = bool(isinstance(receipt_row, dict) and isinstance(receipt_row.get("draft_checkpoint"), dict))
    receipt_status = str(receipt_row.get("status") or "missing") if isinstance(receipt_row, dict) else "missing"
    schema_mode = "checkpoint_enabled" if has_checkpoint_cols else "legacy_without_checkpoint_columns"

    if ambiguities:
        status = "blocked_ambiguous"
    elif len(matched_posts) == 1:
        status = "landed_post_found_with_pending_receipt"
    elif valid_usage_rows and not has_checkpoint:
        status = "usage_recorded_without_post_manual_audit_required"
    elif valid_usage_rows and has_checkpoint:
        status = "checkpoint_present_check_recovery_eligibility"
    else:
        status = "pending_no_post_no_usage_unknown_side_effect"

    return {
        "read_only": True,
        "schema_mode": schema_mode,
        "task_id": clean_task_id,
        "candidate_key": clean_key,
        "candidate_index": candidate_index if valid_idx else None,
        "correlation_id": expected_cid or None,
        "receipt_status": receipt_status,
        "has_draft_checkpoint": has_checkpoint,
        "reconciliation_status": status,
        "can_declare_success": False,
        "can_auto_recover": False,
        "has_unknown_side_effect": True,
        "matched_post_ids": [str(p.get("id") or "") for p in matched_posts if p.get("id")],
        "observed_usage": {
            "total_calls": len(valid_usage_rows),
            "input_tokens": observed_in,
            "output_tokens": observed_out,
            "observed_cost_usd": quantize_cost_usd(observed_cost) if (valid_usage_rows and not ambiguities) else None,
            "stages": observed_stages,
            "request_ids": sorted(seen_req_ids),
            "invalid_rows": invalid_usage_rows,
        },
        "total_cost_confirmed": False,
        "confirmed_cost_usd": None,
        "cost_status": "observed_partial_unknown_total" if (valid_usage_rows and not ambiguities) else "unknown",
        "excluded_wrong_key_usage_rows": excluded_wrong_key_usage,
        "excluded_wrong_task_posts": excluded_wrong_task_posts,
        "excluded_wrong_key_posts": excluded_wrong_key_posts,
        "ambiguities": sorted(set(ambiguities)),
    }


def reconcile_pending_candidate_readonly(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    candidate_index: int,
    lead_id: str | None = None,
    company_name: str = "",
    receipt_row: dict[str, Any] | None = None,
    legacy_posts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only Supabase reconciliation for a pending Bob candidate (never writes to DB)."""
    row = receipt_row if receipt_row is not None else get_daily_candidate_receipt(
        supabase, task_id=task_id, candidate_key=candidate_key
    )
    eff_lead = lead_id if lead_id is not None else (str(row.get("lead_id") or "") or None if isinstance(row, dict) else None)
    eff_company = company_name or (str(row.get("company_name") or "") if isinstance(row, dict) else "")
    posts = legacy_posts if legacy_posts is not None else find_legacy_task_blog_posts(supabase, task_id)
    cid = build_candidate_correlation_id(task_id, candidate_index) if (isinstance(candidate_index, int) and not isinstance(candidate_index, bool) and candidate_index >= 0) else ""
    usage_rows = list_candidate_token_usage_rows(supabase, correlation_id=cid) if cid else []
    return reconcile_pending_candidate_evidence(
        task_id=task_id,
        candidate_key=candidate_key,
        candidate_index=candidate_index,
        lead_id=eff_lead,
        company_name=eff_company,
        receipt_row=row,
        blog_posts=posts,
        token_usage_rows=usage_rows,
    )
