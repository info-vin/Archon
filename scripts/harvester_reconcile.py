"""Receipt-status reconciliation and bounded not_found replay for unresolved SQLite batches."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from scripts.harvester_config import DEFAULT_INGEST_TIMEOUT_SECS
from scripts.harvester_receipts import (
    fetch_run_audit,
    validate_live_post_success,
    validate_receipt_items_list,
    validate_receipt_response,
    validate_run_audit_batch_parity,
)
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal


def _validate_unresolved_batch_headers(
    journal: HarvestJournal,
    unresolved: list[dict[str, Any]],
    expected_run_id: str | None,
) -> None:
    for batch in unresolved:
        action = batch["action"]
        if action not in ("ingest", "trigger-downstream"):
            raise RuntimeError(f"POST outcome unknown; unsupported replay action {action}")
        if not batch.get("run_id") or (action == "ingest" and not batch.get("batch_id")):
            raise RuntimeError("POST outcome unknown; legacy batch without run_id/batch_id")
        if expected_run_id and batch["run_id"] != expected_run_id:
            if not (action == "trigger-downstream" and journal.is_run_finished(batch["run_id"])):
                raise RuntimeError("POST outcome unknown; unresolved batch run_id mismatch")
        payload = batch["payload"]
        if not isinstance(payload, dict) or payload.get("run_id") != batch["run_id"]:
            raise RuntimeError("POST outcome unknown; payload run_id mismatch")
        if action == "ingest" and payload.get("batch_id") != batch["batch_id"]:
            raise RuntimeError("POST outcome unknown; payload batch_id mismatch")


def _reconcile_completed_batch(
    journal: HarvestJournal,
    batch: dict[str, Any],
    body: dict[str, Any],
    expected_jobs: list[dict[str, Any]] | None,
) -> None:
    action = batch["action"]
    expected_received = len(expected_jobs) if expected_jobs is not None else None
    expected_inner = "success" if action == "ingest" else "triggered"
    validated = validate_receipt_response(
        action,
        body.get("response"),
        expected_received=expected_received,
        expected_status=expected_inner,
        expected_jobs=expected_jobs,
    )
    if action == "ingest" and body.get("items") is not None:
        assert expected_jobs is not None
        try:
            checked_items = validate_receipt_items_list(
                body.get("items"), expected_jobs, expected_response=validated
            )
        except ValueError:
            journal.mark_replay_blocked(batch["id"])
            raise
        if any(it.get("has_unknown_side_effect") is not False for it in checked_items):
            journal.mark_replay_blocked(batch["id"])
            raise RuntimeError("Batch completed with unknown item side effects; manual reconciliation required")
    journal.received(batch["id"], validated)


async def _reconcile_failed_batch(
    journal: HarvestJournal,
    batch: dict[str, Any],
    body: dict[str, Any],
    expected_jobs: list[dict[str, Any]] | None,
    *,
    allow_failed_closure: bool,
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    timeout_secs: float,
) -> dict[str, Any]:
    action = batch["action"]
    if not allow_failed_closure:
        journal.mark_replay_blocked(batch["id"])
        raise RuntimeError("Unresolved failed batch requires explicit inspection before resume-unsent")
    if action != "ingest":
        journal.mark_replay_blocked(batch["id"])
        raise RuntimeError(f"Action {action} failed; manual reconciliation required")
    assert expected_jobs is not None
    items_raw = body.get("items")
    if items_raw is None:
        journal.mark_replay_blocked(batch["id"])
        raise RuntimeError("Batch failed without complete per-item audit; manual reconciliation required")
    try:
        validated = validate_receipt_response(
            action,
            body.get("response"),
            expected_received=len(expected_jobs),
            expected_status="failed",
            expected_jobs=expected_jobs,
        )
        checked_items = validate_receipt_items_list(
            items_raw, expected_jobs, expected_response=validated
        )
    except ValueError as exc:
        journal.mark_replay_blocked(batch["id"])
        raise RuntimeError(f"Batch failed receipt validation error: {exc}") from exc
    model_usage = validated.get("model_usage")
    if (
        validated.get("has_unknown_side_effect") is not False
        or not isinstance(model_usage, dict)
        or model_usage.get("usage_confirmed") is not True
        or any(it.get("has_unknown_side_effect") is not False for it in checked_items)
    ):
        journal.mark_replay_blocked(batch["id"])
        raise RuntimeError("Batch failed with unknown side effects or charges; manual reconciliation required")
    try:
        audit_body = await fetch_run_audit(
            client,
            base_url=base_url,
            headers=headers,
            run_id=batch["run_id"],
            timeout_secs=timeout_secs,
        )
        validate_run_audit_batch_parity(
            audit_body,
            run_id=batch["run_id"],
            batch_id=batch["batch_id"],
            terminal_status="failed",
            expected_inner="failed",
            jobs=expected_jobs,
            validated_resp=validated,
            checked_items=checked_items,
        )
    except Exception:
        journal.mark_replay_blocked(batch["id"])
        raise
    journal.received_failed(batch["id"], validated)
    return validated


async def try_close_verified_failed_batch_on_503(
    journal: HarvestJournal,
    client: httpx.AsyncClient,
    *,
    api_url: str,
    internal_token: str,
    batch_pk: int,
    run_id: str,
    batch_id: str,
    expected_jobs: list[dict[str, Any]],
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
) -> dict[str, Any] | None:
    """On live ingest HTTP 503, read-only verify receipt-status + run-audit; close locally only if provably terminal failed with zero unknown side effects."""
    base_url = api_url.rstrip("/")
    headers = {INTERNAL_HEADER: internal_token}
    try:
        resp = await client.post(
            f"{base_url}/internal/leads/receipt-status",
            json={"action": "ingest", "run_id": run_id, "batch_id": batch_id, "jobs": expected_jobs},
            headers=headers,
            timeout=timeout_secs,
        )
        if resp.status_code != 200:
            journal.mark_replay_blocked(batch_pk)
            return None
        body = resp.json()
        if (
            not isinstance(body, dict)
            or body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
            or body.get("action") != "ingest"
            or body.get("run_id") != run_id
            or body.get("batch_id") != batch_id
            or body.get("status") != "failed"
        ):
            journal.mark_replay_blocked(batch_pk)
            return None
        return await _reconcile_failed_batch(
            journal,
            {"id": batch_pk, "action": "ingest", "run_id": run_id, "batch_id": batch_id},
            body,
            expected_jobs,
            allow_failed_closure=True,
            client=client,
            base_url=base_url,
            headers=headers,
            timeout_secs=timeout_secs,
        )
    except Exception:
        journal.mark_replay_blocked(batch_pk)
        return None


async def reconcile_unresolved_posts(
    journal: HarvestJournal,
    api_url: str,
    internal_token: str,
    *,
    expected_run_id: str | None = None,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    max_replay_retries: int = 1,
    allow_not_found_replay: bool = True,
    allow_failed_closure: bool = True,
) -> None:
    """Reconcile unresolved SQLite batches against /internal/leads/receipt-status before resuming."""
    unresolved = journal.unresolved_batches()
    if not unresolved:
        return
    _validate_unresolved_batch_headers(journal, unresolved, expected_run_id)

    base_url = api_url.rstrip("/")
    headers = {INTERNAL_HEADER: internal_token}

    async def _reconcile(client: httpx.AsyncClient) -> None:
        for batch in unresolved:
            action = batch["action"]
            expected_batch_id = batch["batch_id"] if action == "ingest" else DOWNSTREAM_BATCH_ID
            query_payload: dict[str, Any] = {"action": action, "run_id": batch["run_id"]}
            if action == "ingest":
                query_payload["batch_id"] = batch["batch_id"]
                query_payload["jobs"] = batch["payload"].get("jobs", [])

            resp = await client.post(
                f"{base_url}/internal/leads/receipt-status",
                json=query_payload,
                headers=headers,
                timeout=timeout_secs,
            )
            if resp.status_code == 409:
                raise RuntimeError("Receipt payload_hash mismatch; manual reconciliation required")
            if resp.status_code != 200:
                raise RuntimeError(f"POST outcome unknown; receipt-status returned HTTP {resp.status_code}")
            body = resp.json()
            if (
                not isinstance(body, dict)
                or body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
                or body.get("action") != action
                or body.get("run_id") != batch["run_id"]
                or body.get("batch_id") != expected_batch_id
            ):
                raise RuntimeError("POST outcome unknown; invalid receipt-status protocol or key")

            status = body.get("status")
            expected_jobs = batch["payload"].get("jobs", []) if action == "ingest" else None
            if status == "completed":
                _reconcile_completed_batch(journal, batch, body, expected_jobs)
            elif status == "failed":
                await _reconcile_failed_batch(
                    journal,
                    batch,
                    body,
                    expected_jobs,
                    allow_failed_closure=allow_failed_closure,
                    client=client,
                    base_url=base_url,
                    headers=headers,
                    timeout_secs=timeout_secs,
                )
            elif status == "pending":
                journal.mark_replay_blocked(batch["id"])
                raise RuntimeError("POST still pending on server; reconcile later")
            elif status == "not_found":
                if body.get("response") is not None:
                    raise RuntimeError("Contradictory not_found with non-null response")
                if action == "trigger-downstream":
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError("trigger-downstream outcome unknown (not_found); automatic replay disabled")
                if not allow_not_found_replay:
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError("POST outcome unknown (not_found); automatic replay disabled in resume-unsent")
                if batch.get("replay_blocked"):
                    raise RuntimeError("Replay blocked due to prior ambiguous or in-flight state")
                if batch["retry_count"] >= max_replay_retries:
                    raise RuntimeError("Replay retry limit exhausted")
                journal.increment_retry(batch["id"])
                target = f"{base_url}/internal/leads/{action}"
                try:
                    replay_resp = await client.post(
                        target,
                        json=batch["payload"],
                        headers=headers,
                        timeout=timeout_secs,
                    )
                    replay_resp.raise_for_status()
                    validated = validate_live_post_success(
                        action,
                        replay_resp.json(),
                        expected_jobs=expected_jobs,
                    )
                except Exception:
                    journal.mark_replay_blocked(batch["id"])
                    raise
                journal.received(batch["id"], validated)
            else:
                raise RuntimeError(f"POST outcome unknown; unrecognized status {status}")

    if http_client is not None:
        await _reconcile(http_client)
    else:
        async with httpx.AsyncClient(timeout=timeout_secs) as client:
            await _reconcile(client)
