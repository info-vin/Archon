"""Repository for atomic server-side idempotency receipts in lead_receipts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class LeadReceiptConflictError(Exception):
    """Raised when an idempotency key is in-progress or reused with a different payload."""


class LeadReceiptUnavailableError(Exception):
    """Raised when the receipt store is unavailable or fails to confirm state."""


def _is_unique_violation(exc: Exception) -> bool:
    return str(getattr(exc, "code", None)) == "23505"


def get_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
) -> dict[str, Any] | None:
    """Read-only lookup of a lead_receipts row by (action, run_id, batch_id)."""
    try:
        res = (
            supabase.table("lead_receipts")
            .select("payload_hash,status,response")
            .eq("action", action)
            .eq("run_id", run_id)
            .eq("batch_id", batch_id)
            .execute()
        )
    except Exception as exc:
        raise LeadReceiptUnavailableError(f"Failed to query lead receipt: {exc}") from exc
    raw_data = getattr(res, "data", None)
    if not isinstance(raw_data, list):
        raise LeadReceiptUnavailableError("Lead receipt query returned non-list data")
    if len(raw_data) == 0:
        return None
    if len(raw_data) != 1 or not isinstance(raw_data[0], dict):
        raise LeadReceiptUnavailableError("Lead receipt query returned malformed row")
    return raw_data[0]


def claim_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
    payload_hash: str,
) -> dict[str, Any] | None:
    """Atomically claim an idempotency key via INSERT; return cached response on replay."""
    try:
        res = (
            supabase.table("lead_receipts")
            .insert(
                {
                    "action": action,
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "payload_hash": payload_hash,
                    "status": "pending",
                    "response": None,
                }
            )
            .execute()
        )
    except Exception as exc:
        if not _is_unique_violation(exc):
            raise LeadReceiptUnavailableError(f"Failed to claim lead receipt: {exc}") from exc
    else:
        rows = getattr(res, "data", None) or []
        if len(rows) != 1:
            raise LeadReceiptUnavailableError("Failed to confirm lead receipt claim")
        return None

    try:
        res = (
            supabase.table("lead_receipts")
            .select("payload_hash,status,response")
            .eq("action", action)
            .eq("run_id", run_id)
            .eq("batch_id", batch_id)
            .execute()
        )
    except Exception as exc:
        raise LeadReceiptUnavailableError(f"Failed to read existing lead receipt: {exc}") from exc

    rows = getattr(res, "data", None) or []
    if not rows:
        raise LeadReceiptUnavailableError("Lead receipt conflict occurred but existing row was not found")

    row = rows[0]
    if row.get("payload_hash") != payload_hash:
        raise LeadReceiptConflictError("Idempotency key conflict: payload mismatch")
    if row.get("status") == "completed" and row.get("response") is not None:
        return dict(row["response"])
    if row.get("status") == "failed":
        raise LeadReceiptConflictError("Idempotency key closed as failed; inspect receipt-status before retry")

    raise LeadReceiptConflictError("Idempotency key is currently pending or incomplete")


def _update_pending_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
    *,
    target_status: str,
    response_body: dict[str, Any],
    error_context: str,
) -> None:
    try:
        res = (
            supabase.table("lead_receipts")
            .update({"status": target_status, "response": response_body})
            .eq("action", action)
            .eq("run_id", run_id)
            .eq("batch_id", batch_id)
            .eq("status", "pending")
            .execute()
        )
    except Exception as exc:
        raise LeadReceiptUnavailableError(f"{error_context}: {exc}") from exc

    rows = getattr(res, "data", None) or []
    if len(rows) != 1:
        raise LeadReceiptUnavailableError(f"{error_context}: expected 1 updated row")


def complete_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
    response_body: dict[str, Any],
) -> None:
    """Mark a claimed receipt as completed and verify exactly one row was updated."""
    _update_pending_receipt(
        supabase,
        action,
        run_id,
        batch_id,
        target_status="completed",
        response_body=response_body,
        error_context="Failed to confirm lead receipt completion",
    )


def fail_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
    failure_body: dict[str, Any],
) -> None:
    """Close a claimed pending receipt as failed with structured audit payload."""
    _update_pending_receipt(
        supabase,
        action,
        run_id,
        batch_id,
        target_status="failed",
        response_body=failure_body,
        error_context="Failed to record lead receipt failure closure",
    )


def upsert_receipt_items(supabase: Any, items: list[dict[str, Any]]) -> None:
    """Persist per-item auditable receipt records into lead_receipt_items."""
    if not items:
        return
    try:
        supabase.table("lead_receipt_items").upsert(
            items,
            on_conflict="action,run_id,batch_id,item_index",
        ).execute()
    except Exception as exc:
        raise LeadReceiptUnavailableError(f"Failed to persist lead receipt items: {exc}") from exc


def _fetch_paginated(
    query_factory: Callable[[], Any],
    *,
    error_context: str,
    page_size: int = 1000,
) -> list[dict[str, Any]]:
    """Fetch all matching rows via deterministic .range() paging until empty or exact count."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    collected: list[dict[str, Any]] = []
    offset = 0
    while True:
        query = query_factory().range(offset, offset + page_size - 1)
        try:
            res = query.execute()
        except Exception as exc:
            raise LeadReceiptUnavailableError(f"{error_context}: {exc}") from exc

        raw_data = getattr(res, "data", None)
        if not isinstance(raw_data, list) or any(not isinstance(row, dict) for row in raw_data):
            raise LeadReceiptUnavailableError(f"{error_context}: malformed response rows")
        if not raw_data:
            break
        collected.extend(raw_data)

        exact_count = getattr(res, "count", None)
        if (
            isinstance(exact_count, int)
            and not isinstance(exact_count, bool)
            and len(collected) >= exact_count
        ):
            break
        offset += len(raw_data)
    return collected


def list_receipt_items(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str | None = None,
) -> list[dict[str, Any]]:
    """Read per-item receipt records for an action/run (optionally scoped to batch_id)."""
    def _build() -> Any:
        query = (
            supabase.table("lead_receipt_items")
            .select(
                "action,run_id,batch_id,item_index,source_job_url,payload_hash,"
                "item_status,decision,stage,error_code,error_detail,"
                "has_unknown_side_effect,lead_id,model_calls,created_at,updated_at"
            )
            .eq("action", action)
            .eq("run_id", run_id)
        )
        if batch_id is not None:
            query = query.eq("batch_id", batch_id)
        return query.order("batch_id").order("item_index")

    return _fetch_paginated(_build, error_context="Failed to query lead receipt items")


def list_run_receipts(supabase: Any, run_id: str) -> list[dict[str, Any]]:
    """List all lead_receipts rows belonging to a run_id."""
    def _build() -> Any:
        return (
            supabase.table("lead_receipts")
            .select("action,run_id,batch_id,payload_hash,status,response,created_at")
            .eq("run_id", run_id)
            .order("created_at")
            .order("action")
            .order("batch_id")
        )

    return _fetch_paginated(_build, error_context="Failed to query run receipts")


def list_run_token_usage(supabase: Any, run_id: str) -> list[dict[str, Any]]:
    """List correlated token_usage rows for a run_id."""
    def _build() -> Any:
        return (
            supabase.table("token_usage")
            .select(
                "id,request_id,model,provider,input_tokens,output_tokens,total_tokens,"
                "cost_usd,context_type,run_id,batch_id,item_index,created_at"
            )
            .eq("run_id", run_id)
            .order("created_at")
            .order("id")
        )

    return _fetch_paginated(_build, error_context="Failed to query run token usage")
