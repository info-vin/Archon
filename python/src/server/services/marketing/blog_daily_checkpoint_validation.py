"""Strict fail-closed validation for Bob daily candidate recovery checkpoints, usage, and audit payloads."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import Any

from ...repositories.blog_daily_checkpoint_repository import RECOVERABLE_CHECKPOINT_STAGES
from ...repositories.blog_daily_receipt_repository import (
    DailyNotificationStatusEnum,
    match_legacy_posts_for_candidate,
)
from ..lead_receipt_validation import (
    COST_TOLERANCE_USD,
    is_non_bool_int,
    parse_nonneg_cost_decimal,
)

_ALLOWED_USAGE_STAGES: frozenset[str] = frozenset({"draft", "rewrite", "eeat_judge"})  # 合法


def compute_content_sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _norm_opt_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def validate_usage_summary_for_recovery(
    usage_summary: Any,
    *,
    expected_correlation_id: str,
    stage: str,
) -> tuple[bool, str | None]:
    """Strictly verify usage correlation, unique request_ids, call count == len(stages), tokens, and Decimal cost."""
    if not isinstance(usage_summary, dict):
        return False, "unconfirmed_usage_missing"
    if usage_summary.get("usage_confirmed") is not True:
        return False, "unconfirmed_usage_flag"
    unconfirmed_reasons = usage_summary.get("unconfirmed_reasons")
    if unconfirmed_reasons is not None and (not isinstance(unconfirmed_reasons, list) or len(unconfirmed_reasons) > 0):
        return False, "unconfirmed_usage_reasons_present"
    if str(usage_summary.get("correlation_id") or "").strip() != expected_correlation_id:
        return False, "usage_correlation_id_mismatch"

    stages = usage_summary.get("stages")
    if not isinstance(stages, list) or len(stages) < 1:
        return False, "usage_stages_missing"

    total_calls = usage_summary.get("total_calls")
    if not is_non_bool_int(total_calls) or total_calls != len(stages):
        return False, "usage_total_calls_stage_count_mismatch"

    known_in = usage_summary.get("known_input_tokens")
    known_out = usage_summary.get("known_output_tokens")
    known_cost = parse_nonneg_cost_decimal(usage_summary.get("known_cost_usd"))
    if not is_non_bool_int(known_in) or known_in < 0 or not is_non_bool_int(known_out) or known_out < 0 or known_cost is None:
        return False, "usage_summary_totals_invalid"

    seen_req_ids: set[str] = set()
    sum_in = 0
    sum_out = 0
    sum_cost = Decimal("0")
    stage_names: list[str] = []
    for st in stages:
        if not isinstance(st, dict):
            return False, "usage_stage_invalid_entry"
        if st.get("usage_confirmed") is not True:
            return False, "usage_stage_unconfirmed"
        req_id = _norm_opt_str(st.get("request_id"))
        if req_id is None or req_id in seen_req_ids:
            return False, "usage_stage_missing_or_duplicate_request_id"
        seen_req_ids.add(req_id)

        st_name = _norm_opt_str(st.get("stage"))
        if st_name not in _ALLOWED_USAGE_STAGES:
            return False, f"usage_stage_invalid_name:{st_name or 'none'}"
        stage_names.append(st_name)

        st_in, st_out = st.get("input_tokens"), st.get("output_tokens")
        st_cost = parse_nonneg_cost_decimal(st.get("cost_usd"))
        if not is_non_bool_int(st_in) or st_in < 0 or not is_non_bool_int(st_out) or st_out < 0 or st_cost is None:
            return False, f"usage_stage_invalid_metrics:{req_id}"
        sum_in += st_in
        sum_out += st_out
        sum_cost += st_cost

    if "draft" not in stage_names:
        return False, "usage_missing_draft_stage"
    if stage == "draft_persisted" and any(n != "draft" for n in stage_names):
        return False, "usage_unexpected_post_draft_stage_at_draft_persisted"
    if sum_in != known_in or sum_out != known_out:
        return False, "usage_token_totals_mismatch"
    if abs(sum_cost - known_cost) > COST_TOLERANCE_USD:
        return False, "usage_cost_total_mismatch"
    return True, None


def validate_audit_payload_for_recovery(
    audit_payload: Any,
    cp: dict[str, Any],
    *,
    blog_config: Any = None,
) -> tuple[bool, str | None]:
    """Strictly verify audit_payload types and score/min_score/layer2_used consistency (never bool('false'))."""
    if not isinstance(audit_payload, dict):
        return False, "missing_audit_payload_in_checkpoint"

    passed = audit_payload.get("passed")
    if not isinstance(passed, bool):
        return False, "audit_passed_not_bool"

    layer2_used = audit_payload.get("layer2_used")
    if not isinstance(layer2_used, bool):
        return False, "audit_layer2_used_not_bool"

    unscored = audit_payload.get("unscored", False)
    if not isinstance(unscored, bool):
        return False, "audit_unscored_not_bool"

    final_score = audit_payload.get("final_score")
    min_score = audit_payload.get("min_score")
    if not is_non_bool_int(final_score) or not (0 <= final_score <= 100):
        return False, "audit_final_score_invalid"
    if not is_non_bool_int(min_score) or not (1 <= min_score <= 100):
        return False, "audit_min_score_invalid"

    cp_score = cp.get("final_score")
    if cp_score is not None and (not is_non_bool_int(cp_score) or cp_score != final_score):
        return False, "checkpoint_final_score_mismatch"

    if blog_config is not None:
        cfg_min = getattr(blog_config, "blog_min_send_score", None)
        if is_non_bool_int(cfg_min) and min_score < cfg_min:
            return False, "audit_min_score_below_config_gate"
        require_l2 = bool(getattr(blog_config, "blog_enable_eeat_judge", True))
    else:
        require_l2 = True

    if passed is True:
        if final_score < min_score:
            return False, "audit_passed_contradicts_score_below_min"
        if unscored is True:
            return False, "audit_passed_contradicts_unscored"
        if require_l2 and layer2_used is not True:
            return False, "audit_passed_contradicts_missing_layer2"
    else:
        if final_score >= min_score and not unscored and (not require_l2 or layer2_used is True):
            return False, "audit_failed_contradicts_passing_metrics"
    return True, None


def validate_recoverable_checkpoint(
    receipt_row: dict[str, Any] | None,
    *,
    task_id: str,
    candidate_key: str,
    expected_lead_id: str | None = None,
    expected_company_name: str | None = None,
    expected_candidate_index: int | None = None,
    allow_lock_owner: str | None = None,
    legacy_posts: list[dict[str, Any]] | None = None,
    blog_config: Any = None,
) -> tuple[bool, str | None]:
    """Fail-closed gate verifying a receipt checkpoint is safe to recover without duplicate side effects or gate bypass."""
    if not isinstance(receipt_row, dict):
        return False, "receipt_not_found"
    if str(receipt_row.get("task_id") or "") != task_id or str(receipt_row.get("candidate_key") or "") != candidate_key:
        return False, "receipt_identity_mismatch"

    rec_idx = receipt_row.get("candidate_index")
    if not is_non_bool_int(rec_idx) or rec_idx < 0:
        return False, "receipt_candidate_index_invalid"
    if expected_candidate_index is not None and rec_idx != expected_candidate_index:
        return False, "candidate_index_mismatch"

    rec_lead = _norm_opt_str(receipt_row.get("lead_id"))
    rec_company = _norm_opt_str(receipt_row.get("company_name"))
    if expected_lead_id is not None and rec_lead != _norm_opt_str(expected_lead_id):
        return False, "candidate_lead_id_mismatch"
    if expected_company_name is not None and rec_company != _norm_opt_str(expected_company_name):
        return False, "candidate_company_mismatch"

    if str(receipt_row.get("status") or "") not in ("pending", "failed"):
        return False, f"non_recoverable_receipt_status:{receipt_row.get('status')}"
    if receipt_row.get("blog_post_id"):
        return False, "blog_post_already_linked"

    lock_owner = _norm_opt_str(receipt_row.get("recovery_lock_owner"))
    if allow_lock_owner is None:
        if lock_owner is not None:
            return False, "recovery_lock_already_claimed"
    elif lock_owner != _norm_opt_str(allow_lock_owner):
        return False, "recovery_lock_owner_mismatch"

    notif_status = str(receipt_row.get("notification_status") or DailyNotificationStatusEnum.NOT_NEEDED.value)
    if notif_status != DailyNotificationStatusEnum.NOT_NEEDED.value:
        return False, f"notification_already_in_progress_or_sent:{notif_status}"

    stage = str(receipt_row.get("checkpoint_stage") or "")
    if stage not in RECOVERABLE_CHECKPOINT_STAGES:
        return False, f"unconfirmed_or_inflight_stage:{stage or 'none'}"

    cp = receipt_row.get("draft_checkpoint")
    if not isinstance(cp, dict):
        return False, "missing_draft_checkpoint"
    if str(cp.get("task_id") or "") != task_id or str(cp.get("candidate_key") or "") != candidate_key:
        return False, "checkpoint_identity_mismatch"
    if str(cp.get("stage") or "") != stage:
        return False, "checkpoint_stage_mismatch"
    cp_idx = cp.get("candidate_index")
    if not is_non_bool_int(cp_idx) or cp_idx != rec_idx:
        return False, "checkpoint_candidate_index_mismatch"
    if _norm_opt_str(cp.get("lead_id")) != rec_lead:
        return False, "checkpoint_lead_id_mismatch"
    if _norm_opt_str(cp.get("company_name")) != rec_company:
        return False, "checkpoint_company_mismatch"

    content = cp.get("content")
    title = cp.get("title")
    if not isinstance(title, str) or not title.strip() or not isinstance(content, str) or not content.strip():
        return False, "incomplete_draft_checkpoint"
    if cp.get("content_sha256") != compute_content_sha256(content):
        return False, "checkpoint_integrity_mismatch"

    # Grounded evidence reference cannot be bypassed in checkpoint recovery
    ev_src = cp.get("evidence_sources")
    has_ev_ref = isinstance(ev_src, dict) and (
        bool(ev_src.get("rag_sources")) or bool(ev_src.get("verified_source_ids")) or bool(ev_src.get("has_website_summary"))
    )
    if not has_ev_ref or not isinstance(cp.get("full_context"), str) or not cp["full_context"].strip():
        return False, "checkpoint_missing_grounded_evidence"

    expected_cid = f"blog:{task_id}:{rec_idx}"
    usage_ok, usage_err = validate_usage_summary_for_recovery(
        receipt_row.get("usage_summary"), expected_correlation_id=expected_cid, stage=stage
    )
    if not usage_ok:
        return False, usage_err or "unconfirmed_usage_blocked"

    if stage == "audit_completed":
        audit_ok, audit_err = validate_audit_payload_for_recovery(cp.get("audit_payload"), cp, blog_config=blog_config)
        if not audit_ok:
            return False, audit_err or "invalid_audit_payload"

    matched_posts = match_legacy_posts_for_candidate(
        legacy_posts or [],
        lead_id=rec_lead,
        company_name=rec_company or "",
        candidate_index=rec_idx,
        candidate_key=candidate_key,
    )
    if matched_posts:
        return False, "existing_blog_post_found"
    return True, None
