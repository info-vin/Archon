"""
Patrol Jobs for Scheduler
Handles system health, log monitoring, and cleanup.
"""

from datetime import UTC, datetime, time, timedelta
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.services.scheduler.utils import (
    create_and_dispatch_system_task,
    get_system_timezone,
    load_scheduler_config,
)

logger = get_logger(__name__)

AUTO_REPAIR_TITLE_PREFIX = "Auto-Repair: System Errors Detected"


def _get_log_patrol_cooldown_mins(supabase: Any) -> int:
    """Resolve Auto-Repair cooldown window (minutes) from SettingsService / SchedulerConfig SSOT."""
    return max(1, load_scheduler_config(supabase).log_patrol_cooldown_mins)


async def run_system_probe() -> None:
    """Triggering System Probe via HealthService."""
    logger.debug("🤖 Clockwork: Triggering System Probe via HealthService...")
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.health_service import HealthService
        from src.server.utils import get_supabase_client

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)

        health_service = HealthService()
        result = await health_service.check_rag_integrity()

        success = result.get("status") == "healthy"
        log_level = "INFO" if success else "ERROR"
        msg = "System Probe Passed" if success else "System Probe FAILED"

        if success:
            logger.debug(f"✅ Clockwork: {msg}")
            return

        logger.error(f"❌ Clockwork: {msg} | Details: {result.get('details', {})}")
        try:
            repo.execute_query(
                supabase.table("archon_logs").insert( # 合法
                    {"source": "clockwork-scheduler", "level": log_level, "message": msg, "details": result}
                ),
                "Log system probe"
            )
        except Exception as db_err:
            logger.error(f"❌ Clockwork: Failed to write to archon_logs: {db_err}")
    except Exception as outer_e:
        logger.error(f"💥 Clockwork: System Probe Crashed: {outer_e}")
        try:
            from src.server.utils import get_supabase_client

            error_message = f"System Probe Crashed: {str(outer_e)}"
            error_details = {"error": str(outer_e)}

            BaseRepository(get_supabase_client()).execute_query(
                get_supabase_client().table("archon_logs").insert( # 合法
                    {
                        "source": "clockwork-scheduler",
                        "level": "CRITICAL",
                        "message": error_message,
                        "details": error_details,
                    }
                ),
                "Log critical failure"
            )
        except Exception as inner_e:
            logger.error(f"Failed to log crash: {inner_e}")


async def run_log_patrol() -> None:
    """Scans logs for errors and dispatches DevBot."""
    logger.debug("👮 Clockwork: Starting Log Patrol...")
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.shared_constants import AI_AGENT_ROLES
        from src.server.utils import get_supabase_client

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)
        one_hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        success, res = repo.execute_query(
            supabase.table("archon_logs") # 合法
            .select("*")
            .eq("level", "ERROR")
            .gt("created_at", one_hour_ago)
            .limit(5),
            "Fetch error logs"
        )
        errors = res.get("data", []) if success else []
        if not errors:
            logger.debug("👮 Clockwork: No recent errors found. All systems nominal.")
            return

        if not load_scheduler_config(supabase).auto_repair_dispatch_enabled:
            logger.warning(
                f"🚨 Clockwork: Detected {len(errors)} errors (Auto-Repair workflow dispatch disabled via SSOT). "
                f"Latest: [{errors[0].get('source')}] {str(errors[0].get('message') or '')[:120]}"
            )
            return

        cooldown_mins = _get_log_patrol_cooldown_mins(supabase)
        cooldown_cutoff = (datetime.now(UTC) - timedelta(minutes=cooldown_mins)).isoformat()
        cooldown_ok, recent_res = repo.execute_query(
            supabase.table("archon_tasks")  # 合法
            .select("id,created_at")
            .ilike("title", f"{AUTO_REPAIR_TITLE_PREFIX}%")
            .gt("created_at", cooldown_cutoff)
            .limit(1),
            "Check recent auto-repair tasks",
        )
        recent_tasks = recent_res.get("data", []) if cooldown_ok and isinstance(recent_res, dict) else []
        if isinstance(recent_tasks, list) and len(recent_tasks) > 0:
            logger.info(
                f"⏭️ Clockwork: Skipping Auto-Repair task (cooldown {cooldown_mins}m active, existing task {recent_tasks[0].get('id')})."
            )
            return

        logger.info(f"👮 Clockwork: Detected {len(errors)} errors. Analyzing...")
        error_summary = "\n".join([f"- [{e['source']}] {e['message']}" for e in errors])
        task_title = f"{AUTO_REPAIR_TITLE_PREFIX} ({datetime.now(get_system_timezone(supabase)).strftime('%H:%M')})"

        from src.server.services.prompt_service import prompt_service
        prompt_template = prompt_service.get_prompt("SYS_ERROR_PATROL_PROMPT")
        task_desc = prompt_template.format(error_summary=error_summary)

        await create_and_dispatch_system_task(
            title=task_title,
            description=task_desc,
            assignee_id=AI_AGENT_ROLES.get("DevBot (Engineering)") or "ai-dev-bot",
            supabase=supabase,
            error_context="Get project ID",
        )
    except Exception as e:
        logger.error(f"💥 Clockwork: Log Patrol Failed: {e}")


def is_hf_awake() -> bool:
    """
    判斷當前時間是否在 HF 的上線視窗內。
    睡眠區間預設為台灣 17:58 ~ 07:20 (CST)。
    """
    cst_now = datetime.now(get_system_timezone())
    current_time = cst_now.time()

    config = load_scheduler_config()
    start_str = config.hf_sleep_start
    end_str = config.hf_sleep_end

    try:
        sh, sm = map(int, start_str.split(":"))
        eh, em = map(int, end_str.split(":"))
        sleep_start = time(sh, sm)
        sleep_end = time(eh, em)
    except Exception:
        sleep_start = time(17, 58)
        sleep_end = time(7, 20)

    if sleep_start <= sleep_end:
        if sleep_start <= current_time <= sleep_end:
            return False
    else:
        # Crosses midnight
        if current_time >= sleep_start or current_time <= sleep_end:
            return False

    return True
