#!/usr/bin/env python3
"""Edge-sensor harvester for 104 Job Board leads (Grok VM / Raspberry Pi).

Reuses Job104Crawler (chrome120 TLS fingerprint) and pushes structured JobData
batches to Archon's authenticated ``POST /internal/leads/ingest`` endpoint.
Defaults are read directly from ``CrawlerJobConfig`` (SSOT) or env vars.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal
from scripts.harvest_journal import ISOLATED_PENDING_STATUS  # noqa: E402
from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, INTERNAL_HEADER, RECEIPT_PROTOCOL_VERSION, TERMINAL_RECEIPT_ITEM_STATUSES  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler, JobData  # noqa: E402

logger = logging.getLogger("grok_vm_lead_harvester")

MAX_INGEST_BATCH_SIZE = 100
DEFAULT_INGEST_BATCH_SIZE = 10
DEFAULT_INGEST_TIMEOUT_SECS = 180.0
DEFAULT_HEALTH_WAIT_TIMEOUT_SECS = 1800.0
DEFAULT_HEALTH_BASE_DELAY_SECS = 5.0
DEFAULT_HEALTH_MAX_DELAY_SECS = 60.0
TRANSIENT_HTTP_STATUSES = frozenset({502, 503, 504})
DEFAULT_INGEST_RETRY_DELAYS = (15.0, 30.0, 45.0)
EXIT_COMPLETED_WITH_FAILURES = 4
EXIT_COMPLETED_WITH_PENDING_AUDIT = 5
EXIT_COMPLETED_WITH_FAILURES_AND_PENDING_AUDIT = 6
EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT = 7


def _load_api_credentials() -> tuple[str, str]:
    api_url = (os.getenv("ARCHON_API_URL") or "").strip()
    internal_token = (os.getenv("ARCHON_INTERNAL_TOKEN") or "").strip()
    if not api_url or not internal_token:
        raise RuntimeError("ARCHON_API_URL and ARCHON_INTERNAL_TOKEN must be set.")
    return api_url, internal_token


def _resolve_journal_path(journal_arg: str | None) -> Path:
    if journal_arg and journal_arg.strip():
        return Path(journal_arg.strip())
    state_dir = (os.getenv("HARVESTER_STATE_DIR") or "").strip()
    if not state_dir:
        raise RuntimeError("Provide --journal or set HARVESTER_STATE_DIR.")
    return Path(state_dir) / "harvest.sqlite3"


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


@dataclass(frozen=True)
class HarvesterConfig:
    """Validated runtime configuration for the stateless 104 edge harvester."""

    api_url: str
    internal_token: str
    keywords: list[str]
    area_codes: str
    limit: int
    max_pages: int
    max_total: int
    batch_size: int
    ingest_timeout_secs: float
    delay_min: float
    delay_max: float
    dry_run: bool
    log_file: str | None = None
    auto_replay: bool = False


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    return float(raw) if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    raise ValueError(f"{name} must be a boolean (true/false/1/0), got {raw!r}")


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    return int(raw) if raw else default


def load_harvester_config(
    *,
    dry_run: bool = False,
    keywords_arg: str | None = None,
    area_codes_arg: str | None = None,
    limit: int | None = None,
    max_pages: int | None = None,
    max_total: int | None = None,
    batch_size: int | None = None,
    ingest_timeout_secs: float | None = None,
    delay_min: float | None = None,
    delay_max: float | None = None,
    log_file: str | None = None,
) -> HarvesterConfig:
    """Load and validate harvester settings from CLI args, env vars, and CrawlerJobConfig SSOT."""
    ssot = CrawlerJobConfig()
    api_url = (os.getenv("ARCHON_API_URL") or "").strip()
    internal_token = (os.getenv("ARCHON_INTERNAL_TOKEN") or "").strip()

    if not dry_run and (not api_url or not internal_token):
        raise RuntimeError(
            "ARCHON_API_URL and ARCHON_INTERNAL_TOKEN must be set unless --dry-run is enabled."
        )

    raw_keywords = (
        keywords_arg
        if keywords_arg is not None
        else (os.getenv("GROK_HARVESTER_KEYWORDS") or os.getenv("CRAWLER_JOB_KEYWORDS") or "")
    )
    keywords = [kw.strip() for kw in raw_keywords.split(",") if kw.strip()]
    if not keywords:
        raise RuntimeError(
            "No keywords provided via --keywords, GROK_HARVESTER_KEYWORDS, or CRAWLER_JOB_KEYWORDS."
        )

    eff_batch_size = (
        batch_size if batch_size is not None else _env_int("HARVESTER_BATCH_SIZE", DEFAULT_INGEST_BATCH_SIZE)
    )
    if eff_batch_size < 1 or eff_batch_size > MAX_INGEST_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_INGEST_BATCH_SIZE}")

    eff_limit = limit if limit is not None else _env_int("HARVESTER_LIMIT", ssot.crawler_job_limit)
    eff_max_pages = max_pages if max_pages is not None else _env_int("HARVESTER_MAX_PAGES", ssot.crawler_max_pages)
    eff_ingest_timeout = (
        ingest_timeout_secs
        if ingest_timeout_secs is not None
        else _env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
    )
    if eff_ingest_timeout <= 0:
        raise ValueError("ingest_timeout_secs must be > 0")

    area_codes = (
        area_codes_arg
        if area_codes_arg is not None
        else (os.getenv("CRAWLER_104_AREA_CODES") or ssot.crawler_104_area_codes)
    ).strip()
    eff_delay_min = (
        delay_min if delay_min is not None else _env_float("CRAWLER_WAF_DELAY_MIN", ssot.crawler_waf_delay_min)
    )
    eff_delay_max = (
        delay_max if delay_max is not None else _env_float("CRAWLER_WAF_DELAY_MAX", ssot.crawler_waf_delay_max)
    )
    if eff_delay_min < 0 or eff_delay_max < eff_delay_min:
        raise ValueError("delay_min must be >= 0 and delay_max must be >= delay_min")

    derived_max_total = len(keywords) * max(1, eff_limit) * max(1, eff_max_pages)
    eff_max_total = max_total if max_total is not None else _env_int("HARVESTER_MAX_TOTAL_JOBS", derived_max_total)

    return HarvesterConfig(
        api_url=api_url,
        internal_token=internal_token,
        keywords=keywords,
        area_codes=area_codes,
        limit=max(1, eff_limit),
        max_pages=max(1, eff_max_pages),
        max_total=max(1, eff_max_total),
        batch_size=eff_batch_size,
        ingest_timeout_secs=eff_ingest_timeout,
        delay_min=eff_delay_min,
        delay_max=eff_delay_max,
        dry_run=dry_run,
        log_file=log_file,
        auto_replay=_env_bool("HARVESTER_AUTO_REPLAY", False),
    )


def make_remote_skip_urls_fn(
    api_url: str,
    internal_token: str,
    *,
    timeout_secs: float = 30.0,
    strict: bool = False,
) -> Callable[[list[str]], set[str]]:
    """Build a sync skip_urls_fn that asks Archon which candidate URLs already exist in leads."""
    endpoint = f"{api_url.rstrip('/')}/internal/leads/existing-urls"
    headers = {INTERNAL_HEADER: internal_token}

    def _lookup(urls: list[str]) -> set[str]:
        if not urls:
            return set()
        try:
            with httpx.Client(timeout=timeout_secs) as client:
                if strict and len(urls) > 200:
                    raise ValueError("Lookup exceeds existing-urls capacity")
                resp = client.post(endpoint, json={"urls": urls[:200]}, headers=headers)
                resp.raise_for_status()
                body = resp.json()
                existing = body.get("existing_urls")
                if strict and (not isinstance(existing, list) or not all(isinstance(u,str) and u in urls for u in existing)):
                    raise ValueError("Invalid existing-urls response")
                return {str(u) for u in (existing or []) if u}
        except httpx.HTTPError as exc:
            if strict:
                raise
            logger.warning("Remote existing-urls lookup failed (continuing without pre-skip): %s", exc)
            return set()

    return _lookup


async def harvest_jobs(
    keywords: list[str],
    limit: int,
    max_pages: int,
    crawler: Job104Crawler | None = None,
    *,
    area_codes: str = "",
    max_total: int | None = None,
    delay_min: float = 0.0,
    delay_max: float = 0.0,
    skip_urls_fn: Callable[[list[str]], set[str]] | None = None,
    journal: HarvestJournal | None = None,
) -> list[JobData]:
    """Crawl 104 jobs round-robin by page with dedup, per-page error isolation, and WAF block stop."""
    client_crawler = crawler or Job104Crawler(area_codes=area_codes, skip_urls_fn=skip_urls_fn)
    collected = journal.jobs() if journal else []
    day_isolated_count = journal.isolated_item_count(day=journal.day) if journal else 0
    seen_keys = {job.url for job in collected} | (journal.isolated_urls() if journal else set())
    first_request = True

    session_ctx = (
        client_crawler.create_session(proxy_url=os.getenv("CRAWLER_PROXY_URL"), use_db_settings=False)
        if isinstance(client_crawler, Job104Crawler)
        else client_crawler.create_session()
    )
    with session_ctx as session:
        for page in range(1, max_pages + 1):
            for keyword in keywords:
                if max_total is not None and (len(collected) + day_isolated_count) >= max_total:
                    return collected
                options = {}
                if journal:
                    if journal.page(keyword, page):
                        continue
                    options = {
                        "load_listing": journal.listing,
                        "on_detail": journal.save,
                        "remaining": max(0, max_total - (len(collected) + day_isolated_count)) if max_total is not None else None,
                    }
                if not first_request and delay_max > 0:
                    await asyncio.sleep(random.uniform(delay_min, delay_max))
                first_request = False

                try:
                    jobs = await client_crawler.search_jobs(
                        keyword, limit=limit, client=session, page=page, area_codes=area_codes or None, **options
                    )
                    if journal:
                        journal.mark()
                except CrawlerBlockedException:
                    if journal:
                        journal.mark("blocked")
                    raise
                except Exception as exc:
                    if journal:
                        journal.mark(type(exc).__name__)
                        raise
                    logger.warning("Error harvesting keyword='%s' page=%d (skipping page): %s", keyword, page, exc)
                    continue
                if not jobs:
                    continue
                for job in jobs:
                    if not job.keyword:
                        job.keyword = keyword
                    dedup_key = job.url or f"{job.company}:{job.title}"
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    collected.append(job)
                    if max_total is not None and (len(collected) + day_isolated_count) >= max_total:
                        return collected

    return collected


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
                import uuid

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
                    and (exc.response.status_code == 409 or 500 <= exc.response.status_code < 600)
                ):
                    journal.mark_replay_blocked(batch_id)
                logger.error(
                    "Ingest batch %d/%d failed (%d jobs, timeout=%.1fs): %s",
                    batch_num,
                    total_batches,
                    len(batch),
                    timeout_secs,
                    exc,
                )
                raise
            body = response.json()
            if journal:
                body = _validate_live_post_success("ingest", body, expected_jobs=[j.model_dump(mode="json") for j in batch])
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


async def sync_closed_qualified_leads(
    api_url: str,
    internal_token: str,
    *,
    crawler: Job104Crawler | None = None,
    timeout_secs: float = DEFAULT_INGEST_TIMEOUT_SECS,
    http_client: httpx.AsyncClient | None = None,
    journal: HarvestJournal | None = None,
    delay_min: float = 1.5,
    delay_max: float = 3.0,
) -> dict[str, int]:
    """Check qualified 104 URLs from Archon and archive only those explicitly returning switch=='off'."""
    base_url = api_url.rstrip("/")
    headers = {INTERNAL_HEADER: internal_token}
    active_crawler = crawler or Job104Crawler()

    async def _run(client: httpx.AsyncClient) -> dict[str, int]:
        resp = await client.get(f"{base_url}/internal/leads/active-urls", headers=headers)
        resp.raise_for_status()
        urls = [str(u).strip() for u in (resp.json().get("urls") or []) if u]
        if not urls:
            return {"checked": 0, "closed": 0, "archived": 0}

        closed_urls: list[str] = []
        with active_crawler.create_session(use_db_settings=False) as session:
            for idx, url in enumerate(urls):
                if idx > 0 and delay_max > 0:
                    await asyncio.sleep(random.uniform(delay_min, delay_max))
                try:
                    is_open = await asyncio.to_thread(active_crawler.check_job_is_open_sync, session, url)
                except CrawlerBlockedException as exc:
                    logger.warning("Liveness check aborted on WAF/rate-limit (no archive sent): %s", exc)
                    return {"checked": idx, "closed": 0, "archived": 0}
                if is_open is False:
                    closed_urls.append(url)

        if not closed_urls:
            logger.info("Liveness check completed: checked=%d closed=0", len(urls))
            return {"checked": len(urls), "closed": 0, "archived": 0}

        payload = {"closed_urls": closed_urls}
        batch = journal.sending(payload,"mark-closed") if journal else None
        mark_resp = await client.post(
            f"{base_url}/internal/leads/mark-closed",
            json=payload,
            headers=headers,
        )
        mark_resp.raise_for_status()
        body = mark_resp.json()
        if journal:
            if type(body.get("archived")) is not int or not 0 <= body["archived"] <= len(closed_urls):
                raise ValueError("Ambiguous mark-closed response")
            journal.received(batch,body)
        archived = int(body.get("archived", 0))
        logger.info("Liveness check completed: checked=%d closed=%d archived=%d", len(urls), len(closed_urls), archived)
        return {"checked": len(urls), "closed": len(closed_urls), "archived": archived}

    if http_client is not None:
        return await _run(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _run(client)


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
                validated_ds = _validate_live_post_success("trigger-downstream", ds_body)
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
        if resp.status_code != 200:
            raise RuntimeError(f"Backend does not support {RECEIPT_PROTOCOL_VERSION} protocol (HTTP {resp.status_code})")
        body = resp.json()
        if (
            not isinstance(body, dict)
            or body.get("protocol_version") != RECEIPT_PROTOCOL_VERSION
            or body.get("action") != "trigger-downstream"
            or body.get("run_id") != "protocol-probe"
            or body.get("batch_id") != DOWNSTREAM_BATCH_ID
            or body.get("status") != "not_found"
            or body.get("response") is not None
        ):
            raise RuntimeError(f"Backend does not support {RECEIPT_PROTOCOL_VERSION} protocol")

    if http_client is not None:
        await _probe(http_client)
    else:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await _probe(client)


_TERMINAL_RECEIPT_ITEM_STATUSES = frozenset(TERMINAL_RECEIPT_ITEM_STATUSES)


def _is_non_bool_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _validate_receipt_items_list(
    items: Any,
    expected_jobs: list[dict[str, Any]],
    *,
    expected_response: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(items, list) or len(items) != len(expected_jobs):
        raise ValueError("Invalid receipt-status items length")
    seen_indices: set[int] = set()
    counts = {"saved": 0, "rejected": 0, "skipped_existing": 0, "failed": 0}
    failed_indices: set[int] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid receipt item entry")
        idx = item.get("item_index")
        if not _is_non_bool_int(idx) or not (0 <= idx < len(expected_jobs)) or idx in seen_indices:
            raise ValueError("Invalid or duplicate receipt item_index")
        seen_indices.add(idx)
        expected_url = expected_jobs[idx].get("url")
        if item.get("source_job_url") != expected_url:
            raise ValueError("Receipt item URL mismatch against original payload")
        if not isinstance(item.get("has_unknown_side_effect"), bool):
            raise ValueError("Receipt item has_unknown_side_effect must be an explicit boolean")
        item_status = item.get("item_status")
        if not isinstance(item_status, str) or item_status not in _TERMINAL_RECEIPT_ITEM_STATUSES:
            raise ValueError(f"Non-terminal or invalid receipt item_status: {item_status!r}")
        counts[item_status] += 1
        if item_status == "failed":
            failed_indices.add(idx)
    if expected_response is not None:
        resp_status = expected_response.get("status")
        if resp_status == "success":
            if counts["failed"] != 0:
                raise ValueError("Completed receipt cannot contain failed items")
            if counts["saved"] != expected_response.get("saved"):
                raise ValueError("Completed receipt saved count mismatch against items")
        elif resp_status == "failed":
            if (
                counts["saved"] != expected_response.get("saved")
                or counts["rejected"] != expected_response.get("rejected")
                or counts["skipped_existing"] != expected_response.get("skipped_existing")
                or counts["failed"] != expected_response.get("failed")
            ):
                raise ValueError("Failed receipt counts mismatch against items")
            expected_failed = {fi["item_index"] for fi in expected_response.get("failed_items", [])}
            if failed_indices != expected_failed:
                raise ValueError("Failed item indices mismatch between items and failed_items")
    return items


def _validate_receipt_response(
    action: str,
    body: Any,
    *,
    expected_received: int | None = None,
    expected_status: str | None = None,
    expected_jobs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError(f"Invalid {action} response: expected JSON object")
    status = body.get("status")
    if expected_status is not None and status != expected_status:
        raise ValueError(f"Unexpected {action} receipt status: {status!r} (expected {expected_status!r})")
    if action == "ingest":
        received = body.get("received")
        saved = body.get("saved")
        if (
            not _is_non_bool_int(received)
            or not _is_non_bool_int(saved)
            or saved < 0
            or saved > received
            or (expected_received is not None and received != expected_received)
        ):
            raise ValueError("Invalid ingest response schema or counts")
        if status == "success":
            failed_val = body.get("failed")
            if failed_val is not None and (not _is_non_bool_int(failed_val) or failed_val != 0):
                raise ValueError("Success ingest receipt cannot report failed > 0 or invalid failed count")
            if "failed_items" in body and body.get("failed_items") != []:
                raise ValueError("Success ingest receipt cannot include failed_items")
            if "has_unknown_side_effect" in body and body.get("has_unknown_side_effect") is not False:
                raise ValueError("Success ingest receipt cannot have unknown or non-boolean side effects")
            if body.get("error") or body.get("error_code"):
                raise ValueError("Success ingest receipt cannot include error metadata")
            rejected_val = body.get("rejected")
            skipped_val = body.get("skipped_existing")
            if rejected_val is not None and (not _is_non_bool_int(rejected_val) or rejected_val < 0):
                raise ValueError("Invalid rejected count on success ingest receipt")
            if skipped_val is not None and (not _is_non_bool_int(skipped_val) or skipped_val < 0):
                raise ValueError("Invalid skipped_existing count on success ingest receipt")
            if (rejected_val is not None or skipped_val is not None) and (
                saved + (rejected_val or 0) + (skipped_val or 0) > received
            ):
                raise ValueError("Contradictory counts on success ingest receipt")
            model_usage = body.get("model_usage")
            if model_usage is not None and (
                not isinstance(model_usage, dict) or model_usage.get("usage_confirmed") is False
            ):
                raise ValueError("Success ingest receipt cannot carry unconfirmed model_usage")
            if body.get("items") is not None and expected_jobs is not None:
                checked_items = _validate_receipt_items_list(body.get("items"), expected_jobs, expected_response=body)
                if any(it.get("has_unknown_side_effect") is not False for it in checked_items):
                    raise ValueError("Success ingest items cannot have unknown side effects")
            return body
        if status == "failed":
            rejected = body.get("rejected")
            skipped_existing = body.get("skipped_existing")
            failed = body.get("failed")
            unknown_se = body.get("has_unknown_side_effect")
            failed_items = body.get("failed_items")
            if (
                not _is_non_bool_int(rejected)
                or not _is_non_bool_int(skipped_existing)
                or not _is_non_bool_int(failed)
                or rejected < 0
                or skipped_existing < 0
                or failed < 1
                or saved + rejected + skipped_existing + failed != received
                or not isinstance(unknown_se, bool)
                or not isinstance(failed_items, list)
                or len(failed_items) != failed
            ):
                raise ValueError("Invalid failed ingest receipt schema or four-category sum")
            model_usage = body.get("model_usage")
            if not isinstance(model_usage, dict) or not isinstance(model_usage.get("usage_confirmed"), bool):
                raise ValueError("Failed ingest receipt requires model_usage.usage_confirmed boolean")
            is_manual_reconciled = body.get("reconciled_manually") is True and model_usage.get("manual_audit") is True
            if body.get("reconciled_manually") is True and not is_manual_reconciled:
                raise ValueError("Invalid manual reconciliation contract on failed ingest receipt")
            if not is_manual_reconciled:
                for req_key in ("total_calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd", "usage_confirmed"):
                    if req_key not in model_usage:
                        raise ValueError(f"Failed ingest receipt missing required model_usage.{req_key}")
            for tok_key in ("total_calls", "input_tokens", "output_tokens", "total_tokens"):
                if tok_key in model_usage and (not _is_non_bool_int(model_usage[tok_key]) or model_usage[tok_key] < 0):
                    raise ValueError(f"Invalid model_usage.{tok_key} on failed ingest receipt")
            if (
                {"input_tokens", "output_tokens", "total_tokens"} <= model_usage.keys()
                and model_usage["total_tokens"] != model_usage["input_tokens"] + model_usage["output_tokens"]
            ):
                raise ValueError("model_usage.total_tokens mismatch on failed ingest receipt")
            if "cost_usd" in model_usage:
                cost_val = model_usage["cost_usd"]
                allow_null_unconfirmed = cost_val is None and model_usage.get("usage_confirmed") is False and unknown_se
                if not allow_null_unconfirmed and not _is_valid_nonneg_usd(cost_val):
                    raise ValueError("Invalid model_usage.cost_usd on failed ingest receipt")
            if model_usage.get("usage_confirmed") is not True and not unknown_se:
                raise ValueError("Unconfirmed model usage cannot have has_unknown_side_effect=False")
            if expected_jobs is not None and len(expected_jobs) != received:
                raise ValueError("Original payload jobs count mismatch")
            seen_indices: set[int] = set()
            for item in failed_items:
                if not isinstance(item, dict):
                    raise ValueError("Invalid failed_items entry")
                idx = item.get("item_index")
                item_unknown = item.get("has_unknown_side_effect")
                if (
                    not _is_non_bool_int(idx)
                    or not (0 <= idx < received)
                    or idx in seen_indices
                    or not isinstance(item_unknown, bool)
                ):
                    raise ValueError("Invalid or duplicate item_index in failed_items")
                seen_indices.add(idx)
                if item_unknown and not unknown_se:
                    raise ValueError("Item unknown side effect requires batch has_unknown_side_effect=True")
                if expected_jobs is not None and item.get("url") != expected_jobs[idx].get("url"):
                    raise ValueError("failed_items URL mismatch against original payload")
            return body
        raise ValueError("Invalid ingest response schema or counts")
    elif action == "trigger-downstream":
        triggered = body.get("triggered")
        if (
            status != "triggered"
            or not isinstance(triggered, list)
            or not all(isinstance(x, str) and x.strip() for x in triggered)
            or body.get("error")
            or body.get("error_code")
            or body.get("has_unknown_side_effect") is True
            or (body.get("failed") is not None and body.get("failed") != 0)
        ):
            raise ValueError("Invalid or contradictory trigger-downstream response schema")
    else:
        raise ValueError(f"Unsupported action {action}")
    return body


def _validate_live_post_success(
    action: str,
    body: Any,
    *,
    expected_jobs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Shared strict validator for live POST /ingest and /trigger-downstream responses and not_found replays."""
    expected_status = "success" if action == "ingest" else "triggered"
    expected_received = len(expected_jobs) if expected_jobs is not None else None
    return _validate_receipt_response(
        action,
        body,
        expected_received=expected_received,
        expected_status=expected_status,
        expected_jobs=expected_jobs,
    )


def _is_valid_nonneg_usd(val: Any) -> bool:
    import math

    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val)) and float(val) >= 0.0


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
                expected_received = len(expected_jobs) if expected_jobs is not None else None
                expected_inner = "success" if action == "ingest" else "triggered"
                validated = _validate_receipt_response(
                    action,
                    body.get("response"),
                    expected_received=expected_received,
                    expected_status=expected_inner,
                    expected_jobs=expected_jobs,
                )
                if action == "ingest" and body.get("items") is not None:
                    assert expected_jobs is not None
                    try:
                        checked_items = _validate_receipt_items_list(
                            body.get("items"), expected_jobs, expected_response=validated
                        )
                    except ValueError:
                        journal.mark_replay_blocked(batch["id"])
                        raise
                    if any(it.get("has_unknown_side_effect") is not False for it in checked_items):
                        journal.mark_replay_blocked(batch["id"])
                        raise RuntimeError("Batch completed with unknown item side effects; manual reconciliation required")
                journal.received(batch["id"], validated)
            elif status == "failed":
                if not allow_failed_closure:
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError("Unresolved failed batch requires explicit inspection before resume-unsent")
                if action != "ingest":
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError(f"Action {action} failed; manual reconciliation required")
                assert expected_jobs is not None
                checked_items = []
                items_raw = body.get("items")
                try:
                    validated = _validate_receipt_response(
                        action,
                        body.get("response"),
                        expected_received=len(expected_jobs),
                        expected_status="failed",
                        expected_jobs=expected_jobs,
                    )
                    if items_raw is not None:
                        checked_items = _validate_receipt_items_list(
                            items_raw, expected_jobs, expected_response=validated
                        )
                except ValueError as exc:
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError(f"Batch failed receipt validation error: {exc}") from exc
                model_usage = validated.get("model_usage")
                is_manual_approved = (
                    validated.get("reconciled_manually") is True
                    and isinstance(model_usage, dict)
                    and model_usage.get("manual_audit") is True
                    and model_usage.get("usage_confirmed") is True
                )
                if items_raw is None and not is_manual_approved:
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError("Batch failed without per-item audit or manual approval; manual reconciliation required")
                if (
                    validated.get("has_unknown_side_effect") is not False
                    or not isinstance(model_usage, dict)
                    or model_usage.get("usage_confirmed") is not True
                    or any(it.get("has_unknown_side_effect") is not False for it in checked_items)
                ):
                    journal.mark_replay_blocked(batch["id"])
                    raise RuntimeError("Batch failed with unknown side effects or charges; manual reconciliation required")
                journal.received_failed(batch["id"], validated)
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
                    validated = _validate_live_post_success(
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


def _build_journal_completion_result(
    journal: HarvestJournal,
    *,
    harvested: int,
    liveness_result: dict[str, int] | None,
    already_completed: bool = False,
    mark_closed_skipped: bool = False,
    unfinished_pages: bool = False,
) -> dict[str, Any]:
    ingest_result = journal.totals()
    downstream_triggered = journal.acknowledged("trigger-downstream")
    failure = journal.failure_summary()
    isolated = journal.isolated_summary()
    iso_batches = isolated["isolated_pending_batches"]
    iso_items = isolated["isolated_pending_items"]

    if iso_batches > 0:
        logger.warning(
            "Pending manual audit remains: isolated_pending_batches=%d isolated_pending_items=%d "
            "(business totals: received=%d saved=%d failed=%d)",
            iso_batches,
            iso_items,
            ingest_result["received"],
            ingest_result["saved"],
            failure["failed"],
        )

    if unfinished_pages:
        status = "paused_unfinished_pages_with_pending_audit"
    elif failure["failed"] > 0 and iso_batches > 0:
        status = "completed_with_failures_and_pending_audit"
    elif failure["failed"] > 0:
        status = "completed_with_failures"
    elif iso_batches > 0:
        status = "already_completed_with_pending_audit" if already_completed else "completed_with_pending_audit"
    elif already_completed:
        status = "already_completed"
    else:
        status = "success"

    result: dict[str, Any] = {
        "status": status,
        "harvested": harvested,
        "received": ingest_result["received"],
        "saved": ingest_result["saved"],
        "downstream_triggered": downstream_triggered,
        "liveness": liveness_result,
    }
    if mark_closed_skipped:
        result["mark_closed_skipped"] = True
    if unfinished_pages:
        result["unfinished_pages"] = True
    if failure["failed"] > 0:
        result["failed"] = failure["failed"]
        result["failed_items"] = failure["failed_items"]
    if iso_batches > 0:
        result["isolated_pending_batches"] = iso_batches
        result["isolated_pending_items"] = iso_items
        result["pending_audit"] = isolated
    return result


def _exit_code_for_result(result: Any) -> int:
    if not isinstance(result, dict):
        return 0
    status = result.get("status")
    if status == "paused_unfinished_pages_with_pending_audit":
        return EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT
    if status == "completed_with_failures_and_pending_audit":
        return EXIT_COMPLETED_WITH_FAILURES_AND_PENDING_AUDIT
    if status == "completed_with_failures":
        return EXIT_COMPLETED_WITH_FAILURES
    if status in ("completed_with_pending_audit", "already_completed_with_pending_audit"):
        return EXIT_COMPLETED_WITH_PENDING_AUDIT
    return 0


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


async def _ensure_downstream_once(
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
            # Prior POST already happened (e.g., 503 or lost response) -> NEVER send a second POST; only recover completed!
            if state == "completed":
                validated = _validate_live_post_success("trigger-downstream", ds_status.get("response"))
                journal.received(existing_ds["id"], validated)
                return True
            journal.mark_replay_blocked(existing_ds["id"])
            raise RuntimeError(f"Unresolved trigger-downstream batch remains blocked (server status={state!r})")

        if state == "completed":
            validated = _validate_live_post_success("trigger-downstream", ds_status.get("response"))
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
            validated = _validate_live_post_success("trigger-downstream", post_resp.json())
        except Exception:
            journal.mark_replay_blocked(ds_batch_pk)
            raise
        journal.received(ds_batch_pk, validated)
        return True

    if http_client is not None:
        return await _check_and_trigger(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _check_and_trigger(client)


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
            timeout_secs=_env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
            http_client=http_client,
        )

    if candidate["already_closed"]:
        saved_total = journal.totals()["saved"]
        existing_ds = journal.get_batch_by_action("trigger-downstream")
        if saved_total > 0 or existing_ds is not None:
            ds_ok = await _ensure_downstream_once(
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

    async def _fetch_audit_evidence(client: httpx.AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
        status_resp = await client.post(
            f"{base_url}/internal/leads/receipt-status",
            json={"action": "ingest", "run_id": run_id, "batch_id": batch_id, "jobs": candidate["jobs"]},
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

    if http_client is not None:
        status_body, audit_body = await _fetch_audit_evidence(http_client)
    else:
        async with httpx.AsyncClient(timeout=timeout_secs) as client:
            status_body, audit_body = await _fetch_audit_evidence(client)

    terminal_status = status_body.get("status")
    if terminal_status not in ("completed", "failed"):
        raise RuntimeError(f"Cannot close isolated batch {batch_id!r}: server status is {terminal_status!r}")
    expected_inner = "success" if terminal_status == "completed" else "failed"
    validated_resp = _validate_receipt_response(
        "ingest",
        status_body.get("response"),
        expected_received=len(candidate["jobs"]),
        expected_status=expected_inner,
        expected_jobs=candidate["jobs"],
    )
    items_raw = status_body.get("items")
    if items_raw is None:
        raise RuntimeError("Cannot close isolated batch without complete per-item receipt evidence")
    checked_items = _validate_receipt_items_list(items_raw, candidate["jobs"], expected_response=validated_resp)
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

    # Mandatory matching against real run-audit contract: receipts[] + items[] + token_usage{}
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
    audit_rec_resp = _validate_receipt_response(
        "ingest",
        audit_rec.get("response"),
        expected_received=len(candidate["jobs"]),
        expected_status=expected_inner,
        expected_jobs=candidate["jobs"],
    )
    if audit_rec_resp != validated_resp:
        raise RuntimeError("Run-audit receipt response contradicts receipt-status response")
    if (
        audit_rec.get("usage_confirmed") is not True
        or not isinstance(audit_rec.get("unconfirmed_reasons"), list)
        or len(audit_rec["unconfirmed_reasons"]) > 0
        or not _is_valid_nonneg_usd(audit_rec.get("cost_usd"))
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
    checked_audit_items = _validate_receipt_items_list(
        batch_audit_items, candidate["jobs"], expected_response=validated_resp
    )
    if any(it.get("has_unknown_side_effect") is not False for it in checked_audit_items):
        raise RuntimeError("Run-audit items report unknown side effects; keeping isolated")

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

    if sorted(_item_sig(it) for it in checked_items) != sorted(_item_sig(it) for it in checked_audit_items):
        raise RuntimeError("Run-audit items contradict receipt-status items; keeping isolated")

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
        await _ensure_downstream_once(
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
    if not iso_batches:
        raise RuntimeError(f"Run {run_id!r} has no explicitly isolated pending batch; refusing resume-unsent")

    should_wait = (http_client is None) if wait_for_ready is None else wait_for_ready
    if should_wait:
        await wait_for_api_ready(
            api_url,
            timeout_secs=_env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
            http_client=http_client,
        )

    if journal.unresolved_batches():
        await reconcile_unresolved_posts(
            journal,
            api_url,
            internal_token,
            expected_run_id=run_id,
            timeout_secs=ingest_timeout_secs,
            http_client=http_client,
            allow_not_found_replay=False,
            allow_failed_closure=False,
        )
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
                await _ensure_downstream_once(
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
        return _build_journal_completion_result(
            journal,
            harvested=len(unsent_jobs),
            liveness_result=None,
            already_completed=False,
            mark_closed_skipped=True,
            unfinished_pages=has_unfinished_pages,
        )

    journal.finish(failed_count=failure["failed"], isolated_count=isolated["isolated_pending_items"])
    return _build_journal_completion_result(
        journal,
        harvested=len(unsent_jobs),
        liveness_result=None,
        already_completed=already_done,
        mark_closed_skipped=True,
    )


async def run_harvester(
    config: HarvesterConfig,
    *,
    crawler: Job104Crawler | None = None,
    http_client: httpx.AsyncClient | None = None,
    wait_for_ready: bool | None = None,
    journal: HarvestJournal | None = None,
) -> dict[str, Any]:
    """Execute one harvest-and-ingest cycle."""
    if journal:
        if config.dry_run:
            raise ValueError("Dry runs cannot use persistent state")
        expected_day, _, expected_run_id = journal.validate_config(config)
    else:
        expected_day = ""
        expected_run_id = None

    should_wait = (http_client is None and not config.dry_run) if wait_for_ready is None else wait_for_ready
    if should_wait:
        await wait_for_api_ready(
            config.api_url,
            timeout_secs=_env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
            http_client=http_client,
        )

    has_iso = False
    if journal:
        # Must check isolated unfinished run BEFORE general reconcile_unresolved_posts so not_found never auto-replays!
        has_iso = journal.has_isolated_pending(run_id=expected_run_id or "", day=expected_day)
        if has_iso and not journal.has_unfinished_pages(day=expected_day) and (
            journal.day_item_count(day=expected_day) >= config.max_total
            or journal.has_unsent_items(day=expected_day)
        ):
            if not getattr(config, "auto_replay", False) and journal.unresolved_batches():
                raise RuntimeError("POST outcome unknown; reconcile pending batch before resuming")
            return await resume_unsent_for_run(
                journal,
                config.api_url,
                config.internal_token,
                run_id=expected_run_id or "",
                batch_size=config.batch_size,
                ingest_timeout_secs=config.ingest_timeout_secs,
                http_client=http_client,
                wait_for_ready=False,
            )
        if getattr(config, "auto_replay", False):
            if journal.unresolved_batches():
                await reconcile_unresolved_posts(
                    journal,
                    config.api_url,
                    config.internal_token,
                    expected_run_id=expected_run_id,
                    timeout_secs=config.ingest_timeout_secs,
                    http_client=http_client,
                    max_replay_retries=getattr(config, "max_replay_retries", 1),
                    allow_not_found_replay=not has_iso,
                    allow_failed_closure=not has_iso,
                )
            else:
                await verify_receipt_protocol(
                    config.api_url,
                    config.internal_token,
                    http_client=http_client,
                )
        if not journal.begin(config):
            return _build_journal_completion_result(
                journal,
                harvested=0,
                liveness_result=None,
                already_completed=True,
            )

    skip_urls_fn = (
        make_remote_skip_urls_fn(config.api_url, config.internal_token, strict=journal is not None)
        if crawler is None and not config.dry_run
        else None
    )
    jobs = await harvest_jobs(
        keywords=config.keywords,
        limit=config.limit,
        max_pages=config.max_pages,
        crawler=crawler,
        area_codes=config.area_codes,
        max_total=config.max_total,
        delay_min=config.delay_min,
        delay_max=config.delay_max,
        skip_urls_fn=skip_urls_fn,
        journal=journal,
    )
    logger.info("Harvested %d unique jobs across %d keywords.", len(jobs), len(config.keywords))

    if config.dry_run:
        return {
            "status": "dry_run",
            "harvested": len(jobs),
            "received": 0,
            "saved": 0,
        }

    ingest_progress = {"received": 0, "saved": 0}
    downstream_triggered = False
    ingest_complete = False
    try:
        unsent_to_push = (
            journal.validate_unsent_items(day=journal.day, run_id=journal.run_id)
            if (journal and has_iso)
            else (journal.jobs(unsent=True) if journal else jobs)
        )
        ingest_result = await push_leads_to_archon(
            jobs=unsent_to_push,
            journal=journal,
            api_url=config.api_url,
            internal_token=config.internal_token,
            batch_size=config.batch_size,
            timeout_secs=config.ingest_timeout_secs,
            http_client=http_client,
            progress=ingest_progress,
            auto_replay=getattr(config, "auto_replay", False),
        )
        ingest_complete = True
    finally:
        saved = journal.totals()["saved"] if journal else ingest_progress["saved"]
        if saved > 0 and (not journal or not journal.has_any_batch("trigger-downstream")):
            try:
                if journal and getattr(config, "auto_replay", False):
                    downstream_triggered = await _ensure_downstream_once(
                        journal,
                        config.api_url,
                        config.internal_token,
                        run_id=journal.run_id or "",
                        timeout_secs=config.ingest_timeout_secs,
                        http_client=http_client,
                    )
                else:
                    downstream_triggered = await trigger_lead_downstream(
                        journal=journal,
                        api_url=config.api_url,
                        internal_token=config.internal_token,
                        timeout_secs=config.ingest_timeout_secs,
                        http_client=http_client,
                        auto_replay=getattr(config, "auto_replay", False),
                    )
            except Exception as exc:
                if not ingest_complete:
                    logger.warning(f"Downstream trigger failed after partial ingest error: {exc}")
                else:
                    raise

    has_iso_after = bool(journal and journal.has_isolated_pending(run_id=journal.run_id, day=journal.day))
    liveness_result = (
        None
        if (has_iso_after or (journal and journal.acknowledged("mark-closed")))
        else await sync_closed_qualified_leads(
            journal=journal,
            api_url=config.api_url,
            internal_token=config.internal_token,
            crawler=crawler,
            timeout_secs=config.ingest_timeout_secs,
            http_client=http_client,
        )
    )
    if journal:
        has_unfinished = journal.has_unfinished_pages(day=journal.day)
        remaining_unsent = len(journal.jobs(unsent=True))
        reached_cap = journal.day_item_count(day=journal.day) >= config.max_total
        if has_iso_after and (remaining_unsent > 0 or (has_unfinished and not reached_cap)):
            return _build_journal_completion_result(
                journal,
                harvested=len(jobs),
                liveness_result=None,
                mark_closed_skipped=True,
                unfinished_pages=has_unfinished,
            )
        failure = journal.failure_summary()
        isolated = journal.isolated_summary()
        journal.finish(failed_count=failure["failed"], isolated_count=isolated["isolated_pending_items"])
        return _build_journal_completion_result(
            journal,
            harvested=len(jobs),
            liveness_result=liveness_result,
            mark_closed_skipped=has_iso_after,
        )
    return {
        "status": "success",
        "harvested": len(jobs),
        "received": ingest_result["received"],
        "saved": ingest_result["saved"],
        "downstream_triggered": downstream_triggered,
        "liveness": liveness_result,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stateless 104 Lead Edge Harvester")
    parser.add_argument(
        "--keywords",
        type=str,
        default=None,
        help="Comma-separated search keywords (defaults to GROK_HARVESTER_KEYWORDS / CRAWLER_JOB_KEYWORDS).",
    )
    parser.add_argument(
        "--area-codes",
        type=str,
        default=None,
        help="Comma-separated 104 area codes (defaults to CRAWLER_104_AREA_CODES / CrawlerJobConfig SSOT).",
    )
    parser.add_argument("--limit", type=int, default=None, help="Max jobs per keyword page (defaults to CrawlerJobConfig SSOT).")
    parser.add_argument("--max-pages", type=int, default=None, help="Pages to fetch per keyword (defaults to CrawlerJobConfig SSOT).")
    parser.add_argument(
        "--max-total",
        type=int,
        default=None,
        help="Total job cap per run (defaults to HARVESTER_MAX_TOTAL_JOBS or len(keywords) * limit * max_pages).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Jobs per ingest POST (1-100; defaults to HARVESTER_BATCH_SIZE or 10).",
    )
    parser.add_argument(
        "--ingest-timeout",
        type=float,
        default=None,
        help="HTTP timeout seconds per ingest batch (defaults to HARVESTER_INGEST_TIMEOUT_SECS or 180.0).",
    )
    parser.add_argument("--delay-min", type=float, default=None, help="Min WAF delay seconds between requests.")
    parser.add_argument("--delay-max", type=float, default=None, help="Max WAF delay seconds between requests.")
    parser.add_argument("--log-file", type=str, default=None, help="Optional file path for persistent logs.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Crawl and print summary without calling /internal/leads/ingest.",
    )
    parser.add_argument(
        "--isolate-pending",
        action="store_true",
        help="Explicitly quarantine one server-verified pending ingest batch in SQLite journal (no ingest/downstream sent).",
    )
    parser.add_argument(
        "--resume-unsent",
        action="store_true",
        help="Safely send remaining unsent SQLite items for --run-id without crawling or calling mark-closed.",
    )
    parser.add_argument(
        "--close-isolated-batch",
        action="store_true",
        help="Verify server terminal receipt + run-audit and atomically close an isolated_pending batch in SQLite.",
    )
    parser.add_argument("--run-id", type=str, default=None, help="Target run_id for --isolate-pending, --resume-unsent, or --close-isolated-batch.")
    parser.add_argument("--batch-id", type=str, default=None, help="Target batch_id for --isolate-pending or --close-isolated-batch.")
    parser.add_argument("--audit-reason", type=str, default=None, help="Explicit manual audit reason for --isolate-pending or --close-isolated-batch.")
    parser.add_argument("--journal", type=str, default=None, help="Path to harvest.sqlite3 (defaults to HARVESTER_STATE_DIR/harvest.sqlite3).")
    return parser


def main() -> int:
    args = _build_arg_parser().parse_args()
    if sum(bool(x) for x in (args.dry_run, args.isolate_pending, args.resume_unsent, args.close_isolated_batch)) > 1:
        raise ValueError("--dry-run, --isolate-pending, --resume-unsent, and --close-isolated-batch are mutually exclusive")

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        log_path = Path(args.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )

    from contextlib import nullcontext
    from scripts.harvest_journal import HarvestJournal, harvester_lock

    if args.isolate_pending:
        if not args.run_id or not args.batch_id or not args.audit_reason:
            raise ValueError("--isolate-pending requires explicit --run-id, --batch-id, and --audit-reason")
        api_url, internal_token = _load_api_credentials()
        j_path = _resolve_journal_path(args.journal)
        timeout_secs = (
            args.ingest_timeout
            if args.ingest_timeout is not None
            else _env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
        )
        os.umask(0o077)
        with harvester_lock(j_path.parent):
            journal = HarvestJournal(j_path)
            try:
                result = asyncio.run(
                    isolate_pending_batch(
                        journal,
                        api_url,
                        internal_token,
                        run_id=args.run_id,
                        batch_id=args.batch_id,
                        audit_reason=args.audit_reason,
                        timeout_secs=timeout_secs,
                    )
                )
            finally:
                journal.db.close()
        logger.info("Isolated pending batch: %s", result)
        return 0

    if args.close_isolated_batch:
        if not args.run_id or not args.batch_id or not args.audit_reason:
            raise ValueError("--close-isolated-batch requires explicit --run-id, --batch-id, and --audit-reason")
        api_url, internal_token = _load_api_credentials()
        j_path = _resolve_journal_path(args.journal)
        timeout_secs = (
            args.ingest_timeout
            if args.ingest_timeout is not None
            else _env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
        )
        os.umask(0o077)
        with harvester_lock(j_path.parent):
            journal = HarvestJournal(j_path)
            try:
                result = asyncio.run(
                    close_isolated_batch(
                        journal,
                        api_url,
                        internal_token,
                        run_id=args.run_id,
                        batch_id=args.batch_id,
                        audit_reason=args.audit_reason,
                        timeout_secs=timeout_secs,
                    )
                )
            except TimeoutError as exc:
                logger.error("Stopped because backend did not become ready in time: %s", exc)
                return 3
            finally:
                journal.db.close()
        logger.info("Closed isolated batch: %s", result)
        return 0 if result.get("status") == "completed" else EXIT_COMPLETED_WITH_FAILURES

    if args.resume_unsent:
        if not args.run_id:
            raise ValueError("--resume-unsent requires explicit --run-id")
        api_url, internal_token = _load_api_credentials()
        j_path = _resolve_journal_path(args.journal)
        if args.batch_size is not None:
            eff_batch_size: int | None = args.batch_size
        elif (os.getenv("HARVESTER_BATCH_SIZE") or "").strip():
            eff_batch_size = _env_int("HARVESTER_BATCH_SIZE", DEFAULT_INGEST_BATCH_SIZE)
        else:
            eff_batch_size = None
        eff_timeout = (
            args.ingest_timeout
            if args.ingest_timeout is not None
            else _env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
        )
        os.umask(0o077)
        with harvester_lock(j_path.parent):
            journal = HarvestJournal(j_path)
            try:
                result = asyncio.run(
                    resume_unsent_for_run(
                        journal,
                        api_url,
                        internal_token,
                        run_id=args.run_id,
                        batch_size=eff_batch_size,
                        ingest_timeout_secs=eff_timeout,
                    )
                )
            except TimeoutError as exc:
                logger.error("Stopped because backend did not become ready in time: %s", exc)
                return 3
            finally:
                journal.db.close()
        logger.info("Resumed unsent items for run: %s", result)
        return _exit_code_for_result(result)

    config = load_harvester_config(
        dry_run=args.dry_run,
        keywords_arg=args.keywords,
        area_codes_arg=args.area_codes,
        limit=args.limit,
        max_pages=args.max_pages,
        max_total=args.max_total,
        batch_size=args.batch_size,
        ingest_timeout_secs=args.ingest_timeout,
        delay_min=args.delay_min,
        delay_max=args.delay_max,
        log_file=args.log_file,
    )
    journal_dir = (os.getenv("HARVESTER_STATE_DIR") or "").strip() if not config.dry_run else ""
    lock_ctx = harvester_lock(Path(journal_dir)) if journal_dir else nullcontext()
    with lock_ctx:
        journal = None
        if journal_dir:
            os.umask(0o077)
            journal = HarvestJournal(Path(journal_dir) / "harvest.sqlite3")
        try:
            result = asyncio.run(run_harvester(config, journal=journal))
        except CrawlerBlockedException as exc:
            logger.error("Stopped immediately due to 104 WAF/Rate-Limit block: %s", exc)
            return 2
        except TimeoutError as exc:
            logger.error("Stopped because backend did not become ready in time: %s", exc)
            return 3
        finally:
            if journal:
                journal.db.close()
    logger.info("Harvester finished: %s", result)
    return _exit_code_for_result(result)


if __name__ == "__main__":
    raise SystemExit(main())
