"""Cross-round statistics, deduplicated usage aggregation, and dispatcher outcome mapping for blog strategies."""

from __future__ import annotations

from typing import Any

from ...repositories.blog_daily_receipt_repository import (
    DailyNotificationStatusEnum,
    list_task_candidate_receipts,
)
from ..shared_constants import TaskStatusEnum


def _collect_reasons(raw_reasons: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(raw_reasons, str):
        items: list[Any] = [raw_reasons]
    elif isinstance(raw_reasons, list):
        items = raw_reasons
    else:
        return out
    for raw_r in items:
        for part in str(raw_r).split(","):
            if part.strip():
                out.add(part.strip())
    return out


def aggregate_usage_summaries(
    summaries: list[dict[str, Any]], *, has_unknown_side_effect: bool = False
) -> dict[str, Any]:
    """Aggregate BlogUsageTracker metadata dicts with request_id deduplication and honest unknown costs."""
    seen_req_ids: set[str] = set()
    dedup_stages: list[dict[str, Any]] = []
    fallback_summaries: list[dict[str, Any]] = []
    reasons: set[str] = set()

    for s in summaries:
        if not isinstance(s, dict):
            continue
        reasons.update(_collect_reasons(s.get("unconfirmed_reasons")))
        raw_stages = s.get("stages")
        if isinstance(raw_stages, list) and raw_stages:
            for st in raw_stages:
                if not isinstance(st, dict):
                    continue
                rid = str(st.get("request_id") or "").strip()
                if rid:
                    if rid in seen_req_ids:
                        continue
                    seen_req_ids.add(rid)
                dedup_stages.append(st)
                if not st.get("usage_confirmed"):
                    reasons.update(_collect_reasons(st.get("reason")))
        elif int(s.get("total_calls") or 0) > 0:
            fallback_summaries.append(s)

    if has_unknown_side_effect:
        reasons.add("unknown_side_effect_blocked")

    total_calls = len(dedup_stages) + sum(int(s.get("total_calls") or 0) for s in fallback_summaries)
    in_tok = sum(int(st["input_tokens"]) for st in dedup_stages if isinstance(st.get("input_tokens"), int)) + sum(
        int(s.get("known_input_tokens") or 0) for s in fallback_summaries
    )
    out_tok = sum(int(st["output_tokens"]) for st in dedup_stages if isinstance(st.get("output_tokens"), int)) + sum(
        int(s.get("known_output_tokens") or 0) for s in fallback_summaries
    )

    if total_calls == 0 and not has_unknown_side_effect and not reasons:
        return {
            "total_calls": 0,
            "known_input_tokens": 0,
            "known_output_tokens": 0,
            "known_cost_usd": 0.0,
            "cost_status": "zero_calls",
            "usage_confirmed": True,
            "unconfirmed_reasons": [],
        }

    stages_confirmed = all(
        bool(st.get("usage_confirmed")) and isinstance(st.get("cost_usd"), (int, float)) for st in dedup_stages
    )
    fallback_confirmed = all(
        bool(s.get("usage_confirmed")) and isinstance(s.get("known_cost_usd"), (int, float)) for s in fallback_summaries
    )
    all_confirmed = (
        total_calls > 0 and not has_unknown_side_effect and not reasons and stages_confirmed and fallback_confirmed
    )
    known_cost = (
        round(
            sum(float(st["cost_usd"]) for st in dedup_stages if isinstance(st.get("cost_usd"), (int, float)))
            + sum(float(s["known_cost_usd"]) for s in fallback_summaries if isinstance(s.get("known_cost_usd"), (int, float))),
            6,
        )
        if all_confirmed
        else None
    )
    return {
        "total_calls": total_calls,
        "known_input_tokens": in_tok,
        "known_output_tokens": out_tok,
        "known_cost_usd": known_cost,
        "cost_status": "confirmed" if all_confirmed else "unknown",
        "usage_confirmed": all_confirmed,
        "unconfirmed_reasons": sorted(reasons),
    }


def compute_cross_round_stats(
    supabase: Any,
    task_id: str,
    legacy_posts: list[dict[str, Any]] | None,
    candidate_reports: list[dict[str, Any]],
    *,
    current_usage_summaries: list[dict[str, Any]] | None = None,
    current_unknown: bool = False,
) -> dict[str, Any]:
    """Compute cross-round candidate, post, notification, and deduplicated usage totals from persisted receipts."""
    receipts = list_task_candidate_receipts(supabase, task_id)
    post_ids: list[str] = []
    seen_posts: set[str] = set()
    receipt_usage_summaries: list[dict[str, Any]] = []
    cross_round_unknown = bool(current_unknown)

    def _add_post(pid: Any) -> None:
        s = str(pid or "").strip()
        if s and s not in seen_posts:
            seen_posts.add(s)
            post_ids.append(s)

    review_c = held_c = skipped_c = blocked_c = failed_c = 0
    for row in receipts:
        _add_post(row.get("blog_post_id"))
        if isinstance(row.get("usage_summary"), dict):
            receipt_usage_summaries.append(row["usage_summary"])
        st = str(row.get("status") or "")
        unk = bool(row.get("has_unknown_side_effect", False))
        n_st = str(row.get("notification_status") or DailyNotificationStatusEnum.NOT_NEEDED.value)
        if unk or st == "pending" or n_st in (DailyNotificationStatusEnum.PENDING.value, DailyNotificationStatusEnum.UNKNOWN.value):
            cross_round_unknown = True
        if st == "review":
            review_c += 1
        elif st == "draft":
            held_c += 1
        elif st == "skipped_no_evidence":
            skipped_c += 1
        elif st == "pending" or unk:
            blocked_c += 1
        else:
            failed_c += 1

    for lp in legacy_posts or []:
        _add_post(lp.get("id"))
    for rep in candidate_reports:
        _add_post(rep.get("blog_post_id"))
        for extra_pid in rep.get("matched_post_ids") or []:
            _add_post(extra_pid)

    all_usage = [*receipt_usage_summaries, *(current_usage_summaries or [])]
    cross_round_usage = aggregate_usage_summaries(all_usage, has_unknown_side_effect=cross_round_unknown)
    return {
        "total_receipts": len(receipts),
        "review_candidates": review_c,
        "held_candidates": held_c,
        "skipped_no_evidence": skipped_c,
        "blocked_unknown_side_effect": blocked_c,
        "failed_candidates": failed_c,
        "total_saved_posts": len(post_ids),
        "post_ids": post_ids,
        "has_unknown_side_effect": cross_round_unknown,
        "usage_audit": cross_round_usage,
    }


def build_daily_run_result(
    *,
    outcome: str,
    task_id: str,
    candidate_reports: list[dict[str, Any]],
    usage_summaries: list[dict[str, Any]],
    has_unknown_side_effect: bool,
    this_round_unknown: bool | None = None,
    cross_round: dict[str, Any] | None = None,
    reason: str | None = None,
    existing_post_id: str | None = None,
) -> dict[str, Any]:
    """Construct structured per-round + cross-round summary keeping task-level usage_audit cumulative."""
    eff_this_unknown = has_unknown_side_effect if this_round_unknown is None else this_round_unknown
    this_round_usage = aggregate_usage_summaries(usage_summaries, has_unknown_side_effect=eff_this_unknown)
    cr = dict(cross_round) if isinstance(cross_round, dict) else {}
    raw_cr_usage = cr.get("usage_audit")
    cross_round_usage = dict(raw_cr_usage) if isinstance(raw_cr_usage, dict) else this_round_usage
    eff_unknown = bool(has_unknown_side_effect or cr.get("has_unknown_side_effect"))

    this_round = {
        "submitted_for_review": sum(
            1 for c in candidate_reports
            if c.get("status") == "review" and not c.get("reused") and c.get("notification_status") in ("sent", "not_needed", None)
        ),
        "review_notify_failed": sum(
            1 for c in candidate_reports if c.get("status") == "review" and c.get("notification_status") == "failed"
        ),
        "review_notify_unknown": sum(
            1 for c in candidate_reports if c.get("status") == "review" and c.get("notification_status") in ("unknown", "pending")
        ),
        "held_below_gate": sum(1 for c in candidate_reports if c.get("status") == "draft" and not c.get("reused")),
        "skipped_no_evidence": sum(1 for c in candidate_reports if c.get("status") == "skipped_no_evidence" and not c.get("reused")),
        "reused_existing": sum(1 for c in candidate_reports if c.get("reused")),
        "blocked_unknown_side_effect": sum(1 for c in candidate_reports if c.get("status") == "blocked_unknown_side_effect"),
        "failed": sum(1 for c in candidate_reports if c.get("status") == "failed"),
        "usage_audit": this_round_usage,
    }
    res: dict[str, Any] = {
        "outcome": outcome,
        "task_id": task_id,
        "has_unknown_side_effect": eff_unknown,
        "this_round": this_round,
        "cross_round": cr,
        "candidates": candidate_reports,
        "this_round_usage": this_round_usage,
        "cross_round_usage": cross_round_usage,
        "usage_audit": cross_round_usage,
    }
    if reason:
        res["reason"] = reason
    if existing_post_id:
        res["existing_post_id"] = existing_post_id
    return res


def resolve_blog_strategy_outcome(
    output_msg: str,
    run_result: Any,
    skip_reasons: Any,
) -> dict[str, Any]:
    """Map BlogGenerator outcome to existing archon_tasks status contract, XP eligibility, and audit metadata."""
    structured = dict(run_result) if isinstance(run_result, dict) else {}
    outcome = str(structured.get("outcome") or "").strip()
    if not outcome:
        msg = (output_msg or "").strip()
        lower = msg.lower()
        if msg.startswith("Failed"):
            outcome = "failed"
        elif msg.startswith("Blocked"):
            outcome = "blocked_unknown_side_effect"
        elif msg.startswith("Saved") and "notification" in lower:
            outcome = "review_saved_notify_unknown" if "unknown" in lower else "review_saved_notify_failed"
        elif msg.startswith("Skipped duplicate"):
            outcome = "skipped_duplicate"
        elif msg.startswith("Skipped") or msg == "No leads found for enrichment.":
            outcome = "skipped_no_evidence"
        elif "held " in lower and "draft" in lower:
            outcome = "held_below_gate"
        elif msg.startswith("Successfully generated 0 "):
            outcome = "failed"
        elif msg.startswith("Success"):
            outcome = "submitted_for_review"
        else:
            outcome = "failed"

    status_map: dict[str, tuple[str, bool, bool]] = {
        "submitted_for_review": (TaskStatusEnum.DONE.value, True, False),
        "reused_review": (TaskStatusEnum.DONE.value, False, False),
        "partial_review_with_unknown_side_effect": (TaskStatusEnum.REVIEW.value, False, True),
        "review_saved_notify_failed": (TaskStatusEnum.REVIEW.value, False, True),
        "review_saved_notify_unknown": (TaskStatusEnum.FAILED.value, False, True),
        "held_below_gate": (TaskStatusEnum.REVIEW.value, False, True),
        "skipped_no_evidence": (TaskStatusEnum.REVIEW.value, False, False),
        "skipped_duplicate": (TaskStatusEnum.REVIEW.value, False, False),
        "blocked_unknown_side_effect": (TaskStatusEnum.FAILED.value, False, True),
        "failed": (TaskStatusEnum.FAILED.value, False, False),
    }
    task_status, award_xp, held_for_review = status_map.get(
        outcome, (TaskStatusEnum.FAILED.value, False, False)
    )
    if structured.get("has_unknown_side_effect") is True and award_xp:
        task_status, award_xp, held_for_review = TaskStatusEnum.REVIEW.value, False, True

    normalized_skips = list(skip_reasons) if isinstance(skip_reasons, list) and skip_reasons else []
    exec_meta: dict[str, Any] = {
        **structured,
        "outcome": outcome,
        "task_status": task_status,
        "held_for_review": held_for_review,
        "awarded_xp": award_xp,
        "summary_message": output_msg,
    }
    if normalized_skips and "evidence_skip_reasons" not in exec_meta:
        exec_meta["evidence_skip_reasons"] = normalized_skips

    metadata_patch: dict[str, Any] = {
        "blog_execution_result": exec_meta,
        "held_for_review": held_for_review,
    }
    if normalized_skips:
        metadata_patch["evidence_skip_reasons"] = normalized_skips
    if isinstance(structured.get("usage_audit"), dict):
        metadata_patch["usage_audit"] = structured["usage_audit"]

    return {
        "outcome": outcome,
        "task_status": task_status,
        "award_xp": award_xp,
        "held_for_review": held_for_review,
        "metadata_patch": metadata_patch,
        "output_payload": {
            "content": output_msg,
            "outcome": outcome,
            "task_status": task_status,
            "details": exec_meta,
        },
    }
