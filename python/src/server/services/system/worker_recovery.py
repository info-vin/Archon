"""Worker recovery tracking, redacted stage diagnostics, and unknown-side-effect re-dispatch guards."""

from __future__ import annotations

import inspect
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.repositories.blog_daily_receipt_repository import (
    DailyCandidateReceiptUnavailableError,
    DailyNotificationStatusEnum,
    list_task_candidate_receipts,
)
from src.server.services.shared_constants import AgentUUIDs, TaskFeatureEnum

logger = get_logger(__name__)

_MAX_RECOVERY_EVENTS = 20


async def hydrate_task_metadata(task_service_obj: Any, task: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Read internal task metadata via get_task when public list_tasks omits private metadata."""
    if isinstance(task.get("metadata"), dict):
        return True, dict(task["metadata"])
    task_id = str(task.get("id") or "").strip()
    get_fn = getattr(task_service_obj, "get_task", None)
    if not task_id or not callable(get_fn):
        return True, {}
    try:
        res_or_coro = get_fn(task_id)
        if not inspect.isawaitable(res_or_coro):
            return True, {}
        ok, res = await res_or_coro
    except Exception as exc:
        logger.error("Worker recovery: failed to hydrate task metadata for %s (%s)", task_id, type(exc).__name__)
        return False, {}
    if not ok or not isinstance(res, dict):
        logger.error("Worker recovery: get_task failed while hydrating metadata for %s", task_id)
        return False, {}
    full_task = res.get("task")
    if isinstance(full_task, dict) and isinstance(full_task.get("metadata"), dict):
        return True, dict(full_task["metadata"])
    return True, {}


def has_interrupted_execution_side_effect(existing_meta: dict[str, Any]) -> bool:
    """Return True when metadata already records an interrupted in-flight agent execution."""
    if existing_meta.get("blocked_unknown_side_effect") is True:
        return True
    we = existing_meta.get("worker_execution")
    if isinstance(we, dict) and we.get("last_status") == "cancelled" and we.get("last_stage") == "executing_agent":
        return True
    return False


def is_receipt_guarded_task(task: dict[str, Any]) -> bool:
    """Return True when a task belongs to a receipt-guarded Bob daily market report pipeline."""
    feature = str(task.get("feature") or "").strip().lower()
    if feature == TaskFeatureEnum.CONTENT_MARKETING.value:
        return True
    assignee_id = str(task.get("assignee_id") or "").strip()
    assignee = str(task.get("assignee") or "").strip().lower()
    title = str(task.get("title") or "").strip().lower()
    meta: dict[str, Any] = task["metadata"] if isinstance(task.get("metadata"), dict) else {}
    if isinstance(meta.get("candidate_leads"), list) and len(meta["candidate_leads"]) > 0:
        return True
    if "daily market intelligence" in title:
        return True
    return assignee_id == AgentUUIDs.MARKET_BOT or assignee in ("marketbot", "archon marketbot")


def summarize_receipt_for_worker(row: dict[str, Any]) -> dict[str, Any]:
    """Build a strictly redacted receipt summary for task metadata (NEVER includes draft full text)."""
    return {
        "candidate_key": str(row.get("candidate_key") or ""),
        "status": str(row.get("status") or "pending"),
        "checkpoint_stage": row.get("checkpoint_stage"),
        "has_unknown_side_effect": bool(row.get("has_unknown_side_effect", False)),
        "notification_status": str(row.get("notification_status") or DailyNotificationStatusEnum.NOT_NEEDED.value),
        "has_draft_checkpoint": isinstance(row.get("draft_checkpoint"), dict),
        "recovery_lock_owner": row.get("recovery_lock_owner"),
        "blog_post_id": row.get("blog_post_id"),
    }


def inspect_zombie_task_receipts(
    supabase: Any, task: dict[str, Any]
) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Inspect persistent candidate receipts for a zombie task; fail-closed if unknown or store unavailable."""
    if not is_receipt_guarded_task(task):
        return False, None, []
    task_id = str(task.get("id") or "").strip()
    if not task_id or supabase is None:
        return True, "receipt_store_unavailable", []
    try:
        rows = list_task_candidate_receipts(supabase, task_id)
    except (DailyCandidateReceiptUnavailableError, Exception) as exc:
        logger.error("Worker recovery: receipt inspection failed for %s (%s); blocking re-dispatch.", task_id, type(exc).__name__)
        return True, f"receipt_store_unavailable:{type(exc).__name__}", []

    summaries = [summarize_receipt_for_worker(r) for r in rows]
    for s in summaries:
        if (
            s["status"] == "pending"
            or s["has_unknown_side_effect"] is True
            or s["notification_status"] in (DailyNotificationStatusEnum.PENDING.value, DailyNotificationStatusEnum.UNKNOWN.value)
        ):
            return True, "pending_or_unknown_side_effect_receipt", summaries
    return False, None, summaries


def build_worker_recovery_metadata(
    existing_meta: Any,
    *,
    action: str,
    previous_status: str,
    new_status: str,
    attempt: int,
    max_retries: int,
    detected_at: str,
    interrupted_at: Any = None,
    block_reason: str | None = None,
    receipt_summaries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Preserve first-interruption and re-dispatch diagnostic trail without overwriting prior attempts."""
    meta: dict[str, Any] = dict(existing_meta) if isinstance(existing_meta, dict) else {}
    raw_prev_rec = meta.get("worker_recovery")
    prev_rec: dict[str, Any] = raw_prev_rec if isinstance(raw_prev_rec, dict) else {}
    raw_prev_events = prev_rec.get("events")
    prev_events = [dict(e) for e in raw_prev_events if isinstance(e, dict)] if isinstance(raw_prev_events, list) else []

    event: dict[str, Any] = {
        "source": "worker_startup_zombie_reaper",
        "action": action,
        "previous_status": previous_status,
        "new_status": new_status,
        "attempt": attempt,
        "max_retries": max_retries,
        "detected_at": detected_at,
    }
    if block_reason:
        event["block_reason"] = block_reason
    if receipt_summaries:
        event["receipt_summaries"] = receipt_summaries

    events = [*prev_events, event][-_MAX_RECOVERY_EVENTS:]
    first_interrupted_at = prev_rec.get("first_interrupted_at") or interrupted_at or detected_at
    first_action = prev_rec.get("first_action") or action

    worker_recovery: dict[str, Any] = {
        "first_interrupted_at": first_interrupted_at,
        "first_action": first_action,
        "last_action": action,
        "last_detected_at": detected_at,
        "total_recovery_events": int(prev_rec.get("total_recovery_events") or len(prev_events)) + 1,
        "blocked_reason": block_reason,
        "events": events,
    }
    out: dict[str, Any] = {"worker_recovery": worker_recovery}
    if action == "blocked_unknown_side_effect":
        out["blocked_unknown_side_effect"] = True
        out["outcome"] = "blocked_unknown_side_effect"
        out["held_for_review"] = True
    return out


def build_worker_execution_metadata(
    existing_meta: Any,
    *,
    stage: str,
    attempt_id: str,
    agent_id: str,
    status: str,
    timestamp: str,
    error_type: str | None = None,
) -> dict[str, Any]:
    """Append redacted worker stage transition evidence onto task metadata."""
    meta: dict[str, Any] = dict(existing_meta) if isinstance(existing_meta, dict) else {}
    raw_prev_exec = meta.get("worker_execution")
    prev_exec: dict[str, Any] = raw_prev_exec if isinstance(raw_prev_exec, dict) else {}
    raw_prev_events = prev_exec.get("events")
    prev_events = [dict(e) for e in raw_prev_events if isinstance(e, dict)] if isinstance(raw_prev_events, list) else []
    event: dict[str, Any] = {
        "stage": stage,
        "attempt_id": attempt_id,
        "agent_id": agent_id,
        "status": status,
        "timestamp": timestamp,
    }
    if error_type:
        event["error_type"] = error_type
    events = [*prev_events, event][-_MAX_RECOVERY_EVENTS:]
    return {
        "worker_execution": {
            "first_started_at": prev_exec.get("first_started_at") or timestamp,
            "last_attempt_id": attempt_id,
            "last_stage": stage,
            "last_status": status,
            "last_updated_at": timestamp,
            "last_error_type": error_type,
            "events": events,
        }
    }
