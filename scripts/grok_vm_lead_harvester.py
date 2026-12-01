#!/usr/bin/env python3
"""Stateless Grok Cloud VM edge-sensor harvester for 104 Job Board leads.

Fetches job postings via Job104Crawler and pushes structured JobData batches
to Archon's authenticated ``POST /internal/leads/ingest`` endpoint.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import sys
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler, JobData  # noqa: E402

logger = logging.getLogger("grok_vm_lead_harvester")

MAX_INGEST_BATCH_SIZE = 100


@dataclass(frozen=True)
class HarvesterConfig:
    """Validated runtime configuration for the Grok VM edge harvester."""

    api_url: str
    internal_token: str
    keywords: list[str]
    limit: int
    max_pages: int
    batch_size: int
    dry_run: bool


def load_harvester_config(
    *,
    dry_run: bool = False,
    keywords_arg: str | None = None,
    limit: int = 10,
    max_pages: int = 1,
    batch_size: int = 50,
) -> HarvesterConfig:
    """Load and validate harvester settings from CLI args and environment."""
    api_url = (os.getenv("ARCHON_API_URL") or "").strip()
    internal_token = (os.getenv("ARCHON_INTERNAL_TOKEN") or "").strip()

    if not dry_run and (not api_url or not internal_token):
        raise RuntimeError(
            "ARCHON_API_URL and ARCHON_INTERNAL_TOKEN must be set unless --dry-run is enabled."
        )

    raw_keywords = keywords_arg if keywords_arg is not None else (os.getenv("GROK_HARVESTER_KEYWORDS") or "")
    keywords = [kw.strip() for kw in raw_keywords.split(",") if kw.strip()]
    if not keywords:
        raise RuntimeError("No keywords provided via --keywords or GROK_HARVESTER_KEYWORDS.")

    if batch_size < 1 or batch_size > MAX_INGEST_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_INGEST_BATCH_SIZE}")

    return HarvesterConfig(
        api_url=api_url,
        internal_token=internal_token,
        keywords=keywords,
        limit=max(1, limit),
        max_pages=max(1, max_pages),
        batch_size=batch_size,
        dry_run=dry_run,
    )


async def harvest_jobs(
    keywords: list[str],
    limit: int,
    max_pages: int,
    crawler: Job104Crawler | None = None,
) -> list[JobData]:
    """Crawl 104 job postings for the configured keywords and deduplicate."""
    client_crawler = crawler or Job104Crawler()
    collected: list[JobData] = []
    seen_keys: set[str] = set()

    with client_crawler.create_session() as session:
        for keyword in keywords:
            for page in range(1, max_pages + 1):
                jobs = await client_crawler.search_jobs(
                    keyword, limit=limit, client=session, page=page
                )
                if not jobs:
                    break
                for job in jobs:
                    if not job.keyword:
                        job.keyword = keyword
                    dedup_key = job.url or f"{job.company}:{job.title}"
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    collected.append(job)

    return collected


async def push_leads_to_archon(
    jobs: list[JobData],
    api_url: str,
    internal_token: str,
    *,
    batch_size: int = 50,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Push harvested JobData batches to Archon POST /internal/leads/ingest."""
    if not jobs:
        return {"received": 0, "saved": 0}

    endpoint = f"{api_url.rstrip('/')}/internal/leads/ingest"
    headers = {INTERNAL_HEADER: internal_token}
    total_received = 0
    total_saved = 0

    async def _send_batches(client: httpx.AsyncClient) -> None:
        nonlocal total_received, total_saved
        for idx in range(0, len(jobs), batch_size):
            batch = jobs[idx : idx + batch_size]
            payload: dict[str, Any] = {
                "jobs": [job.model_dump(mode="json") for job in batch]
            }
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
            total_received += int(body.get("received", len(batch)))
            total_saved += int(body.get("saved", 0))

    if http_client is not None:
        await _send_batches(http_client)
    else:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await _send_batches(client)

    return {"received": total_received, "saved": total_saved}


async def run_harvester(
    config: HarvesterConfig,
    *,
    crawler: Job104Crawler | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Execute one harvest-and-ingest cycle."""
    jobs = await harvest_jobs(
        keywords=config.keywords,
        limit=config.limit,
        max_pages=config.max_pages,
        crawler=crawler,
    )
    logger.info("Harvested %d unique jobs across %d keywords.", len(jobs), len(config.keywords))

    if config.dry_run:
        return {
            "status": "dry_run",
            "harvested": len(jobs),
            "received": 0,
            "saved": 0,
        }

    ingest_result = await push_leads_to_archon(
        jobs=jobs,
        api_url=config.api_url,
        internal_token=config.internal_token,
        batch_size=config.batch_size,
        http_client=http_client,
    )
    return {
        "status": "success",
        "harvested": len(jobs),
        "received": ingest_result["received"],
        "saved": ingest_result["saved"],
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Grok VM 104 Lead Edge Harvester")
    parser.add_argument(
        "--keywords",
        type=str,
        default=None,
        help="Comma-separated search keywords (defaults to GROK_HARVESTER_KEYWORDS).",
    )
    parser.add_argument("--limit", type=int, default=10, help="Max jobs per keyword page.")
    parser.add_argument("--max-pages", type=int, default=1, help="Pages to fetch per keyword.")
    parser.add_argument("--batch-size", type=int, default=50, help="Jobs per ingest POST (1-100).")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Crawl and print summary without calling /internal/leads/ingest.",
    )
    return parser


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_arg_parser().parse_args()
    config = load_harvester_config(
        dry_run=args.dry_run,
        keywords_arg=args.keywords,
        limit=args.limit,
        max_pages=args.max_pages,
        batch_size=args.batch_size,
    )
    result = asyncio.run(run_harvester(config))
    logger.info("Harvester finished: %s", result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
