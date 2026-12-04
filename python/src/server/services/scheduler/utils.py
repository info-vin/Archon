"""
Shared DRY & SSOT utilities for Scheduler Jobs and Agent Task Routing.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import ProjectConfig, SchedulerConfig
from src.server.services.shared_constants import AI_AGENT_ROLES, AgentUUIDs
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


def resolve_project_root(marker_rel_path: str = "scripts/backend_type_health.py") -> Path:
    """
    Multi-path detection (Host vs Docker) for finding project root files.
    """
    possible_roots = [
        Path.cwd(),
        Path.cwd().parent,
        Path("/app"),
        Path(__file__).resolve().parents[5],
        Path(__file__).resolve().parents[4],
    ]
    for root in possible_roots:
        if (root / marker_rel_path).exists():
            return root
    return Path.cwd() if Path.cwd().exists() else Path("/app")


def load_scheduler_config(supabase: Any = None) -> SchedulerConfig:
    """SSOT/DRY helper to load SchedulerConfig from SettingsService with safe defaults."""
    from src.server.services.settings_service import SettingsService

    try:
        raw_settings = SettingsService(supabase).get_all_settings()
        return SchedulerConfig.model_validate(raw_settings)
    except Exception:
        return SchedulerConfig()


def get_system_timezone(supabase: Any = None) -> ZoneInfo:
    """SSOT helper to resolve configured system timezone from SchedulerConfig."""
    tz_name = load_scheduler_config(supabase).system_timezone
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("Asia/Taipei")


async def create_and_dispatch_system_task(
    *,
    title: str,
    description: str,
    assignee_id: str | None = None,
    supabase: Any = None,
    error_context: str = "Fetch project for system task",
    raise_on_error: bool = False,
) -> str | None:
    """DRY helper to create a system task on the default project and dispatch its agent."""
    from src.server.services.agent_service import agent_service
    from src.server.services.projects.task_service import task_service

    client = supabase or get_supabase_client()
    project_id = get_default_project_id(client, error_context)
    if not project_id:
        if raise_on_error:
            raise RuntimeError(f"No project found ({error_context})")
        logger.warning(f"Clockwork: No projects found ({error_context}).")
        return None

    target_assignee = assignee_id or AgentUUIDs.DEV_BOT
    success, task_result = await task_service.create_task(
        project_id=project_id,
        title=title,
        description=description,
        assignee_id=target_assignee,
    )
    if not success:
        if raise_on_error:
            raise RuntimeError(f"Failed to create system task: {task_result}")
        logger.warning(f"Clockwork: Failed to create system task '{title}': {task_result}")
        return None

    task_id = str(task_result["task"]["id"])
    task_assignee = str(task_result["task"].get("assignee_id") or target_assignee)
    logger.info(f"🕒 Clockwork: Created system task {task_id}. Dispatching agent {task_assignee}...")
    await agent_service.run_agent_task(task_id=task_id, agent_id=task_assignee)
    return task_id


def get_default_project_id(supabase: Any = None, error_context: str = "Get default project ID") -> str | None:
    """
    SSOT/DRY helper to resolve the active default project ID from ProjectConfig or fallback to archon_projects.
    """
    from src.server.services.settings_service import SettingsService

    client = supabase or get_supabase_client()
    try:
        settings = SettingsService(client)
        config = ProjectConfig.model_validate(settings.get_all_settings())
        if config.default_business_project:
            return config.default_business_project
    except Exception:
        pass

    repo = BaseRepository(client)
    success, res = repo.execute_query(
        client.table("archon_projects").select("id").limit(1),
        error_context,
    )
    if success and isinstance(res.get("data"), list) and len(res["data"]) > 0:
        first_row = res["data"][0]
        if isinstance(first_row, dict) and first_row.get("id"):
            return str(first_row["id"])
    return None


def normalize_agent_identity(agent_id_or_name: str | None) -> tuple[str, str]:
    """
    Resolves any agent UUID or display name to (canonical_uuid, display_name) using AI_AGENT_ROLES SSOT.
    If not an AI agent in AI_AGENT_ROLES, returns (str(agent_id_or_name), str(agent_id_or_name)).
    """
    if not agent_id_or_name:
        return "", ""

    raw = str(agent_id_or_name).strip()
    for role_name, role_uuid in AI_AGENT_ROLES.items():
        if raw == role_uuid or raw == role_name:
            return role_uuid, role_name

    for role_name, role_uuid in AI_AGENT_ROLES.items():
        if role_name.startswith(raw) or raw in role_name:
            return role_uuid, role_name

    return raw, raw


def log_patrol_event(
    job_name: str,
    phase: str,
    message: str,
    details: dict[str, Any] | None = None,
    level: str = "INFO",
    supabase: Any = None,
) -> None:
    """Shared G3 structured scheduler lifecycle logging (start / completed / error) into archon_logs."""
    try:
        client = supabase or get_supabase_client()
        payload_details = {"job_name": job_name, "phase": phase, **(details or {})}
        BaseRepository(client).execute_query(
            client.table("archon_logs").insert(  # 合法
                {
                    "source": "clockwork-scheduler",
                    "level": level,
                    "message": message,
                    "details": payload_details,
                }
            ),
            f"Failed to log patrol {phase} for {job_name}",
        )
    except Exception as log_err:
        logger.warning(f"Failed to write G3 patrol log ({job_name}:{phase}): {log_err}")


async def update_last_run_flow(last_run_key: str, job_id: str, supabase: Any = None) -> None:
    """Persists the last run timestamp to the database."""
    try:
        from src.server.services.settings_service import SettingsService

        SettingsService(supabase).set_setting(last_run_key, datetime.now(UTC).isoformat())
    except Exception as e:
        logger.error(f"Scheduler: Failed to update last run for {job_id}: {e}")


async def get_last_run_flow(last_run_key: str, supabase: Any = None) -> datetime | None:
    """Retrieves the last run timestamp from the database."""
    try:
        from src.server.services.settings_service import SettingsService

        val = SettingsService(supabase).get_setting(last_run_key)
        if val:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
    except Exception:
        pass
    return None


async def should_run_daily_flow(
    job_id: str,
    trigger: CronTrigger | None,
    get_last_run_fn: Callable[[str], Awaitable[datetime | None]],
    now_fn: Callable[[Any], datetime] | None = None,
) -> tuple[bool, str]:
    """Check daily cron readiness and whether job already ran today."""
    tz = get_system_timezone()
    now_local = (now_fn or datetime.now)(tz)
    if trigger:
        try:
            target_hour = int(str(trigger.fields[5]))
            target_minute = int(str(trigger.fields[6]))
            if now_local.hour < target_hour or (now_local.hour == target_hour and now_local.minute < target_minute):
                return False, f"Time not reached (Target: {target_hour:02d}:{target_minute:02d})"
            target_days = str(trigger.fields[4]).lower()
            if target_days != "*":
                current_day_name = now_local.strftime("%a").lower()
                if current_day_name not in target_days:
                    return False, f"Not scheduled for {current_day_name} (Target: {target_days})"
        except Exception:
            pass
    last_run = await get_last_run_fn(job_id)
    if not last_run:
        return True, ""
    if last_run.astimezone(tz).date() >= now_local.date():
        return False, f"Already run today at {last_run.astimezone(tz).strftime('%H:%M:%S')}"
    return True, ""


async def should_run_scheduled_job_flow(
    job_id: str,
    trigger: BaseTrigger | None,
    get_last_run_fn: Callable[[str], Awaitable[datetime | None]],
    now_fn: Callable[[Any], datetime] | None = None,
) -> tuple[bool, str]:
    """Check interval/cron schedule readiness including 10% drift tolerance."""
    from src.server.config.config import get_config

    # Hugging Face sets SPACE_ID. alice_auto_fetch needs a residential IP.
    # ui_health_check must keep firing through the Space sleep window
    # (HF_SLEEP_START–HF_SLEEP_END) and must not alert from Space and local docker.
    if job_id in {"alice_auto_fetch", "ui_health_check"} and get_config().space_id is not None:
        return False, "Skipped in remote cloud environment"

    last_run = await get_last_run_fn(job_id)
    if not last_run:
        return True, ""

    tz = get_system_timezone()
    now_local = (now_fn or datetime.now)(tz)
    last_run_local = last_run.astimezone(tz)

    if isinstance(trigger, IntervalTrigger):
        min_interval = trigger.interval * 0.9
        if (now_local - last_run_local) < min_interval:
            next_expected = last_run_local + min_interval
            return False, f"Not reached next schedule {next_expected.strftime('%Y-%m-%d %H:%M:%S')}"
        return True, ""

    if trigger:
        try:
            next_expected = trigger.get_next_fire_time(last_run_local, last_run_local)
            if next_expected and now_local < next_expected:
                return False, f"Not reached next schedule {next_expected.strftime('%Y-%m-%d %H:%M:%S')}"
        except Exception:
            pass
    return True, ""


async def acquire_job_lease_flow(job_id: str, cooldown_secs: int = 120) -> bool:
    """Prevent near-simultaneous cross-instance runs (e.g. local + HF Space) via short lease key."""
    try:
        from src.server.services.settings_service import SettingsService

        svc = SettingsService()
        lease_key = f"SCHEDULER_LEASE_{job_id.upper()}"
        now_utc = datetime.now(UTC)
        raw = svc.get_setting(lease_key)
        if raw:
            lease_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if (now_utc - lease_dt).total_seconds() < cooldown_secs:
                return False
        svc.set_setting(lease_key, now_utc.isoformat())
    except Exception as e:
        logger.debug(f"Scheduler: Lease check skipped for {job_id}: {e}")
    return True
