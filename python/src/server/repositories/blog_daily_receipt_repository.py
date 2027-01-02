"""Persistent per-candidate idempotency receipts and legacy post recognition for Daily Market Report."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from ..services.shared_constants import BlogStatusEnum

DAILY_CANDIDATE_RECEIPTS_TABLE = "blog_daily_candidate_receipts"


class DailyReceiptStatusEnum(StrEnum):
    PENDING = "pending"
    REVIEW = "review"
    DRAFT = "draft"
    SKIPPED_NO_EVIDENCE = "skipped_no_evidence"
    FAILED = "failed"


class DailyNotificationStatusEnum(StrEnum):
    NOT_NEEDED = "not_needed"
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    UNKNOWN = "unknown"


_VALID_RECEIPT_STATUSES: frozenset[str] = frozenset(item.value for item in DailyReceiptStatusEnum)
_VALID_NOTIFICATION_STATUSES: frozenset[str] = frozenset(item.value for item in DailyNotificationStatusEnum)
_RECEIPT_SELECT_COLS = (
    "task_id,candidate_key,candidate_index,lead_id,company_name,status,"
    "blog_post_id,ai_score,reasons,skip_reason,has_unknown_side_effect,"
    "notification_status,notification_error,usage_summary,created_at,updated_at"
)
_SAVED_POST_STATUSES: frozenset[str] = frozenset({
    BlogStatusEnum.REVIEW.value, BlogStatusEnum.PUBLISHED.value,
    BlogStatusEnum.DRAFT.value, BlogStatusEnum.CHANGES_REQUESTED.value,
})


class DailyCandidateReceiptUnavailableError(RuntimeError):
    """Raised when persistent daily candidate receipt storage is missing, unapplied, or fails closed."""


def build_candidate_key(candidate_index: int, lead_id: str | None, company_name: str) -> str:
    """Derive a deterministic per-task candidate key prioritizing lead_id."""
    clean_lead = str(lead_id or "").strip()
    if clean_lead:
        return f"lead:{clean_lead}"
    clean_company = " ".join(str(company_name or "").strip().lower().split())[:64] or "unknown"
    return f"idx:{candidate_index}:{clean_company}"


def _is_unique_violation(exc: BaseException) -> bool:
    code = str(getattr(exc, "code", "") or "")
    if code == "23505":
        return True
    msg = str(exc).lower()
    return "23505" in msg or "duplicate key value violates unique constraint" in msg


def _extract_rows(res: Any, *, context: str) -> list[dict[str, Any]]:
    raw = getattr(res, "data", None)
    if not isinstance(raw, list) or any(not isinstance(row, dict) for row in raw):
        raise DailyCandidateReceiptUnavailableError(f"{context}: malformed or non-list response")
    return raw


def claim_daily_candidate(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    candidate_index: int,
    lead_id: str | None,
    company_name: str,
) -> tuple[str, dict[str, Any]]:
    """Atomically claim (task_id, candidate_key) via DB PK INSERT; fail closed if store is unavailable."""
    clean_task_id = str(task_id or "").strip()
    if not clean_task_id:
        raise DailyCandidateReceiptUnavailableError("Missing task_id for daily candidate receipt claim")
    if supabase is None:
        raise DailyCandidateReceiptUnavailableError("Supabase client is unavailable for daily candidate receipt claim")

    insert_payload: dict[str, Any] = {
        "task_id": clean_task_id,
        "candidate_key": candidate_key,
        "candidate_index": candidate_index,
        "lead_id": str(lead_id).strip() if lead_id else None,
        "company_name": str(company_name or "目標企業"),
        "status": "pending",
        "has_unknown_side_effect": True,
        "notification_status": DailyNotificationStatusEnum.NOT_NEEDED.value,
        "notification_error": None,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    try:
        res = supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE).insert(insert_payload).execute()
    except Exception as exc:
        if not _is_unique_violation(exc):
            raise DailyCandidateReceiptUnavailableError(
                f"Failed to claim daily candidate receipt ({type(exc).__name__}): {exc}"
            ) from exc
    else:
        rows = _extract_rows(res, context="claim_daily_candidate")
        if len(rows) != 1:
            raise DailyCandidateReceiptUnavailableError("claim_daily_candidate: expected 1 inserted row")
        return "claimed", dict(rows[0])

    try:
        existing_res = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .select(_RECEIPT_SELECT_COLS)
            .eq("task_id", clean_task_id)
            .eq("candidate_key", candidate_key)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to read existing daily candidate receipt ({type(exc).__name__}): {exc}"
        ) from exc

    existing_rows = _extract_rows(existing_res, context="read_existing_daily_candidate_receipt")
    if len(existing_rows) != 1:
        raise DailyCandidateReceiptUnavailableError(
            "Unique conflict on daily candidate receipt, but existing row could not be loaded"
        )
    return "existing", dict(existing_rows[0])


def close_daily_candidate_receipt(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    status: str,
    has_unknown_side_effect: bool,
    blog_post_id: str | None = None,
    ai_score: int | None = None,
    reasons: list[str] | None = None,
    skip_reason: str | None = None,
    usage_summary: dict[str, Any] | None = None,
    notification_status: str | None = None,
    notification_error: str | None = None,
) -> dict[str, Any]:
    """Persist terminal/closed state for a claimed daily candidate receipt; fail closed on write error."""
    if status not in _VALID_RECEIPT_STATUSES:
        raise ValueError(f"Invalid daily candidate receipt status: {status!r}")
    if notification_status is not None and notification_status not in _VALID_NOTIFICATION_STATUSES:
        raise ValueError(f"Invalid daily candidate notification status: {notification_status!r}")
    payload: dict[str, Any] = {
        "status": status,
        "has_unknown_side_effect": bool(has_unknown_side_effect),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    if blog_post_id is not None:
        payload["blog_post_id"] = blog_post_id
    if ai_score is not None:
        payload["ai_score"] = int(ai_score)
    if reasons is not None:
        payload["reasons"] = [str(r) for r in reasons]
    if skip_reason is not None:
        payload["skip_reason"] = skip_reason
    if usage_summary is not None:
        payload["usage_summary"] = usage_summary
    if notification_status is not None:
        payload["notification_status"] = notification_status
        payload["notification_error"] = notification_error

    try:
        res = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .update(payload)
            .eq("task_id", task_id)
            .eq("candidate_key", candidate_key)
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(f"Failed to update daily candidate receipt ({type(exc).__name__}): {exc}") from exc
    rows = _extract_rows(res, context="close_daily_candidate_receipt")
    if len(rows) != 1:
        raise DailyCandidateReceiptUnavailableError("close_daily_candidate_receipt: expected 1 updated row")
    return dict(rows[0])


def update_pending_candidate_diagnostic(
    supabase: Any, *, task_id: str, candidate_key: str, reasons: list[str], usage_summary: dict[str, Any] | None = None
) -> None:
    """Record best-effort stage checkpoint diagnostics on a pending receipt without changing status or unknown flag."""
    payload: dict[str, Any] = {"reasons": [str(r) for r in reasons], "updated_at": datetime.now(UTC).isoformat()}
    if usage_summary is not None:
        payload["usage_summary"] = usage_summary
    supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE).update(payload).eq("task_id", task_id).eq("candidate_key", candidate_key).eq("status", DailyReceiptStatusEnum.PENDING.value).execute()


def list_task_candidate_receipts(supabase: Any, task_id: str) -> list[dict[str, Any]]:
    """Return all persisted daily candidate receipts for task_id ordered by candidate_index."""
    try:
        res = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .select(_RECEIPT_SELECT_COLS)
            .eq("task_id", task_id)
            .order("candidate_index")
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to list daily candidate receipts ({type(exc).__name__}): {exc}"
        ) from exc
    return _extract_rows(res, context="list_task_candidate_receipts")


def find_legacy_task_blog_posts(supabase: Any, task_id: str) -> list[dict[str, Any]]:
    """Fetch existing non-archived blog_posts linked to task_id via generation_metadata->>task_id."""
    try:
        res = (
            supabase.table("blog_posts")  # 合法
            .select("id,title,status,ai_score,lead_id,source_lead_id,generation_metadata,created_at")
            .eq("generation_metadata->>task_id", task_id)
            .neq("status", BlogStatusEnum.ARCHIVED.value)
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to query legacy task blog posts ({type(exc).__name__}): {exc}"
        ) from exc
    rows = _extract_rows(res, context="find_legacy_task_blog_posts")
    matched: list[dict[str, Any]] = []
    for row in rows:
        raw_meta = row.get("generation_metadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        if str(meta.get("task_id") or "") == task_id and str(row.get("status") or "").lower() in _SAVED_POST_STATUSES:
            matched.append(row)
    return matched


def match_legacy_posts_for_candidate(
    legacy_posts: list[dict[str, Any]],
    *,
    lead_id: str | None,
    company_name: str,
    candidate_index: int,
) -> list[dict[str, Any]]:
    """Match pre-existing blog_posts belonging to the same task candidate (by lead_id or fallback identity)."""
    clean_lead = str(lead_id or "").strip()
    clean_company = str(company_name or "").strip().lower()
    matched: list[dict[str, Any]] = []
    for row in legacy_posts:
        raw_meta = row.get("generation_metadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        row_leads = {
            str(v).strip()
            for v in (row.get("lead_id"), row.get("source_lead_id"), meta.get("lead_id"))
            if isinstance(v, str) and v.strip()
        }
        if clean_lead:
            if clean_lead in row_leads:
                matched.append(row)
        else:
            meta_company = str(meta.get("company_name") or "").strip().lower()
            meta_idx = meta.get("candidate_index")
            if (clean_company and meta_company == clean_company) or (
                isinstance(meta_idx, int) and meta_idx == candidate_index
            ):
                matched.append(row)
    return matched


def make_candidate_report(
    cand_key: str, lead_id: str | None, company: str, *, status: str, reused: bool, unknown: bool, **extra: Any
) -> dict[str, Any]:
    """Build a uniform per-candidate execution report record."""
    return {
        "candidate_key": cand_key, "lead_id": lead_id, "company_name": company,
        "status": status, "reused": reused, "has_unknown_side_effect": unknown, **extra,
    }


def _pick_primary_post(posts: list[dict[str, Any]]) -> tuple[dict[str, Any], str | None, bool]:
    primary = next((p for p in posts if str(p.get("status") or "").lower() in ("review", "published")), posts[0])
    pid = str(primary.get("id") or "") or None
    return primary, pid, str(primary.get("status") or "").lower() in ("review", "published")


def reconcile_existing_receipt(
    receipt_row: dict[str, Any],
    *,
    cand_key: str, cand_lead_id: str | None, company_label: str, cand_index: int, get_legacy_posts: Any,
) -> dict[str, Any]:
    """Classify a 23505-conflicted receipt row into reuse/short-circuit/block without invoking LLM."""
    r_status = str(receipt_row.get("status") or "pending")
    r_unknown = bool(receipt_row.get("has_unknown_side_effect", False))
    r_post_id = str(receipt_row.get("blog_post_id") or "") or None

    if r_status == "review":
        notif_status = str(receipt_row.get("notification_status") or DailyNotificationStatusEnum.SENT.value)
        notif_err = receipt_row.get("notification_error")
        if r_unknown or notif_status in (DailyNotificationStatusEnum.UNKNOWN.value, DailyNotificationStatusEnum.PENDING.value):
            action = "reused_review_notify_unknown"
            eff_unknown = True
        elif notif_status == DailyNotificationStatusEnum.FAILED.value:
            action = "reused_review_notify_failed"
            eff_unknown = False
        else:
            action = "reused_review"
            eff_unknown = False
        return {
            "action": action, "unknown": eff_unknown, "post_id": r_post_id or "existing",
            "notification_status": notif_status, "notification_error": notif_err,
            "report": make_candidate_report(
                cand_key, cand_lead_id, company_label, status="review", reused=True, unknown=eff_unknown,
                blog_post_id=r_post_id, ai_score=receipt_row.get("ai_score"),
                notification_status=notif_status, notification_error=notif_err,
            ),
        }
    if r_status == "draft" and not r_unknown:
        return {
            "action": "reused_draft", "unknown": False,
            "report": make_candidate_report(
                cand_key, cand_lead_id, company_label, status="draft", reused=True, unknown=False,
                blog_post_id=r_post_id, ai_score=receipt_row.get("ai_score"),
            ),
        }
    if r_status == "skipped_no_evidence" and not r_unknown:
        reason = str(receipt_row.get("skip_reason") or "no_grounded_evidence")
        skip_entry: dict[str, Any] = {
            "company_name": company_label, "lead_id": cand_lead_id, "reason": reason,
            "checked_source_ids": [], "reused": True,
        }
        return {
            "action": "reused_skip", "unknown": False, "skip_entry": skip_entry,
            "report": make_candidate_report(
                cand_key, cand_lead_id, company_label, status="skipped_no_evidence", reused=True, unknown=False, skip_reason=reason,
            ),
        }

    landed = match_legacy_posts_for_candidate(
        get_legacy_posts(), lead_id=cand_lead_id, company_name=company_label, candidate_index=cand_index
    )
    if landed:
        primary, primary_id, is_rev = _pick_primary_post(landed)
        return {
            "action": "reused_review" if is_rev else "reused_draft", "unknown": True, "post_id": primary_id or "existing",
            "report": make_candidate_report(
                cand_key, cand_lead_id, company_label, status="review" if is_rev else "draft", reused=True, unknown=True,
                blog_post_id=primary_id, matched_post_ids=[str(p.get("id")) for p in landed if p.get("id")], ai_score=primary.get("ai_score"),
            ),
        }

    return {
        "action": "blocked_unknown", "unknown": True,
        "report": make_candidate_report(
            cand_key, cand_lead_id, company_label, status="blocked_unknown_side_effect", reused=True,
            unknown=True, reason="pending_or_unknown_side_effect_blocked",
        ),
    }


def reconcile_legacy_posts(
    supabase: Any,
    *,
    task_id: str, cand_key: str, cand_lead_id: str | None, company_label: str, cand_index: int, legacy_posts: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """If pre-migration blog_posts already exist for this task+candidate, close receipt and skip LLM."""
    matched = match_legacy_posts_for_candidate(
        legacy_posts, lead_id=cand_lead_id, company_name=company_label, candidate_index=cand_index
    )
    if not matched:
        return None
    primary, primary_id, is_rev = _pick_primary_post(matched)
    primary_score = primary.get("ai_score")
    close_daily_candidate_receipt(
        supabase, task_id=task_id, candidate_key=cand_key, status="review" if is_rev else "draft",
        has_unknown_side_effect=False, blog_post_id=primary_id, ai_score=primary_score if isinstance(primary_score, int) else None,
    )
    return {
        "action": "reused_review" if is_rev else "reused_draft", "post_id": primary_id or "existing",
        "report": make_candidate_report(
            cand_key, cand_lead_id, company_label, status="review" if is_rev else "draft", reused=True, unknown=False,
            legacy_reconciled=True, blog_post_id=primary_id,
            matched_post_ids=[str(p.get("id")) for p in matched if p.get("id")], ai_score=primary_score,
        ),
    }
