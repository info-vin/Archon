"""HTTP client transport, readiness polling, ingest push, and downstream trigger for the 104 harvester."""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from typing import TYPE_CHECKING, Any

import httpx

from scripts.harvester_config import (
    DEFAULT_HEALTH_BASE_DELAY_SECS,
    DEFAULT_HEALTH_MAX_DELAY_SECS,
    DEFAULT_HEALTH_WAIT_TIMEOUT_SECS,
    DEFAULT_INGEST_BATCH_SIZE,
    DEFAULT_INGEST_RETRY_DELAYS,
    DEFAULT_INGEST_TIMEOUT_SECS,
    TRANSIENT_HTTP_STATUSES,
)
from scripts.harvester_receipts import validate_live_post_success
from scripts.harvester_reconcile import try_close_verified_failed_batch_on_503
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal
    from src.server.services.crawling.clients.job104_client import JobData

logger = logging.getLogger("grok_vm_lead_harvester")


class ReceiptProbeError(RuntimeError):
    """Base fail-fast error raised when /internal/leads/receipt-status protocol probe fails."""


class ReceiptProbeUnavailableError(ReceiptProbeError):
    """Raised when the receipt store or backend returns 503/5xx during the protocol probe."""


class ReceiptProbeAuthError(ReceiptProbeError):
    """Raised when internal token authentication/permission fails (401/403) during the probe."""


class ReceiptProbeRateLimitError(ReceiptProbeError):
    """Raised when the receipt protocol probe is rate-limited (HTTP 429)."""


class ReceiptProbeProtocolError(ReceiptProbeError):
    """Raised when the backend lacks or violates the lead-receipts-v1 protocol contract."""


def _is_retryable_http_error(exc: Exception) -> bool:
    """Return True for transient gateway errors (502/503/504) or connection drops."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in TRANSIENT_HTTP_STATUSES
    return isinstance(exc, (httpx.ConnectError, httpx.RemoteProtocolError))


async def _post_with_transient_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    json_payload: dict[str, Any] | None = None,
    retry_delays: tuple[float, ...] = DEFAULT_INGEST_RETRY_DELAYS,
    label: str = "request",
) -> httpx.Response:
    """POST with bounded backoff retries on transient 502/503/504 or connection drops."""
    total_attempts = 1 + len(retry_delays)
    for attempt in range(1, total_attempts + 1):
        try:
            response = await client.post(url, json=json_payload, headers=headers)
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            if attempt >= total_attempts or not _is_retryable_http_error(exc):
                raise
            delay = retry_delays[attempt - 1]
            logger.warning(
                "Transient failure on %s (attempt %d/%d): %s; retrying in %.1fs",
                label,
                attempt,
                total_attempts,
                exc,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)
    raise RuntimeError(f"Exhausted retries for {label}")


def _assert_stateless_http200_not_failed(body: Any) -> None:
    if isinstance(body, dict) and (
        body.get("status") == "failed"
        or body.get("has_unknown_side_effect") is True
        or (body.get("failed") not in (None, 0))
        or body.get("error")
        or body.get("error_code")
    ):
        raise ValueError("Stateless HTTP 200 response reported failed or contradictory error payload")


async def push_leads_to_archon(
    jobs: list[JobData],
    api_url: str,
    internal_token: str,
    *,
    batch_size: int = DEFAULT_INGEST_BATCH_SIZE,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    retry_delays: tuple[float, ...] = DEFAULT_INGEST_RETRY_DELAYS,
    progress: dict[str, int] | None = None,
    journal: HarvestJournal | None = None,
    auto_replay: bool = False,
) -> dict[str, int]:
    """Push harvested JobData batches to Archon POST /internal/leads/ingest."""
    if not jobs:
        return {"received": 0, "saved": 0}

    endpoint = f"{api_url.rstrip('/')}/internal/leads/ingest"
    headers = {INTERNAL_HEADER: internal_token}
    total_received = 0
    total_saved = 0
    total_batches = (len(jobs) + batch_size - 1) // batch_size

    async def _send_batches(client: httpx.AsyncClient) -> None:
        nonlocal total_received, total_saved
        for batch_num, idx in enumerate(range(0, len(jobs), batch_size), start=1):
            batch = jobs[idx : idx + batch_size]
            payload: dict[str, Any] = {
                "jobs": [job.model_dump(mode="json") for job in batch]
            }
            if journal and auto_replay:
                payload["run_id"] = journal.run_id
                payload["batch_id"] = str(uuid.uuid4())
            batch_id = journal.sending(payload) if journal else None
            try:
                response = await _post_with_transient_retry(
                    client,
                    endpoint,
                    headers=headers,
                    json_payload=payload,
                    retry_delays=() if journal else retry_delays,
                    label=f"ingest batch {batch_num}/{total_batches}",
                )
            except httpx.HTTPError as exc:
                if (
                    journal
                    and auto_replay
                    and batch_id is not None
                    and isinstance(exc, httpx.HTTPStatusError)
                ):
                    if exc.response.status_code == 503 and payload.get("run_id") and payload.get("batch_id"):
                        verified_failed = await try_close_verified_failed_batch_on_503(
                            journal,
                            client,
                            api_url=api_url,
                            internal_token=internal_token,
                            batch_pk=batch_id,
                            run_id=str(payload["run_id"]),
                            batch_id=str(payload["batch_id"]),
                            expected_jobs=payload["jobs"],
                            timeout_secs=timeout_secs,
                        )
                        if verified_failed is not None:
                            received = int(verified_failed.get("received", len(batch)))
                            saved = int(verified_failed.get("saved", 0))
                            total_received += received
                            total_saved += saved
                            if progress is not None:
                                progress["received"], progress["saved"] = total_received, total_saved
                            logger.warning(
                                "Ingest batch %d/%d verified terminal failed (%s, saved=%d, failed=%d); continuing remaining batches.",
                                batch_num, total_batches, verified_failed.get("error_code"), saved, int(verified_failed.get("failed", 0)),
                            )
                            continue
                    if exc.response.status_code == 409 or 500 <= exc.response.status_code < 600:
                        journal.mark_replay_blocked(batch_id)
                logger.error("Ingest batch %d/%d failed (%d jobs, timeout=%.1fs): %s", batch_num, total_batches, len(batch), timeout_secs, exc)
                raise
            body = response.json()
            if journal:
                body = validate_live_post_success("ingest", body, expected_jobs=[j.model_dump(mode="json") for j in batch])
                journal.received(batch_id, body)
            else:
                _assert_stateless_http200_not_failed(body)
            received = int(body.get("received", len(batch)))
            saved = int(body.get("saved", 0))
            total_received += received
            total_saved += saved
            if progress is not None:
                progress["received"] = total_received
                progress["saved"] = total_saved
            logger.info(
                "Ingest batch %d/%d ok: received=%d saved=%d",
                batch_num,
                total_batches,
                received,
                saved,
            )

    if http_client is not None:
        await _send_batches(http_client)
    else:
        async with httpx.AsyncClient(timeout=timeout_secs) as client:
            await _send_batches(client)

    return {"received": total_received, "saved": total_saved}


async def trigger_lead_downstream(
    api_url: str,
    internal_token: str,
    *,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    retry_delays: tuple[float, ...] = DEFAULT_INGEST_RETRY_DELAYS,
    journal: HarvestJournal | None = None,
    auto_replay: bool = False,
) -> bool:
    """Trigger Archon event-driven Alice sales radar and Bob market report once after ingest."""
    if journal and journal.has_any_batch("trigger-downstream"):
        raise RuntimeError("trigger-downstream batch already exists in journal; refusing duplicate trigger")
    endpoint = f"{api_url.rstrip('/')}/internal/leads/trigger-downstream"
    headers = {INTERNAL_HEADER: internal_token}

    async def _trigger(client: httpx.AsyncClient) -> bool:
        ds_payload: dict[str, Any] = {"run_id": journal.run_id} if (journal and auto_replay) else {}
        batch = journal.sending(ds_payload, "trigger-downstream") if journal else None
        try:
            response = await _post_with_transient_retry(
                client,
                endpoint,
                headers=headers,
                json_payload=ds_payload if ds_payload else None,
                retry_delays=() if journal else retry_delays,
                label="trigger-downstream",
            )
            ds_body = response.json()
            if journal:
                validated_ds = validate_live_post_success("trigger-downstream", ds_body)
                journal.received(batch, validated_ds)
            else:
                _assert_stateless_http200_not_failed(ds_body)
            logger.info("Triggered downstream sales radar & market report.")
            return True
        except httpx.HTTPError as exc:
            if (
                journal
                and auto_replay
                and batch is not None
                and isinstance(exc, httpx.HTTPStatusError)
                and (exc.response.status_code == 409 or 500 <= exc.response.status_code < 600)
            ):
                journal.mark_replay_blocked(batch)
            if journal:
                raise
            logger.warning("Failed to trigger downstream jobs: %s", exc)
            return False

    if http_client is not None:
        return await _trigger(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _trigger(client)


async def wait_for_api_ready(
    api_url: str,
    *,
    timeout_secs: float = DEFAULT_HEALTH_WAIT_TIMEOUT_SECS,
    base_delay_secs: float = DEFAULT_HEALTH_BASE_DELAY_SECS,
    max_delay_secs: float = DEFAULT_HEALTH_MAX_DELAY_SECS,
    http_client: httpx.AsyncClient | None = None,
) -> bool:
    """Poll GET /health with exponential backoff and jitter until the backend reports ready."""
    health_url = f"{api_url.rstrip('/')}/health"
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_secs
    attempt = 0

    async def _poll(client: httpx.AsyncClient) -> bool:
        nonlocal attempt
        while True:
            attempt += 1
            reason = "unhealthy"
            try:
                resp = await client.get(health_url, timeout=10.0)
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, dict) and (
                        payload.get("ready") is True
                        or ("ready" not in payload and payload.get("status") == "healthy")
                    ):
                        logger.info("Backend ready after %d check(s): %s", attempt, health_url)
                        return True
                    reason = f"200 not ready ({payload.get('status') if isinstance(payload, dict) else 'invalid'})"
                else:
                    reason = f"HTTP {resp.status_code}"
            except (httpx.HTTPError, ValueError) as exc:
                reason = f"{type(exc).__name__}: {exc}"

            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(
                    f"Backend not ready at {health_url} after {timeout_secs:.0f}s ({attempt} attempts; last={reason})"
                )

            capped = min(max_delay_secs, base_delay_secs * (2 ** min(attempt - 1, 20)))
            delay = min(remaining, random.uniform(min(base_delay_secs, capped), capped))
            logger.info(
                "Waiting for backend readiness (%s, attempt %d); retrying in %.1fs",
                reason,
                attempt,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)

    if http_client is not None:
        return await _poll(http_client)
    async with httpx.AsyncClient(timeout=10.0) as client:
        return await _poll(client)


async def verify_receipt_protocol(
    api_url: str,
    internal_token: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Verify that the backend supports lead-receipts-v1 before the first formal send."""
    endpoint = f"{api_url.rstrip('/')}/internal/leads/receipt-status"
    headers = {INTERNAL_HEADER: internal_token}
    probe = {"action": "trigger-downstream", "run_id": "protocol-probe"}

    async def _probe(client: httpx.AsyncClient) -> None:
        resp = await client.post(endpoint, json=probe, headers=headers)
        if resp.status_code in (401, 403):
            raise ReceiptProbeAuthError(
                f"Receipt protocol probe authentication/permission failed (HTTP {resp.status_code})"
            )
        if resp.status_code == 429:
            raise ReceiptProbeRateLimitError(
                "Receipt protocol probe rate-limited by backend (HTTP 429)"
            )
        if resp.status_code == 503 or 500 <= resp.status_code < 600:
            raise ReceiptProbeUnavailableError(
                f"Receipt store or backend unavailable during protocol probe (HTTP {resp.status_code})"
            )
        if resp.status_code != 200:
            raise ReceiptProbeProtocolError(
                f"Backend does not support {RECEIPT_PROTOCOL_VERSION} protocol (HTTP {resp.status_code})"
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise ReceiptProbeProtocolError(
                f"Backend does not support {RECEIPT_PROTOCOL_VERSION} protocol (invalid JSON)"
            ) from exc
        if (
            not isinstance(body, dict)
            or body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
            or body.get("action") != "trigger-downstream"
            or body.get("run_id") != "protocol-probe"
            or body.get("batch_id") != DOWNSTREAM_BATCH_ID
            or body.get("status") != "not_found"
            or body.get("response") is not None
        ):
            raise ReceiptProbeProtocolError(f"Backend does not support {RECEIPT_PROTOCOL_VERSION} protocol")

    if http_client is not None:
        await _probe(http_client)
    else:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await _probe(client)
