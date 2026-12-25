"""Repository for atomic server-side idempotency receipts in lead_receipts."""

from __future__ import annotations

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

    raise LeadReceiptConflictError("Idempotency key is currently pending or incomplete")


def complete_receipt(
    supabase: Any,
    action: str,
    run_id: str,
    batch_id: str,
    response_body: dict[str, Any],
) -> None:
    """Mark a claimed receipt as completed and verify exactly one row was updated."""
    try:
        res = (
            supabase.table("lead_receipts")
            .update({"status": "completed", "response": response_body})
            .eq("action", action)
            .eq("run_id", run_id)
            .eq("batch_id", batch_id)
            .eq("status", "pending")
            .execute()
        )
    except Exception as exc:
        raise LeadReceiptUnavailableError(f"Failed to complete lead receipt: {exc}") from exc

    rows = getattr(res, "data", None) or []
    if len(rows) != 1:
        raise LeadReceiptUnavailableError("Failed to confirm lead receipt completion")
