"""Server-side idempotency receipt helpers for internal leads endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from ..auth.internal_auth import (
    DOWNSTREAM_BATCH_ID as DOWNSTREAM_BATCH_ID,
)
from ..auth.internal_auth import (
    RECEIPT_PROTOCOL_VERSION,
)
from ..config.logfire_config import (
    SafeDiagnosticError,
    build_safe_exc_info,
    extract_safe_error_meta,
    get_logger,
    sanitize_log_label,
    summarize_log_id,
)
from ..repositories.lead_receipt_repository import (
    LeadReceiptConflictError,
    LeadReceiptUnavailableError,
    claim_receipt,
    complete_receipt,
    fail_receipt,
    get_receipt,
    list_receipt_items,
)

logger = get_logger(__name__)


class ReceiptStoreDiagnosticError(SafeDiagnosticError):
    """Sanitized chain-free diagnostic exception carrying no raw upstream message or payload."""


def log_receipt_store_failure(
    *,
    operation: str,
    action: str,
    run_id: str | None,
    exc: BaseException,
    batch_id: str | None = None,
    level: str = "error",
) -> None:
    """Log structured receipt-store failure diagnostics with safe exc_info without leaking secrets or payload."""
    error_type, error_code = extract_safe_error_meta(
        exc,
        context_wrapper_types=(LeadReceiptUnavailableError,),
    )
    safe_op = sanitize_log_label(operation)
    safe_action = sanitize_log_label(action)
    log_fn = logger.warning if level == "warning" else logger.error
    log_fn(
        "Lead receipt store failure: operation=%s action=%s run_id=%s batch_id=%s error_type=%s error_code=%s",
        safe_op,
        safe_action,
        summarize_log_id(run_id),
        summarize_log_id(batch_id),
        error_type,
        error_code,
        exc_info=build_safe_exc_info(
            exc,
            summary=f"operation={safe_op} error_type={error_type} error_code={error_code}",
            exc_cls=ReceiptStoreDiagnosticError,
        ),
    )


class LeadBatchFailureHTTPException(HTTPException):
    """HTTP 503 exception carrying structured failure-closure receipt metadata."""

    def __init__(self, *, status_code: int = 503, detail: str, failure_receipt: dict[str, Any]) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.failure_receipt = failure_receipt


def build_downstream_receipt_payload(run_id: str | None) -> dict[str, Any]:
    """Canonical payload for trigger-downstream claim and receipt-status query (SSOT)."""
    return {"action": "trigger-downstream", "run_id": run_id}


def compute_payload_hash(payload: Any) -> str:
    """Return a deterministic SHA-256 hex digest for a JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def execute_with_receipt[TResponse: BaseModel](
    supabase_factory: Callable[[], Any],
    action: str,
    run_id: str | None,
    batch_id: str | None,
    payload_obj: Any,
    work_fn: Callable[[], Awaitable[TResponse]],
    response_cls: type[TResponse],
) -> TResponse:
    """Run work_fn with atomic idempotency receipt when run_id and batch_id are provided."""
    if not (run_id and batch_id):
        return await work_fn()

    payload_hash = compute_payload_hash(payload_obj)
    operation = "supabase_factory"
    try:
        supabase = supabase_factory()
        operation = "claim_receipt"
        cached = await asyncio.to_thread(claim_receipt, supabase, action, run_id, batch_id, payload_hash)
    except LeadReceiptConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        log_receipt_store_failure(
            operation=operation,
            action=action,
            run_id=run_id,
            batch_id=batch_id,
            exc=exc,
        )
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc

    if cached is not None:
        return response_cls(**cached)

    try:
        response = await work_fn()
    except LeadBatchFailureHTTPException as exc:
        try:
            await asyncio.to_thread(fail_receipt, supabase, action, run_id, batch_id, exc.failure_receipt)
        except Exception as close_err:
            log_receipt_store_failure(
                operation="fail_receipt",
                action=action,
                run_id=run_id,
                batch_id=batch_id,
                exc=close_err,
                level="warning",
            )
        raise

    try:
        await asyncio.to_thread(complete_receipt, supabase, action, run_id, batch_id, response.model_dump())
    except LeadReceiptUnavailableError as exc:
        log_receipt_store_failure(
            operation="complete_receipt",
            action=action,
            run_id=run_id,
            batch_id=batch_id,
            exc=exc,
        )
        raise HTTPException(status_code=503, detail="Failed to persist lead receipt") from exc
    return response


async def query_receipt_status(
    supabase_factory: Callable[[], Any],
    action: str,
    run_id: str,
    batch_id: str,
    payload_obj: Any,
) -> dict[str, Any]:
    """Read-only receipt status check with server-side payload_hash verification."""
    payload_hash = compute_payload_hash(payload_obj)
    operation = "supabase_factory"
    try:
        supabase = supabase_factory()
        operation = "get_receipt"
        row = await asyncio.to_thread(get_receipt, supabase, action, run_id, batch_id)
    except Exception as exc:
        log_receipt_store_failure(
            operation=operation,
            action=action,
            run_id=run_id,
            batch_id=batch_id,
            exc=exc,
        )
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc

    if row is None:
        return {
            "protocol_version": RECEIPT_PROTOCOL_VERSION,
            "status": "not_found",
            "action": action,
            "run_id": run_id,
            "batch_id": batch_id,
            "response": None,
            "items": None,
        }
    if row.get("payload_hash") != payload_hash:
        raise HTTPException(status_code=409, detail="Receipt payload_hash mismatch")

    status = str(row.get("status") or "pending")
    items: list[dict[str, Any]] | None = None
    if action == "ingest" and status in ("completed", "failed", "pending"):
        try:
            loaded_items = await asyncio.to_thread(list_receipt_items, supabase, action, run_id, batch_id)
        except Exception as exc:
            log_receipt_store_failure(
                operation="list_receipt_items",
                action=action,
                run_id=run_id,
                batch_id=batch_id,
                exc=exc,
            )
            raise HTTPException(status_code=503, detail="Lead receipt item store unavailable") from exc
        items = loaded_items or None

    return {
        "protocol_version": RECEIPT_PROTOCOL_VERSION,
        "status": status,
        "action": action,
        "run_id": run_id,
        "batch_id": batch_id,
        "response": row.get("response") if status in ("completed", "failed") else None,
        "items": items,
    }
