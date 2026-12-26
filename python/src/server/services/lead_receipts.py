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
from ..config.logfire_config import get_logger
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
    try:
        supabase = supabase_factory()
        cached = await asyncio.to_thread(claim_receipt, supabase, action, run_id, batch_id, payload_hash)
    except LeadReceiptConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LeadReceiptUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc

    if cached is not None:
        return response_cls(**cached)

    try:
        response = await work_fn()
    except LeadBatchFailureHTTPException as exc:
        try:
            await asyncio.to_thread(fail_receipt, supabase, action, run_id, batch_id, exc.failure_receipt)
        except LeadReceiptUnavailableError as close_err:
            logger.warning("Failed to close failed lead receipt (%s/%s): %s", run_id, batch_id, close_err)
        raise

    try:
        await asyncio.to_thread(complete_receipt, supabase, action, run_id, batch_id, response.model_dump())
    except LeadReceiptUnavailableError as exc:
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
    try:
        supabase = supabase_factory()
        row = await asyncio.to_thread(get_receipt, supabase, action, run_id, batch_id)
    except LeadReceiptUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Lead receipt store unavailable") from exc
    except Exception as exc:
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
        except LeadReceiptUnavailableError as exc:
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
