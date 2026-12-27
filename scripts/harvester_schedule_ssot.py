"""Stdlib-only SSOT for Mac mini scheduled HF restart timing and readiness wait constants.

Kept strictly stdlib-only so ``mac_run_harvester.py`` remains runnable under ``python -IB``.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
DEFAULT_HF_RESTART_WORKFLOW_RELPATH = Path(".github/workflows/hf-restart.yml")
DEFAULT_HF_READY_SETTLE_SECS = 900.0
DEFAULT_SHUTDOWN_CUTOFF_TAIPEI = "12:50"
DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS = 1200.0
SCHEDULE_SKEW_MINUTES = 5

_CRON_RE = re.compile(r"""^\s*- cron: ['"](\d+) (\d+) [*] [*] [*]['"]""", re.M)


def parse_hf_restart_schedule_taipei(repo_root: Path | None = None) -> tuple[int, int]:
    """Parse ``.github/workflows/hf-restart.yml`` UTC cron and return ``(hour, minute)`` in Asia/Taipei."""
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[1]
    workflow = (root / DEFAULT_HF_RESTART_WORKFLOW_RELPATH).read_text(encoding="utf-8")
    matches = _CRON_RE.findall(workflow)
    if len(matches) != 1:
        raise ValueError(f"Expected exactly 1 daily cron entry in {DEFAULT_HF_RESTART_WORKFLOW_RELPATH}, found {len(matches)}")
    minute_s, hour_s = matches[0]
    local_dt = datetime(2026, 1, 1, int(hour_s), int(minute_s), tzinfo=timezone.utc).astimezone(TAIPEI_TZ)
    return local_dt.hour, local_dt.minute


def parse_hhmm(value: str) -> tuple[int, int]:
    """Validate and parse an ``HH:MM`` 24-hour time string."""
    parts = value.strip().split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(f"Expected HH:MM cutoff time, got {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid HH:MM cutoff time: {value!r}")
    return hour, minute


def validate_finite_nonneg_float(name: str, value: float) -> float:
    """Reject booleans, NaN, inf, and negative values for timing parameters."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number, got {value!r}")
    fval = float(value)
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number, got {value!r}")
    return fval


def scheduled_run_env_overrides(argv: list[str]) -> dict[str, str]:
    """Return mandatory scheduled HF wait settings ONLY for LaunchAgent ``--run`` (never manual admin ops)."""
    if argv == ["--run"]:
        return {
            "HARVESTER_REQUIRE_HF_RESTART": "true",
            "HARVESTER_HF_READY_SETTLE_SECS": str(int(DEFAULT_HF_READY_SETTLE_SECS)),
            "HARVESTER_SHUTDOWN_CUTOFF_TAIPEI": DEFAULT_SHUTDOWN_CUTOFF_TAIPEI,
            "HARVESTER_SHUTDOWN_SAFETY_MARGIN_SECS": str(int(DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS)),
        }
    return {}
