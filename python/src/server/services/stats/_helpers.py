"""Shared datetime parsing and SSOT constants for the stats package."""

from datetime import datetime
from typing import Any

DAYS_PER_MONTH_TO_WEEKS = 30.0 / 7.0  # ~4.2857 weeks in a 30-day window
HOURS_PER_SECOND = 3600.0
MIN_VELOCITY_HOURS = 0.1
MAX_VELOCITY_HOURS = 168.0
DEFAULT_ERROR_THRESHOLD = 10
DEFAULT_ACTION_LOG_VERSION = "v4.6.23"

AI_SCORE_RULES: dict[str, int] = {
    "base_score": 100,
    "short_word_threshold": 50,
    "short_word_penalty": 50,
    "medium_word_threshold": 200,
    "medium_word_penalty": 20,
    "returncode_penalty": 40,
    "lint_failed_penalty": 15,
    "missing_term_penalty": 10,
    "confidential_penalty": 50,
}

STATELESS_PATROL_JOBS: frozenset[str] = frozenset({"system_probe", "log_patrol", "task_dispatcher", "model_verification"})  # 合法
BIWEEKLY_JOBS: frozenset[str] = frozenset({"tech_debt_audit", "api_deprecation_scan"})  # 合法

WORK_START_HOUR = 9
WORK_END_HOUR = 18
DEFAULT_AVAILABILITY_HOURS: tuple[int, ...] = (9, 13, 16)
DEFAULT_FALLBACK_DATE = "2026-06-01"
DEFAULT_TAIPEI_OFFSET = "+08:00"

LEAD_JOB_CATEGORIES: dict[str, list[str]] = {
    "AI/ML": ["AI", "Machine Learning", "ML", "Deep Learning"],  # 合法
    "Data/Analytics": ["Data", "Analyst", "Statistics"],  # 合法
    "Engineering": ["Engineer", "Developer", "Backend", "Frontend", "Python"],  # 合法
    "Marketing/Sales": ["Marketing", "Sales", "Business", "Brand"],  # 合法
    "Management": ["Manager", "Director", "VP", "Lead"],  # 合法
}


def parse_iso_datetime(raw: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string (supporting trailing 'Z'), returning None on invalid input."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except Exception:
        return None


def calc_duration_hours(start_raw: Any, end_raw: Any) -> float | None:
    """Compute elapsed hours between two ISO-8601 timestamps, or None if either is invalid."""
    start = parse_iso_datetime(start_raw)
    end = parse_iso_datetime(end_raw)
    if start is None or end is None:
        return None
    return (end - start).total_seconds() / HOURS_PER_SECOND
