"""
Patrol Jobs for Scheduler
Handles system health, log monitoring, and cleanup.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

import httpx

from src.server.config.logfire_config import get_logger
from src.server.services.scheduler.utils import (
    create_and_dispatch_system_task,
    get_system_timezone,
    load_scheduler_config,
    log_patrol_event,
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

        if not load_scheduler_config().auto_repair_dispatch_enabled:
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


WEB_UI_HEALTH_URLS: tuple[str, ...] = (
    "https://archon-jet.vercel.app/",
    "https://archon-enduser.vercel.app/",
)
WEB_UI_HEALTH_TIMEOUT_SECONDS = 10.0
WEB_UI_HEALTH_MAX_RETRIES = 5
WEB_UI_HEALTH_INITIAL_DELAY_SECONDS = 2.0
UI_HEALTH_ALERT_REPOSITORY = "info-vin/Archon"
UI_HEALTH_ALERT_RUN_URL = "n/a (backend scheduler)"
UI_HEALTH_ALERT_EVENT = "scheduler"


@dataclass(frozen=True)
class WebHealthCheckResult:
    """Outcome of one URL probe after retries are exhausted."""

    url: str
    ok: bool
    detail: str


def format_web_ui_health_failure_message(*, repository: str, run_url: str, event: str) -> str:
    """Same Telegram text as .github/workflows/ui-health-check.yml."""
    return (
        "🚨 Archon Web UI Health Check Failed!\n"
        "\n"
        f"- Repository: {repository}\n"
        f"- Action Run URL: {run_url}\n"
        f"- Event: {event}\n"
        "\n"
        "Please check Vercel deployments and backend status immediately."
    )


async def _probe_url(client: httpx.AsyncClient, url: str, timeout: float) -> str | None:
    """Return None on HTTP 200. Otherwise a short failure detail. Does not retry."""
    try:
        response = await client.get(url, timeout=timeout)
    except httpx.TimeoutException:
        return "timeout"
    except httpx.HTTPError as exc:
        return f"request error: {type(exc).__name__}"
    if response.status_code != 200:
        return f"status {response.status_code}"
    return None


async def _check_one_url(
    client: httpx.AsyncClient,
    url: str,
    pause: Callable[[float], Awaitable[None]],
    max_retries: int,
    initial_delay: float,
    timeout: float,
) -> WebHealthCheckResult:
    """Probe one URL with exponential backoff. max_retries is the number of retries after the first attempt."""
    delay = initial_delay
    detail = "unknown"
    for attempt in range(max_retries + 1):
        detail = await _probe_url(client, url, timeout) or ""
        if not detail:
            logger.info("✅ Health check successful for %s", url)
            return WebHealthCheckResult(url=url, ok=True, detail="200")
        if attempt < max_retries:
            await pause(delay)
            delay *= 2
    logger.error("❌ Health check failed for %s: %s", url, detail)
    return WebHealthCheckResult(url=url, ok=False, detail=detail)


async def check_web_ui_health(
    urls: Sequence[str] = WEB_UI_HEALTH_URLS,
    *,
    max_retries: int = WEB_UI_HEALTH_MAX_RETRIES,
    initial_delay: float = WEB_UI_HEALTH_INITIAL_DELAY_SECONDS,
    timeout: float = WEB_UI_HEALTH_TIMEOUT_SECONDS,
) -> list[WebHealthCheckResult]:
    """GET each UI URL with async httpx. Retries use asyncio.sleep and do not block the event loop."""
    async with httpx.AsyncClient() as client:
        checked = await asyncio.gather(
            *(
                _check_one_url(
                    client,
                    url,
                    asyncio.sleep,
                    max_retries,
                    initial_delay,
                    timeout,
                )
                for url in urls
            )
        )
    return list(checked)


async def run_ui_health_check() -> bool:
    """Hourly Vercel UI probe. Writes archon_logs for every finished or crashed run.

    Returns False only when the probe itself crashes, so Clockwork can retry it.
    A site that is down is a finished run: one Telegram alert is sent and LAST_RUN advances,
    so a restart does not send the same alert again before the next hour.
    """
    log_patrol_event("ui_health_check", "start", "Web UI health check started.")
    try:
        results = await check_web_ui_health()
    except Exception as exc:
        err_type = type(exc).__name__
        logger.error("Clockwork: Web UI health check crashed: %s", err_type)
        log_patrol_event(
            "ui_health_check",
            "error",
            f"Web UI health check crashed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False

    failed = [item for item in results if not item.ok]
    if failed:
        log_patrol_event(
            "ui_health_check",
            "error",
            "Web UI health check failed.",
            details={"failures": [{"url": item.url, "detail": item.detail} for item in failed]},
            level="ERROR",
        )
        from src.server.services.system.telegram_service import telegram_service

        await telegram_service.send_message(
            format_web_ui_health_failure_message(
                repository=UI_HEALTH_ALERT_REPOSITORY,
                run_url=UI_HEALTH_ALERT_RUN_URL,
                event=UI_HEALTH_ALERT_EVENT,
            )
        )
        return True

    log_patrol_event(
        "ui_health_check",
        "completed",
        "Web UI health check passed.",
        details={"urls": [item.url for item in results]},
    )
    return True
