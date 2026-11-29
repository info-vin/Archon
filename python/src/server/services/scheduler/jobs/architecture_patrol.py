"""
Weekly architecture patrol.

The Friday job reads scripts/baselines/health_baseline.json. It does not run
mypy. A missing or unreadable baseline still becomes a task that states why.
"""

import json
import sys
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.server.config.logfire_config import get_logger

logger = get_logger(__name__)

JSON_MARKER = "--- backend-type-health-json ---"


def judge_error_delta(current_errors: int, baseline_errors: int | None) -> str:
    """Return increased, unchanged, decreased, or no_baseline."""
    if baseline_errors is None:
        return "no_baseline"
    if current_errors > baseline_errors:
        return "increased"
    if current_errors < baseline_errors:
        return "decreased"
    return "unchanged"


def parse_type_health_output(text: str) -> dict[str, Any]:
    """Parse the machine-readable JSON block from backend_type_health output."""
    if JSON_MARKER not in text:
        raise ValueError(f"type health output is missing the {JSON_MARKER} marker")
    raw = text.split(JSON_MARKER, 1)[1].strip()
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("type health JSON must be an object")
    total = report.get("total")
    if not isinstance(total, dict) or not isinstance(total.get("errors"), int):
        raise ValueError("type health JSON is missing integer total.errors")
    return report


def format_type_health_headline(report: dict[str, Any]) -> str:
    """Describe the error count against the baseline. No health percentage."""
    total = report["total"]
    current = int(total["errors"])
    baseline = total.get("baseline_errors")
    baseline_errors = baseline if isinstance(baseline, int) else None
    status = judge_error_delta(current, baseline_errors)
    if status == "increased" and baseline_errors is not None:
        headline = f"合計 {current} errors，基準 {baseline_errors}，增加 {current - baseline_errors}。"
    elif status == "unchanged":
        headline = f"合計 {current} errors，基準 {baseline_errors}，持平。"
    elif status == "decreased" and baseline_errors is not None:
        headline = f"合計 {current} errors，基準 {baseline_errors}，減少 {baseline_errors - current}。"
    else:
        headline = f"合計 {current} errors，沒有基準可比較。"

    partitions = report.get("partitions")
    if isinstance(partitions, list):
        increased = [
            f"{item.get('name')} +{item.get('delta')}"
            for item in partitions
            if isinstance(item, dict) and isinstance(item.get("delta"), int) and item["delta"] > 0
        ]
        if increased:
            headline += " 分區變多：" + "、".join(increased) + "。"
    return headline


def build_architecture_audit_text(rendered: str) -> tuple[str, dict[str, Any]]:
    report = parse_type_health_output(rendered)
    headline = format_type_health_headline(report)
    total = report["total"]
    baseline = total.get("baseline_errors")
    verdict = {
        "status": judge_error_delta(int(total["errors"]), baseline if isinstance(baseline, int) else None),
        "errors": int(total["errors"]),
        "baseline_errors": baseline if isinstance(baseline, int) else None,
    }
    text = f"本週後端型別掃描（mypy src --disallow-untyped-defs）已完成。\n{headline}\n\n{rendered}"
    return text, verdict


def format_type_health_failure(exc: BaseException) -> str:
    """Describe a Friday patrol failure without hiding the exception."""
    return "後端型別巡檢失敗，正式環境沒有執行 mypy。\n" f"錯誤原因：{type(exc).__name__}: {exc}"


def _load_backend_type_health() -> Any:
    from src.server.services.scheduler.utils import resolve_project_root

    project_root = resolve_project_root("scripts/backend_type_health.py")
    scripts_dir = str(project_root / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import backend_type_health

    return backend_type_health


async def _file_type_health_task(task_desc: str) -> None:
    from src.server.services.agent_service import agent_service
    from src.server.services.projects.task_service import task_service
    from src.server.services.scheduler.utils import get_default_project_id
    from src.server.services.shared_constants import AI_AGENT_ROLES
    from src.server.utils import get_supabase_client

    cst = ZoneInfo("Asia/Taipei")
    task_title = f"[Weekly] Architecture Type Health ({datetime.now(cst).strftime('%Y-%m-%d')})"
    supabase = get_supabase_client()
    project_id = get_default_project_id(supabase, "Failed to find project for architecture health task")
    if not project_id:
        logger.error("Clockwork: No projects found. Type health report was not filed. %s", task_desc)
        raise RuntimeError("No project found for the architecture type health task")

    success, task_result = await task_service.create_task(
        project_id=project_id,
        title=task_title,
        description=task_desc,
        assignee_id=AI_AGENT_ROLES.get("DevBot (Engineering)") or "ai-dev-bot",
    )
    if not success:
        logger.error("Clockwork: create_task failed. Report: %s", task_desc)
        raise RuntimeError(f"Failed to create the architecture type health task: {task_result}")

    logger.info("🏛️ Clockwork: Created Architecture Type Health task %s.", task_result["task"]["id"])
    await agent_service.run_agent_task(task_id=task_result["task"]["id"], agent_id=task_result["task"]["assignee_id"])


async def run_architecture_health_audit() -> dict[str, Any]:
    """File the weekly type-health task from the shipped baseline. Does not run mypy."""
    logger.info("🏛️ Clockwork: Starting Architecture Type Health Audit...")
    verdict: dict[str, Any]
    try:
        health = _load_backend_type_health()
        described = health.describe_production_baseline(health.load_production_baseline())
        task_desc = str(described[0])
        raw_verdict = described[1]
        if not isinstance(raw_verdict, dict):
            raise TypeError("baseline verdict must be a dict")
        verdict = {
            "status": raw_verdict.get("status"),
            "errors": raw_verdict.get("errors"),
            "baseline_errors": raw_verdict.get("baseline_errors"),
            "source_commit": raw_verdict.get("source_commit"),
            "measured_at": raw_verdict.get("measured_at"),
        }
    except Exception as exc:
        logger.error("Architecture type health audit could not read its baseline: %s", exc, exc_info=True)
        task_desc = format_type_health_failure(exc)
        verdict = {
            "status": "error",
            "errors": None,
            "baseline_errors": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
    await _file_type_health_task(task_desc)
    return verdict
