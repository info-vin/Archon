"""CLI argument parser, completion result formatting, and exit-code mapping for the 104 harvester."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from scripts.harvest_journal import HarvestJournal
from scripts.harvest_journal_lock import harvester_lock
from scripts.harvester_config import (
    DEFAULT_INGEST_BATCH_SIZE,
    EXIT_COMPLETED_WITH_FAILURES,
    EXIT_COMPLETED_WITH_FAILURES_AND_PENDING_AUDIT,
    EXIT_COMPLETED_WITH_PENDING_AUDIT,
    EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT,
    env_int,
    resolve_journal_path,
)

logger = logging.getLogger("grok_vm_lead_harvester")


def build_journal_completion_result(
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


def exit_code_for_result(result: Any) -> int:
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


def build_arg_parser() -> argparse.ArgumentParser:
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


def configure_logging(log_file: str | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def resolve_cli_batch_size(arg_batch_size: int | None) -> int | None:
    if arg_batch_size is not None:
        return arg_batch_size
    if (os.getenv("HARVESTER_BATCH_SIZE") or "").strip():
        return env_int("HARVESTER_BATCH_SIZE", DEFAULT_INGEST_BATCH_SIZE)
    return None


def run_locked_journal_op(
    journal_arg: str | None,
    op: Callable[[HarvestJournal], Coroutine[Any, Any, dict[str, Any]]],
) -> dict[str, Any]:
    """Open the SQLite journal under harvester_lock and run an async maintenance coroutine."""
    j_path = resolve_journal_path(journal_arg)
    os.umask(0o077)
    with harvester_lock(j_path.parent):
        journal = HarvestJournal(j_path)
        try:
            return asyncio.run(op(journal))
        finally:
            journal.db.close()
