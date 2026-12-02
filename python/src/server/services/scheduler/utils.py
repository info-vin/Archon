"""
Shared DRY & SSOT utilities for Scheduler Jobs and Agent Task Routing.
"""

from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
