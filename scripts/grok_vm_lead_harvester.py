#!/usr/bin/env python3
"""Edge-sensor harvester for 104 Job Board leads (Grok VM / Raspberry Pi).

Reuses Job104Crawler (chrome120 TLS fingerprint) and pushes structured JobData
batches to Archon's authenticated ``POST /internal/leads/ingest`` endpoint.
Defaults are read directly from ``CrawlerJobConfig`` (SSOT) or env vars.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvest_journal_lock import harvester_lock  # noqa: E402
from scripts.harvester_cli import (  # noqa: E402
    build_arg_parser,
    build_journal_completion_result,
    configure_logging,
    exit_code_for_result,
    resolve_cli_batch_size,
    run_locked_journal_op,
)
from scripts.harvester_client import (  # noqa: E402
    ReceiptProbeAuthError,
    ReceiptProbeProtocolError,
    push_leads_to_archon,
    trigger_lead_downstream,
    verify_receipt_protocol,
    wait_for_api_ready,
)
from scripts.harvester_hf_wait import wait_for_hf_ready_and_settle  # noqa: E402
from scripts.harvester_closure import close_isolated_batch  # noqa: E402
from scripts.harvester_config import (  # noqa: E402
    DEFAULT_HEALTH_WAIT_TIMEOUT_SECS,
    DEFAULT_INGEST_TIMEOUT_SECS,
    EXIT_COMPLETED_WITH_FAILURES,
    HarvesterConfig,
    env_float,
    load_api_credentials,
    load_harvester_config,
)
from scripts.harvester_crawl import (  # noqa: E402
    harvest_jobs,
    make_remote_skip_urls_fn,
    sync_closed_qualified_leads,
)
from scripts.harvester_isolation import (  # noqa: E402
    ensure_downstream_once,
    isolate_pending_batch,
    resume_unsent_for_run,
)
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402
from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler  # noqa: E402

logger = logging.getLogger("grok_vm_lead_harvester")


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
        if config.require_hf_restart or config.hf_ready_settle_secs > 0:
            readiness = await wait_for_hf_ready_and_settle(
                config.api_url,
                config.internal_token,
                require_today_restart=config.require_hf_restart,
                settle_secs=config.hf_ready_settle_secs,
                shutdown_cutoff_taipei=config.shutdown_cutoff_taipei,
                shutdown_safety_margin_secs=config.shutdown_safety_margin_secs,
                dispatch_token=config.github_dispatch_token,
                dispatch_ref=config.github_dispatch_ref,
                http_client=http_client,
            )
            if journal:
                journal.deadline = readiness["deadline"]
                journal.check_deadline()
        else:
            await wait_for_api_ready(
                config.api_url,
                timeout_secs=env_float("HARVESTER_HEALTH_WAIT_TIMEOUT_SECS", DEFAULT_HEALTH_WAIT_TIMEOUT_SECS),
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
                await verify_receipt_protocol(config.api_url, config.internal_token, http_client=http_client)
        if not journal.begin(config):
            return build_journal_completion_result(journal, harvested=0, liveness_result=None, already_completed=True)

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
        return {"status": "dry_run", "harvested": len(jobs), "received": 0, "saved": 0}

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
                    downstream_triggered = await ensure_downstream_once(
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
            return build_journal_completion_result(
                journal,
                harvested=len(jobs),
                liveness_result=None,
                mark_closed_skipped=True,
                unfinished_pages=has_unfinished,
            )
        failure = journal.failure_summary()
        isolated = journal.isolated_summary()
        journal.finish(failed_count=failure["failed"], isolated_count=isolated["isolated_pending_items"])
        return build_journal_completion_result(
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


def _run_cli_journal_mode(args: Any, timeout_secs: float) -> int | None:
    """Handle --isolate-pending, --close-isolated-batch, and --resume-unsent CLI subcommands."""
    if not (args.isolate_pending or args.close_isolated_batch or args.resume_unsent):
        return None
    if not args.run_id:
        flag = "--isolate-pending" if args.isolate_pending else ("--close-isolated-batch" if args.close_isolated_batch else "--resume-unsent")
        raise ValueError(f"{flag} requires explicit --run-id")
    if (args.isolate_pending or args.close_isolated_batch) and (not args.batch_id or not args.audit_reason):
        flag = "--isolate-pending" if args.isolate_pending else "--close-isolated-batch"
        raise ValueError(f"{flag} requires explicit --run-id, --batch-id, and --audit-reason")

    api_url, internal_token = load_api_credentials()
    if args.isolate_pending:
        op: Any = partial(
            isolate_pending_batch,
            api_url=api_url, internal_token=internal_token,
            run_id=args.run_id, batch_id=args.batch_id, audit_reason=args.audit_reason, timeout_secs=timeout_secs,
        )
        label = "Isolated pending batch"
    elif args.close_isolated_batch:
        op = partial(
            close_isolated_batch,
            api_url=api_url, internal_token=internal_token,
            run_id=args.run_id, batch_id=args.batch_id, audit_reason=args.audit_reason, timeout_secs=timeout_secs,
        )
        label = "Closed isolated batch"
    else:
        op = partial(
            resume_unsent_for_run,
            api_url=api_url, internal_token=internal_token,
            run_id=args.run_id, batch_size=resolve_cli_batch_size(args.batch_size), ingest_timeout_secs=timeout_secs,
        )
        label = "Resumed unsent items for run"

    try:
        result = run_locked_journal_op(args.journal, op)
    except TimeoutError as exc:
        logger.error("Harvest timed out or reached cutoff: %s", exc, exc_info=True)
        return 3
    logger.info("%s: %s", label, result)
    if args.isolate_pending:
        return 0
    if args.close_isolated_batch:
        return 0 if result.get("status") == "completed" else EXIT_COMPLETED_WITH_FAILURES
    return exit_code_for_result(result)


def main() -> int:
    args = build_arg_parser().parse_args()
    if sum(bool(x) for x in (args.dry_run, args.isolate_pending, args.resume_unsent, args.close_isolated_batch)) > 1:
        raise ValueError("--dry-run, --isolate-pending, --resume-unsent, and --close-isolated-batch are mutually exclusive")

    configure_logging(args.log_file)
    timeout_secs = (
        args.ingest_timeout
        if args.ingest_timeout is not None
        else env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
    )
    cli_rc = _run_cli_journal_mode(args, timeout_secs)
    if cli_rc is not None:
        return cli_rc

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
        except (ReceiptProbeAuthError, ReceiptProbeProtocolError) as exc:
            logger.error("Stopped due to HF auth/protocol error: %s", exc, exc_info=True)
            return 8
        except TimeoutError as exc:
            logger.error("Harvest timed out or reached cutoff: %s", exc, exc_info=True)
            return 3
        finally:
            if journal:
                journal.db.close()
    logger.info("Harvester finished: %s", result)
    return exit_code_for_result(result)


if __name__ == "__main__":
    raise SystemExit(main())
