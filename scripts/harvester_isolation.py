"""Explicit pending-batch isolation, downstream once-guard, and safe unsent resume."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import httpx

from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS
from scripts.harvester_cli import build_journal_completion_result
from scripts.harvester_client import push_leads_to_archon, verify_receipt_protocol, wait_for_api_ready
from scripts.harvester_config import (
    DEFAULT_HEALTH_WAIT_TIMEOUT_SECS,
    DEFAULT_INGEST_TIMEOUT_SECS,
    MAX_INGEST_BATCH_SIZE,
    env_float,
)
from scripts.harvester_receipts import validate_live_post_success
from scripts.harvester_reconcile import reconcile_unresolved_posts
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal

logger = logging.getLogger("grok_vm_lead_harvester")


async def verify_batch_pending_on_server(
    api_url: str,
    internal_token: str,
    *,
    run_id: str,
    batch_id: str,
    jobs: list[dict[str, Any]],
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Confirm via /internal/leads/receipt-status that the target ingest batch is still pending with NULL response."""
    endpoint = f"{api_url.rstrip('/')}/internal/leads/receipt-status"
    headers = {INTERNAL_HEADER: internal_token}
    payload = {"action": "ingest", "run_id": run_id, "batch_id": batch_id, "jobs": jobs}

    async def _check(client: httpx.AsyncClient) -> dict[str, Any]:
        resp = await client.post(endpoint, json=payload, headers=headers, timeout=timeout_secs)
        if resp.status_code == 409:
            raise RuntimeError("Receipt payload_hash mismatch on server; cannot isolate pending batch")
        if resp.status_code != 200:
            raise RuntimeError(f"Failed to verify pending receipt-status (HTTP {resp.status_code})")
        body = resp.json()
        if (
            not isinstance(body, dict)
            or body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
            or body.get("action") != "ingest"
            or body.get("run_id") != run_id
            or body.get("batch_id") != batch_id
        ):
            raise RuntimeError("Invalid receipt-status protocol or key while verifying pending batch")
        if body.get("status") != "pending" or body.get("response") is not None:
            raise RuntimeError(
                f"Expected server status='pending' with response=None before isolation, "
                f"got status={body.get('status')!r} response_present={body.get('response') is not None}"
            )
        return body

    if http_client is not None:
        return await _check(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _check(client)


async def isolate_pending_batch(
    journal: HarvestJournal,
    api_url: str,
    internal_token: str,
    *,
    run_id: str,
    batch_id: str,
    audit_reason: str,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Manually audit and atomically isolate a verified server-pending ingest batch in SQLite only."""
    candidate = journal.validate_isolation_candidate(
        run_id=run_id,
        batch_id=batch_id,
        audit_reason=audit_reason,
    )
    journal.validate_run_contract(
        run_id=run_id,
        api_url=api_url,
        expected_day=candidate["day"],
    )
    await verify_batch_pending_on_server(
        api_url,
        internal_token,
        run_id=run_id,
        batch_id=batch_id,
        jobs=candidate["jobs"],
        timeout_secs=timeout_secs,
        http_client=http_client,
    )
    committed = journal.commit_isolation(
        batch_pk=candidate["batch_pk"],
        day=candidate["day"],
        run_id=run_id,
        batch_id=batch_id,
        audit_reason=candidate["audit_reason"],
        expected_urls=candidate["item_urls"],
    )
    logger.warning(
        "Isolated pending batch in SQLite (cloud response kept NULL, usage unconfirmed): "
        "run_id=%s batch_id=%s items=%d reason=%s",
        run_id,
        batch_id,
        committed["isolated_items"],
        committed["isolation_reason"],
    )
    return {
        "status": ISOLATED_PENDING_STATUS,
        "response": None,
        "usage_confirmed": False,
        **committed,
    }


async def ensure_downstream_once(
    journal: HarvestJournal,
    api_url: str,
    internal_token: str,
    *,
    run_id: str,
    timeout_secs: float,
    http_client: httpx.AsyncClient | None = None,
) -> bool:
    """Persist-before-POST trigger-downstream guard: on prior 503/drop, recover completed via receipt-status only."""
    existing_ds = journal.get_batch_by_action("trigger-downstream")
    if existing_ds is not None and existing_ds["response"] is not None:
        if existing_ds.get("terminal_status") == "failed":
            raise RuntimeError("Existing failed trigger-downstream batch prohibits completion")
        return journal.acknowledged("trigger-downstream")

    base_url = api_url.rstrip("/")
    headers = {INTERNAL_HEADER: internal_token}

    async def _check_status(client: httpx.AsyncClient) -> tuple[str, dict[str, Any]]:
        status_resp = await client.post(
            f"{base_url}/internal/leads/receipt-status",
            json={"action": "trigger-downstream", "run_id": run_id},
            headers=headers,
            timeout=timeout_secs,
        )
        if status_resp.status_code != 200:
            raise RuntimeError(f"Failed to check trigger-downstream receipt-status (HTTP {status_resp.status_code})")
        ds_status = status_resp.json()
        if (
            not isinstance(ds_status, dict)
            or ds_status.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
            or ds_status.get("action") != "trigger-downstream"
            or ds_status.get("run_id") != run_id
            or ds_status.get("batch_id") != DOWNSTREAM_BATCH_ID
        ):
            raise RuntimeError("Invalid trigger-downstream receipt-status response")
        return str(ds_status.get("status") or ""), ds_status

    async def _check_and_trigger(client: httpx.AsyncClient) -> bool:
        state, ds_status = await _check_status(client)
        if existing_ds is not None:
            if state == "completed":
                validated = validate_live_post_success("trigger-downstream", ds_status.get("response"))
                journal.received(existing_ds["id"], validated)
                return True
            journal.mark_replay_blocked(existing_ds["id"])
            raise RuntimeError(f"Unresolved trigger-downstream batch remains blocked (server status={state!r})")

        if state == "completed":
            validated = validate_live_post_success("trigger-downstream", ds_status.get("response"))
            journal.record_downstream_receipt({"run_id": run_id}, validated)
            return True
        if state != "not_found" or ds_status.get("response") is not None:
            raise RuntimeError(f"Existing downstream state {state!r} prohibits duplicate trigger")

        ds_payload = {"run_id": run_id}
        ds_batch_pk = journal.sending(ds_payload, "trigger-downstream")
        try:
            post_resp = await client.post(
                f"{base_url}/internal/leads/trigger-downstream",
                json=ds_payload,
                headers=headers,
                timeout=timeout_secs,
            )
            post_resp.raise_for_status()
            validated = validate_live_post_success("trigger-downstream", post_resp.json())
        except Exception:
            journal.mark_replay_blocked(ds_batch_pk)
            raise
        journal.received(ds_batch_pk, validated)
        return True

    if http_client is not None:
        return await _check_and_trigger(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _check_and_trigger(client)


async def resume_unsent_for_run(
    journal: HarvestJournal,
    api_url: str,
    internal_token: str,
    *,
    run_id: str,
    batch_size: int | None = None,
    ingest_timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    wait_for_ready: bool | None = None,
) -> dict[str, Any]:
    """Safely send remaining unsent SQLite items for an isolated run without crawling, replay, or mark-closed."""
    if batch_size is not None and (batch_size < 1 or batch_size > MAX_INGEST_BATCH_SIZE):
        raise ValueError(f"batch_size must be between 1 and {MAX_INGEST_BATCH_SIZE}")
    if ingest_timeout_secs <= 0:
        raise ValueError("ingest_timeout_secs must be > 0")

    contract = journal.validate_run_contract(run_id=run_id, api_url=api_url, batch_size=batch_size)
    eff_batch_size = contract["batch_size"]
    journal.attach_run(run_id)

    iso_batches = journal.verify_isolated_batches(run_id=run_id, day=journal.day)
    unresolved = journal.unresolved_batches()
    has_closed_failed = journal.failure_summary()["failed_batches"] > 0
    if not iso_batches and not unresolved and not has_closed_failed:
        raise RuntimeError(f"Run {run_id!r} has no explicitly isolated pending batch; refusing resume-unsent")

    should_wait = (http_client is None) if wait_for_ready is None else wait_for_ready
    if should_wait:
        await wait_for_api_ready(
            api_url,
            timeout_secs=env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
            http_client=http_client,
        )

    if unresolved:
        try:
            await reconcile_unresolved_posts(
                journal,
                api_url,
                internal_token,
                expected_run_id=run_id,
                timeout_secs=ingest_timeout_secs,
                http_client=http_client,
                allow_not_found_replay=False,
                allow_failed_closure=not iso_batches,
            )
        except RuntimeError as exc:
            if not iso_batches and "pending on server" in str(exc):
                raise RuntimeError(
                    f"Run {run_id!r} has no explicitly isolated pending batch ({exc}); refusing resume-unsent"
                ) from exc
            raise
    else:
        await verify_receipt_protocol(api_url, internal_token, http_client=http_client)

    unsent_jobs = journal.validate_unsent_items(day=journal.day, run_id=run_id)
    ingest_complete = False
    try:
        if unsent_jobs:
            await push_leads_to_archon(
                jobs=unsent_jobs,
                api_url=api_url,
                internal_token=internal_token,
                batch_size=eff_batch_size,
                timeout_secs=ingest_timeout_secs,
                http_client=http_client,
                journal=journal,
                auto_replay=True,
            )
        ingest_complete = True
    finally:
        saved = journal.totals()["saved"]
        if saved > 0 and not journal.has_any_batch("trigger-downstream"):
            try:
                await ensure_downstream_once(
                    journal,
                    api_url,
                    internal_token,
                    run_id=run_id,
                    timeout_secs=ingest_timeout_secs,
                    http_client=http_client,
                )
            except Exception as exc:
                if not ingest_complete:
                    logger.warning("Downstream trigger failed after partial resume error: %s", exc)
                else:
                    raise

    failure = journal.failure_summary()
    isolated = journal.isolated_summary()
    has_unfinished_pages = journal.has_unfinished_pages(day=journal.day)
    remaining_unsent = len(journal.jobs(unsent=True))
    already_done = len(unsent_jobs) == 0 and contract["finished"]

    if has_unfinished_pages or remaining_unsent > 0:
        logger.warning(
            "Keeping run unfinished (runs.finished=0): has_unfinished_pages=%s remaining_unsent=%d run_id=%s",
            has_unfinished_pages,
            remaining_unsent,
            run_id,
        )
        return build_journal_completion_result(
            journal,
            harvested=len(unsent_jobs),
            liveness_result=None,
            already_completed=False,
            mark_closed_skipped=True,
            unfinished_pages=has_unfinished_pages,
        )

    journal.finish(failed_count=failure["failed"], isolated_count=isolated["isolated_pending_items"])
    return build_journal_completion_result(
        journal,
        harvested=len(unsent_jobs),
        liveness_result=None,
        already_completed=already_done,
        mark_closed_skipped=True,
    )
