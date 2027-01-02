"""Verified terminal closure for isolated_pending batches against receipt-status and run-audit."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from scripts.harvester_client import wait_for_api_ready
from scripts.harvester_config import DEFAULT_HEALTH_WAIT_TIMEOUT_SECS, DEFAULT_INGEST_TIMEOUT_SECS, env_float
from scripts.harvester_isolation import ensure_downstream_once
from scripts.harvester_receipts import (
    fetch_run_audit,
    validate_receipt_items_list,
    validate_receipt_response,
    validate_run_audit_batch_parity,
)
from src.server.auth.internal_auth import INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal


async def _fetch_audit_evidence(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    headers: dict[str, str],
    run_id: str,
    batch_id: str,
    jobs: list[dict[str, Any]],
    timeout_secs: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    status_resp = await client.post(
        f"{base_url}/internal/leads/receipt-status",
        json={"action": "ingest", "run_id": run_id, "batch_id": batch_id, "jobs": jobs},
        headers=headers,
        timeout=timeout_secs,
    )
    if status_resp.status_code == 409:
        raise RuntimeError("Receipt payload_hash mismatch on server; cannot close isolated batch")
    if status_resp.status_code != 200:
        raise RuntimeError(f"Failed to verify closure receipt-status (HTTP {status_resp.status_code})")
    s_body = status_resp.json()
    if (
        not isinstance(s_body, dict)
        or s_body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
        or s_body.get("action") != "ingest"
        or s_body.get("run_id") != run_id
        or s_body.get("batch_id") != batch_id
    ):
        raise RuntimeError("Invalid receipt-status protocol or key while closing isolated batch")

    audit_body = await fetch_run_audit(
        client,
        base_url=base_url,
        headers=headers,
        run_id=run_id,
        timeout_secs=timeout_secs,
    )
    return s_body, audit_body


async def close_isolated_batch(
    journal: HarvestJournal,
    api_url: str,
    internal_token: str,
    *,
    run_id: str,
    batch_id: str,
    audit_reason: str,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    wait_for_ready: bool | None = None,
) -> dict[str, Any]:
    """Verify server terminal receipt + items + real run-audit per-batch receipt/usage, then atomically close."""
    if timeout_secs <= 0:
        raise ValueError("timeout_secs must be > 0")
    candidate = journal.validate_close_isolated_candidate(
        run_id=run_id,
        batch_id=batch_id,
        audit_reason=audit_reason,
    )
    journal.validate_run_contract(run_id=run_id, api_url=api_url, expected_day=candidate["day"])
    journal.attach_run(run_id)

    should_wait = (http_client is None) if wait_for_ready is None else wait_for_ready
    if should_wait:
        await wait_for_api_ready(
            api_url,
            timeout_secs=env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
            http_client=http_client,
        )

    if candidate["already_closed"]:
        saved_total = journal.totals()["saved"]
        existing_ds = journal.get_batch_by_action("trigger-downstream")
        if saved_total > 0 or existing_ds is not None:
            ds_ok = await ensure_downstream_once(
                journal, api_url, internal_token, run_id=run_id, timeout_secs=timeout_secs, http_client=http_client
            )
        else:
            ds_ok = False
        return {
            "status": candidate["terminal_status"],
            "already_closed": True,
            "run_id": run_id,
            "batch_id": batch_id,
            "saved": saved_total,
            "isolated_pending_batches": journal.isolated_summary()["isolated_pending_batches"],
            "downstream_triggered": ds_ok,
        }

    base_url = api_url.rstrip("/")
    headers = {INTERNAL_HEADER: internal_token}
    if http_client is not None:
        status_body, audit_body = await _fetch_audit_evidence(
            http_client,
            base_url=base_url,
            headers=headers,
            run_id=run_id,
            batch_id=batch_id,
            jobs=candidate["jobs"],
            timeout_secs=timeout_secs,
        )
    else:
        async with httpx.AsyncClient(timeout=timeout_secs) as client:
            status_body, audit_body = await _fetch_audit_evidence(
                client,
                base_url=base_url,
                headers=headers,
                run_id=run_id,
                batch_id=batch_id,
                jobs=candidate["jobs"],
                timeout_secs=timeout_secs,
            )

    terminal_status = status_body.get("status")
    if terminal_status not in ("completed", "failed"):
        raise RuntimeError(f"Cannot close isolated batch {batch_id!r}: server status is {terminal_status!r}")
    expected_inner = "success" if terminal_status == "completed" else "failed"
    validated_resp = validate_receipt_response(
        "ingest",
        status_body.get("response"),
        expected_received=len(candidate["jobs"]),
        expected_status=expected_inner,
        expected_jobs=candidate["jobs"],
    )
    items_raw = status_body.get("items")
    if items_raw is None:
        raise RuntimeError("Cannot close isolated batch without complete per-item receipt evidence")
    checked_items = validate_receipt_items_list(items_raw, candidate["jobs"], expected_response=validated_resp)
    if any(it.get("has_unknown_side_effect") is not False for it in checked_items):
        raise RuntimeError("Isolated batch still has unknown item side effects; keeping isolated")
    if terminal_status == "failed":
        mu_inner = validated_resp.get("model_usage")
        if (
            validated_resp.get("has_unknown_side_effect") is not False
            or not isinstance(mu_inner, dict)
            or mu_inner.get("usage_confirmed") is not True
        ):
            raise RuntimeError("Failed closure still has unknown side effects or unconfirmed usage")

    validate_run_audit_batch_parity(
        audit_body,
        run_id=run_id,
        batch_id=batch_id,
        terminal_status=terminal_status,
        expected_inner=expected_inner,
        jobs=candidate["jobs"],
        validated_resp=validated_resp,
        checked_items=checked_items,
    )

    committed = journal.commit_isolated_closure(
        batch_pk=candidate["batch_pk"],
        day=candidate["day"],
        run_id=run_id,
        batch_id=batch_id,
        terminal_status=terminal_status,
        response_body=validated_resp,
        closed_audit_reason=candidate["audit_reason"],
        expected_urls=candidate["item_urls"],
    )
    saved_total = journal.totals()["saved"]
    existing_ds = journal.get_batch_by_action("trigger-downstream")
    ds_triggered = (
        await ensure_downstream_once(
            journal, api_url, internal_token, run_id=run_id, timeout_secs=timeout_secs, http_client=http_client
        )
        if (saved_total > 0 or existing_ds is not None)
        else False
    )
    return {
        "status": terminal_status,
        "already_closed": False,
        "saved": int(validated_resp.get("saved", 0)),
        "downstream_triggered": ds_triggered,
        "isolated_pending_batches": journal.isolated_summary()["isolated_pending_batches"],
        **committed,
    }
