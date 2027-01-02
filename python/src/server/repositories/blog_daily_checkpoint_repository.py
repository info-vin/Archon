"""Atomic CAS stage transitions, durable checkpoints, single-consumer recovery lease, and token_usage lookups."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .blog_daily_receipt_repository import (
    _RECEIPT_SELECT_COLS,
    DAILY_CANDIDATE_RECEIPTS_TABLE,
    DailyCandidateReceiptUnavailableError,
    DailyReceiptStatusEnum,
    _extract_rows,
    _pick_primary_post,
    close_daily_candidate_receipt,
    make_candidate_report,
    match_legacy_posts_for_candidate,
)

RECOVERABLE_CHECKPOINT_STAGES: frozenset[str] = frozenset({"draft_persisted", "audit_completed"})

_TOKEN_USAGE_SELECT_COLS = (
    "id,request_id,model,provider,input_tokens,output_tokens,cost_usd,"
    "context_type,run_id,batch_id,item_index,created_at"
)


class CheckpointConflictError(RuntimeError):
    """Raised when an atomic CAS transition updates 0 rows because another owner or stage transition won."""


def get_daily_candidate_receipt(
    supabase: Any, *, task_id: str, candidate_key: str
) -> dict[str, Any] | None:
    """Fetch a single daily candidate receipt by exact primary key (task_id, candidate_key)."""
    try:
        res = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .select(_RECEIPT_SELECT_COLS)
            .eq("task_id", task_id)
            .eq("candidate_key", candidate_key)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to read daily candidate receipt ({type(exc).__name__}): {exc}"
        ) from exc
    rows = _extract_rows(res, context="get_daily_candidate_receipt")
    return dict(rows[0]) if rows else None


def transition_candidate_stage_cas(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    expected_statuses: tuple[str, ...],
    expected_stages: tuple[str, ...],
    next_stage: str,
    expected_lock_owner: str | None = None,
    new_lock_owner: str | None = None,
    set_lock_claimed_at: bool = False,
    require_no_post: bool = True,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Atomically transition a receipt row via conditional CAS; returns updated row or None on 0-row conflict."""
    now_iso = datetime.now(UTC).isoformat()
    payload: dict[str, Any] = {
        "checkpoint_stage": next_stage,
        "updated_at": now_iso,
        **(extra_fields or {}),
    }
    if new_lock_owner is not None:
        payload["recovery_lock_owner"] = new_lock_owner
    if set_lock_claimed_at:
        payload["recovery_claimed_at"] = now_iso

    try:
        query = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .update(payload)
            .eq("task_id", task_id)
            .eq("candidate_key", candidate_key)
            .in_("status", list(expected_statuses))
            .in_("checkpoint_stage", list(expected_stages))
        )
        if expected_lock_owner is None:
            query = query.is_("recovery_lock_owner", "null")
        else:
            query = query.eq("recovery_lock_owner", expected_lock_owner)
        if require_no_post:
            query = query.is_("blog_post_id", "null")
        res = query.execute()
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"CAS transition to {next_stage} failed ({type(exc).__name__}): {exc}"
        ) from exc

    rows = _extract_rows(res, context=f"transition_candidate_stage_cas:{next_stage}")
    return dict(rows[0]) if len(rows) == 1 else None


def update_pending_candidate_diagnostic(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    reasons: list[str],
    usage_summary: dict[str, Any] | None = None,
    checkpoint_stage: str | None = None,
    expected_lock_owner: str | None = None,
) -> None:
    """Record pre-draft diagnostic stage on a pending receipt without overriding a recovery lock owner."""
    payload: dict[str, Any] = {
        "reasons": [str(r) for r in reasons],
        "updated_at": datetime.now(UTC).isoformat(),
    }
    if usage_summary is not None:
        payload["usage_summary"] = usage_summary
    if checkpoint_stage is not None:
        payload["checkpoint_stage"] = checkpoint_stage
    query = (
        supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
        .update(payload)
        .eq("task_id", task_id)
        .eq("candidate_key", candidate_key)
        .eq("status", DailyReceiptStatusEnum.PENDING.value)
    )
    if expected_lock_owner is None:
        query = query.is_("recovery_lock_owner", "null")
    else:
        query = query.eq("recovery_lock_owner", expected_lock_owner)
    query.execute()


def save_draft_checkpoint(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    checkpoint: dict[str, Any],
    usage_summary: dict[str, Any],
    checkpoint_stage: str = "draft_persisted",
    reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Atomically persist recoverable draft + usage via CAS BEFORE quality audit/rewrite."""
    extra: dict[str, Any] = {"draft_checkpoint": checkpoint, "usage_summary": usage_summary}
    if reasons is not None:
        extra["reasons"] = [str(r) for r in reasons]
    row = transition_candidate_stage_cas(
        supabase,
        task_id=task_id,
        candidate_key=candidate_key,
        expected_statuses=(DailyReceiptStatusEnum.PENDING.value,),
        expected_stages=("claimed", "evidence_collection", "llm_draft"),
        next_stage=checkpoint_stage,
        expected_lock_owner=None,
        extra_fields=extra,
    )
    if row is None:
        raise CheckpointConflictError(f"CAS conflict saving draft checkpoint for {task_id}/{candidate_key}")
    return row


def save_audit_checkpoint(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    checkpoint: dict[str, Any],
    usage_summary: dict[str, Any],
    reasons: list[str] | None = None,
    recovery_lock_owner: str | None = None,
) -> dict[str, Any]:
    """Atomically persist post-audit/rewrite checkpoint via CAS before cover resolution and DB post insertion."""
    extra: dict[str, Any] = {"draft_checkpoint": checkpoint, "usage_summary": usage_summary}
    if reasons is not None:
        extra["reasons"] = [str(r) for r in reasons]
    statuses = (
        (DailyReceiptStatusEnum.PENDING.value, DailyReceiptStatusEnum.FAILED.value)
        if recovery_lock_owner is not None
        else (DailyReceiptStatusEnum.PENDING.value,)
    )
    row = transition_candidate_stage_cas(
        supabase,
        task_id=task_id,
        candidate_key=candidate_key,
        expected_statuses=statuses,
        expected_stages=("quality_audit_and_rewrite",),
        next_stage="audit_completed",
        expected_lock_owner=recovery_lock_owner,
        extra_fields=extra,
    )
    if row is None:
        raise CheckpointConflictError(f"CAS conflict saving audit checkpoint for {task_id}/{candidate_key}")
    return row


def acquire_checkpoint_recovery_lock(
    supabase: Any,
    *,
    task_id: str,
    candidate_key: str,
    consumer_id: str,
) -> dict[str, Any] | None:
    """Atomically acquire single-consumer recovery lease via CAS; never unlocks by timeout."""
    clean_consumer = str(consumer_id or "").strip()
    if not clean_consumer:
        raise ValueError("consumer_id is required to acquire checkpoint recovery lock")
    now_iso = datetime.now(UTC).isoformat()
    try:
        res = (
            supabase.table(DAILY_CANDIDATE_RECEIPTS_TABLE)
            .update({
                "recovery_lock_owner": clean_consumer,
                "recovery_claimed_at": now_iso,
                "updated_at": now_iso,
            })
            .eq("task_id", task_id)
            .eq("candidate_key", candidate_key)
            .is_("recovery_lock_owner", "null")
            .is_("blog_post_id", "null")
            .in_("status", [DailyReceiptStatusEnum.PENDING.value, DailyReceiptStatusEnum.FAILED.value])
            .in_("checkpoint_stage", sorted(RECOVERABLE_CHECKPOINT_STAGES))
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to acquire checkpoint recovery lock ({type(exc).__name__}): {exc}"
        ) from exc
    rows = _extract_rows(res, context="acquire_checkpoint_recovery_lock")
    return dict(rows[0]) if len(rows) == 1 else None


def list_candidate_token_usage_rows(
    supabase: Any, *, correlation_id: str
) -> list[dict[str, Any]]:
    """Read-only exact token_usage lookup for a Bob daily candidate correlation_id (blog:{task_id}:{idx})."""
    clean_cid = str(correlation_id or "").strip()
    if not clean_cid:
        return []
    try:
        res = (
            supabase.table("token_usage")
            .select(_TOKEN_USAGE_SELECT_COLS)
            .eq("run_id", clean_cid)
            .order("created_at")
            .execute()
        )
    except Exception as exc:
        raise DailyCandidateReceiptUnavailableError(
            f"Failed to query token_usage for {clean_cid} ({type(exc).__name__}): {exc}"
        ) from exc
    return _extract_rows(res, context="list_candidate_token_usage_rows")


def reconcile_legacy_posts(
    supabase: Any,
    *,
    task_id: str,
    cand_key: str,
    cand_lead_id: str | None,
    company_label: str,
    cand_index: int,
    legacy_posts: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """If pre-migration blog_posts already exist for this task+candidate, close receipt and skip LLM."""
    matched = match_legacy_posts_for_candidate(
        legacy_posts,
        lead_id=cand_lead_id,
        company_name=company_label,
        candidate_index=cand_index,
        candidate_key=cand_key,
    )
    if not matched:
        return None
    primary, primary_id, is_rev = _pick_primary_post(matched)
    primary_score = primary.get("ai_score")
    close_daily_candidate_receipt(
        supabase,
        task_id=task_id,
        candidate_key=cand_key,
        status="review" if is_rev else "draft",
        has_unknown_side_effect=False,
        blog_post_id=primary_id,
        ai_score=primary_score if isinstance(primary_score, int) else None,
        checkpoint_stage="review" if is_rev else "draft",
        expected_lock_owner=None,
        enforce_lock_owner=True,
    )
    return {
        "action": "reused_review" if is_rev else "reused_draft",
        "post_id": primary_id or "existing",
        "report": make_candidate_report(
            cand_key,
            cand_lead_id,
            company_label,
            status="review" if is_rev else "draft",
            reused=True,
            unknown=False,
            legacy_reconciled=True,
            blog_post_id=primary_id,
            matched_post_ids=[str(p.get("id")) for p in matched if p.get("id")],
            ai_score=primary_score,
        ),
    }
