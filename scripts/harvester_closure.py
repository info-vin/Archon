"""Verified terminal closure for isolated_pending batches against receipt-status and run-audit."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from scripts.harvester_client import wait_for_api_ready
from scripts.harvester_config import DEFAULT_HEALTH_WAIT_TIMEOUT_SECS, DEFAULT_INGEST_TIMEOUT_SECS, env_float
from scripts.harvester_isolation import ensure_downstream_once
from scripts.harvester_receipts import (
    is_valid_nonneg_usd,
    validate_receipt_items_list,
    validate_receipt_response,
)
from src.server.auth.internal_auth import INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal


def _item_sig(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item.get("item_index"),
        item.get("source_job_url"),
        item.get("item_status"),
        item.get("stage"),
        item.get("decision"),
        item.get("has_unknown_side_effect"),
        item.get("model_calls"),
        item.get("error_code"),
        item.get("lead_id"),
    )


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

    audit_resp = await client.get(
        f"{base_url}/internal/leads/run-audit/{run_id}",
        headers=headers,
        timeout=timeout_secs,
    )
    if audit_resp.status_code != 200:
        raise RuntimeError(f"Failed to verify run-audit for {run_id} (HTTP {audit_resp.status_code})")
    return s_body, audit_resp.json()


def _validate_run_audit_parity(
    audit_body: Any,
    *,
    run_id: str,
    batch_id: str,
    terminal_status: str,
    expected_inner: str,
    jobs: list[dict[str, Any]],
    validated_resp: dict[str, Any],
    checked_items: list[dict[str, Any]],
) -> None:
    if not isinstance(audit_body, dict) or audit_body.get("run_id") != run_id:
        raise RuntimeError("Invalid run-audit response payload")
    if not isinstance(audit_body.get("token_usage"), dict):
        raise RuntimeError("Invalid run-audit payload: missing token_usage summary")
    audit_receipts = audit_body.get("receipts")
    if not isinstance(audit_receipts, list):
        raise RuntimeError("Invalid run-audit payload: receipts list is required")
    matched = [
        r for r in audit_receipts
        if isinstance(r, dict)
        and r.get("run_id") == run_id
        and r.get("batch_id") == batch_id
        and r.get("action") == "ingest"
    ]
    if len(matched) != 1:
        raise RuntimeError(f"Run-audit missing unique ingest receipt for {run_id}/{batch_id}")
    audit_rec = matched[0]
    if audit_rec.get("status") != terminal_status:
        raise RuntimeError(
            f"Run-audit receipt status {audit_rec.get('status')!r} mismatches receipt-status {terminal_status!r}"
        )
    audit_rec_resp = validate_receipt_response(
        "ingest",
        audit_rec.get("response"),
        expected_received=len(jobs),
        expected_status=expected_inner,
        expected_jobs=jobs,
    )
    if audit_rec_resp != validated_resp:
        raise RuntimeError("Run-audit receipt response contradicts receipt-status response")
    if (
        audit_rec.get("usage_confirmed") is not True
        or not isinstance(audit_rec.get("unconfirmed_reasons"), list)
        or len(audit_rec["unconfirmed_reasons"]) > 0
        or not is_valid_nonneg_usd(audit_rec.get("cost_usd"))
    ):
        raise RuntimeError(
            f"Run-audit per-batch usage not confirmed for {run_id}/{batch_id}: "
            f"reasons={audit_rec.get('unconfirmed_reasons')!r}"
        )
    audit_items = audit_body.get("items")
    if not isinstance(audit_items, list):
        raise RuntimeError("Invalid run-audit payload: items list is required")
    batch_audit_items = [
        it for it in audit_items
        if isinstance(it, dict)
        and it.get("batch_id") == batch_id
        and it.get("run_id", run_id) == run_id
        and it.get("action", "ingest") == "ingest"
    ]
    checked_audit_items = validate_receipt_items_list(
        batch_audit_items, jobs, expected_response=validated_resp
    )
    if any(it.get("has_unknown_side_effect") is not False for it in checked_audit_items):
        raise RuntimeError("Run-audit items report unknown side effects; keeping isolated")
    if sorted(_item_sig(it) for it in checked_items) != sorted(_item_sig(it) for it in checked_audit_items):
        raise RuntimeError("Run-audit items contradict receipt-status items; keeping isolated")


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

    _validate_run_audit_parity(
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
