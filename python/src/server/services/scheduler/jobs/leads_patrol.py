"""
Business Monitoring Jobs for Scheduler (Phase 6.2: Decomposed Alice Sales vs Bob Content)
Handles Alice auto-fetch, lead pruning, shared qualified-lead queries, and Bob's market report.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.server.config.logfire_config import get_logger
from src.server.services.scheduler.jobs.sales_radar_patrol import (
    build_daily_roi_summary,
    build_lead_outreach_draft,
    format_lead_summary,
    run_lead_followup_reminders,
)
from src.server.services.scheduler.utils import log_patrol_event
from src.server.services.shared_constants import AgentUUIDs
from src.server.utils import get_supabase_client

logger = get_logger(__name__)

__all__ = [
    "build_daily_roi_summary",
    "build_lead_outreach_draft",
    "check_and_resume_dag",
    "fetch_qualified_leads_since",
    "resolve_job_since_iso",
    "run_auto_fetch_leads",
    "run_lead_followup_reminders",
    "run_market_report",
    "run_prune_stale_leads",
]


async def run_auto_fetch_leads() -> bool:
    """Clockwork task to trigger Alice's daily lead auto-fetch."""
    logger.info("📡 Clockwork: Triggering daily Alice job search...")
    log_patrol_event("alice_auto_fetch", "start", "Daily auto-fetch started.")
    try:
        from src.server.services.job_board_service import JobBoardService

        service = JobBoardService()
        new_leads = await service.auto_fetch_daily_leads()

        log_patrol_event(
            "alice_auto_fetch",
            "completed",
            f"Daily auto-fetch completed. {new_leads} new leads saved.",
            details={"new_leads_count": new_leads},
        )
        logger.info(f"✅ Clockwork: Alice daily auto-fetch finished ({new_leads} leads).")
        return True
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Alice auto-fetch failed: %s", err_type)
        log_patrol_event(
            "alice_auto_fetch",
            "error",
            f"Daily auto-fetch failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def run_prune_stale_leads() -> bool:
    """Clockwork task to prune stale leads (Scenario D Pruning Loop)."""
    logger.info("🧹 Clockwork: Triggering hourly prune stale leads...")
    log_patrol_event("prune_stale_leads", "start", "Stale leads pruning started.")
    try:
        from src.server.services.enrichment_service import EnrichmentService

        pruned_count = await EnrichmentService.prune_stale_leads()

        log_patrol_event(
            "prune_stale_leads",
            "completed",
            f"Stale leads pruning completed. {pruned_count} leads archived.",
            details={"pruned_count": pruned_count},
        )
        logger.info(f"✅ Clockwork: Stale leads pruning finished ({pruned_count} leads archived).")
        return True
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Pruning stale leads failed: %s", err_type)
        log_patrol_event(
            "prune_stale_leads",
            "error",
            f"Pruning stale leads failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def resolve_job_since_iso(job_id: str, *, supabase: Any, config: Any) -> str:
    """Resolve the last run timestamp ISO string for a stateful job, with SSOT fallback window."""
    from src.server.services.scheduler_service import scheduler_service

    fallback_td = timedelta(hours=config.market_report_fallback_hours)
    last_run_dt = await scheduler_service._get_last_run(job_id, supabase=supabase)
    if last_run_dt:
        return str(last_run_dt.isoformat())
    return (datetime.now(UTC) - fallback_td).isoformat()


def fetch_qualified_leads_since(supabase: Any, since_iso: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """Shared SSOT query for high-intent qualified leads created since the given timestamp."""
    from src.server.repositories.base_repository import BaseRepository

    base_repo = BaseRepository(supabase)
    success, res_dict = base_repo.execute_query(
        supabase.table("leads")
        .select(
            "id, company_name, job_title, status, enrichment_score, source_job_url, "
            "identified_need, track, location, salary, contact_name, contact_phone, contact_email, "
            "company_website, company_employees, industry"
        )
        .eq("status", "qualified")
        .gt("created_at", since_iso)
        .order("enrichment_score", desc=True)
        .limit(limit),
        "Failed to fetch qualified leads",
    )
    rows = res_dict.get("data", []) if success and isinstance(res_dict, dict) else []
    return rows if isinstance(rows, list) else []


async def run_market_report() -> bool:
    """Triggering Bob (MarketBot) to draft the Daily Market Intelligence content task."""
    logger.info("✍️ Clockwork: Triggering Bob's Market Report...")
    log_patrol_event("bob_market_report", "start", "Bob market report started.")
    try:
        from src.server.schemas.blog_quality_settings import BlogQualityConfig
        from src.server.services.projects.task_service import task_service
        from src.server.services.prompt_service import prompt_service
        from src.server.services.scheduler.utils import get_default_project_id, load_scheduler_config
        from src.server.services.scheduler_service import scheduler_service
        from src.server.services.settings_service import load_settings_model

        supabase = get_supabase_client()
        scheduler_config = load_scheduler_config(supabase)
        fallback_td = timedelta(hours=scheduler_config.market_report_fallback_hours)
        last_run_dt = await scheduler_service._get_last_run("bob_market_report", supabase=supabase)
        last_run_time = last_run_dt.isoformat() if last_run_dt else (datetime.now(UTC) - fallback_td).isoformat()

        blog_config = load_settings_model(BlogQualityConfig, supabase)
        candidate_limit = max(1, blog_config.blog_candidate_fallback_limit)
        leads = fetch_qualified_leads_since(supabase, last_run_time, limit=max(5, candidate_limit))
        if not leads:
            log_patrol_event(
                "bob_market_report",
                "completed",
                "Bob market report completed (no new qualified leads).",
                details={"leads_count": 0, "task_created": False},
            )
            logger.info("✍️ Clockwork: No new qualified leads to report on. (Cycle logged)")
            return False

        focused_leads = leads[: max(1, blog_config.blog_focus_lead_limit)]
        cst = ZoneInfo(scheduler_config.system_timezone)
        lead_summary = format_lead_summary(focused_leads)
        prompt_tpl = prompt_service.get_prompt("LEADS_PATROL_PROMPT")
        task_title = f"Daily Market Intelligence ({datetime.now(cst).strftime('%Y-%m-%d')})"
        task_desc = prompt_tpl.format(lead_count=len(focused_leads), lead_summary=lead_summary)

        project_id = get_default_project_id(supabase, "Failed to find project for marketing task")
        if not project_id:
            logger.warning("Clockwork: No projects found to attach marketing task.")
            log_patrol_event(
                "bob_market_report",
                "error",
                "Bob market report failed: no project found.",
                details={"leads_count": len(focused_leads), "reason": "missing_project"},
                level="ERROR",
            )
            return False

        from src.server.services.shared_constants import TaskFeatureEnum

        success, tr = await task_service.create_task(
            project_id=project_id,
            title=task_title,
            description=task_desc,
            assignee_id=AgentUUIDs.MARKET_BOT,
            feature=TaskFeatureEnum.CONTENT_MARKETING.value,
        )
        if success:
            task_id = tr["task"]["id"]
            if len(leads) > 1 and candidate_limit > 1:
                try:
                    from src.server.repositories.base_repository import BaseRepository

                    candidates = [
                        {
                            "lead_id": str(lead.get("id") or "") or None,
                            "company_name": str(lead.get("company_name") or "目標企業"),
                            "description": prompt_tpl.format(lead_count=1, lead_summary=format_lead_summary([lead])),
                        }
                        for lead in leads[:candidate_limit]
                    ]
                    BaseRepository(supabase).execute_query(
                        supabase.table("archon_tasks").update({"metadata": {"candidate_leads": candidates}}).eq("id", task_id),
                        "Attach candidate_leads metadata to market report task",
                    )
                except Exception as meta_err:
                    logger.debug(f"Clockwork: Could not attach candidate_leads metadata: {meta_err}")
            log_patrol_event(
                "bob_market_report",
                "completed",
                f"Bob market report completed. Task {task_id} created.",
                details={"leads_count": len(focused_leads), "task_created": True, "task_id": task_id},
            )
            logger.info(f"✍️ Clockwork: Created Market Report task {task_id} (auto-enqueued).")
            return True
        err_msg = tr.get("error") if isinstance(tr, dict) else tr
        logger.warning(f"Clockwork: Failed to create market report task: {err_msg}")
        log_patrol_event(
            "bob_market_report",
            "error",
            "Bob market report failed to create task.",
            details={"leads_count": len(focused_leads), "reason": "task_create_failed"},
            level="ERROR",
        )
        return False
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Bob market report generation failed: %s", err_type)
        log_patrol_event(
            "bob_market_report",
            "error",
            f"Bob market report failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def check_and_resume_dag(scheduler: Any) -> None:
    """L2 模組化：檢查今日 leads 相關 DAG 的執行狀態，若遇當機則接力執行未完成的後游任務。"""
    from src.server.services.scheduler.utils import get_system_timezone

    tz = get_system_timezone()
    now_date = datetime.now(tz).date()

    alice_dt = await scheduler._get_last_run("alice_auto_fetch")
    alice_date = alice_dt.astimezone(tz).date() if alice_dt else None
    if alice_date != now_date:
        return

    radar_dt = await scheduler._get_last_run("alice_sales_radar")
    radar_date = radar_dt.astimezone(tz).date() if radar_dt else None
    if radar_date != now_date and hasattr(scheduler, "_run_alice_sales_radar"):
        logger.info("🔗 L2 DAG Catchup: Resuming 'alice_sales_radar'")
        scheduler._trigger_stateful_daily_event(scheduler._run_alice_sales_radar, "alice_sales_radar")

    bob_dt = await scheduler._get_last_run("bob_market_report")
    bob_date = bob_dt.astimezone(tz).date() if bob_dt else None
    if bob_date != now_date:
        logger.info("🔗 L2 DAG Catchup: Resuming 'bob_market_report'")
        scheduler._trigger_stateful_daily_event(scheduler._run_market_report, "bob_market_report")
