"""104 job board crawling, remote pre-skip lookup, and liveness sync for the edge harvester."""

from __future__ import annotations

import asyncio
import logging
import os
import random
from collections.abc import Callable
from typing import TYPE_CHECKING

import httpx

from scripts.harvester_config import DEFAULT_INGEST_TIMEOUT_SECS
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler, JobData

if TYPE_CHECKING:
    from scripts.harvest_journal import HarvestJournal

logger = logging.getLogger("grok_vm_lead_harvester")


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
                if strict and (not isinstance(existing, list) or not all(isinstance(u, str) and u in urls for u in existing)):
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
                        "before_request": journal.check_deadline,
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
        if journal:
            journal.check_deadline()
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
                    if journal:
                        journal.check_deadline()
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
        batch = journal.sending(payload, "mark-closed") if journal else None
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
            journal.received(batch, body)
        archived = int(body.get("archived", 0))
        logger.info("Liveness check completed: checked=%d closed=%d archived=%d", len(urls), len(closed_urls), archived)
        return {"checked": len(urls), "closed": len(closed_urls), "archived": archived}

    if http_client is not None:
        return await _run(http_client)
    async with httpx.AsyncClient(timeout=timeout_secs) as client:
        return await _run(client)
