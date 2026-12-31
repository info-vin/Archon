"""Stdlib-only SSOT for Mac mini scheduled HF restart timing and readiness wait constants.

Kept strictly stdlib-only so ``mac_run_harvester.py`` remains runnable under ``python -IB``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
DEFAULT_HF_RESTART_WORKFLOW_RELPATH = Path(".github/workflows/hf-restart.yml")
DEFAULT_DISPATCH_REF = "dev/twins"
DEFAULT_HF_READY_SETTLE_SECS = 900.0
DEFAULT_SHUTDOWN_CUTOFF_TAIPEI = "12:50"
DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS = 1200.0
SCHEDULE_SKEW_MINUTES = 5
IN_FLIGHT_RUN_STATUSES = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})
RESTART_RUN_TITLE_PREFIX = "HF Restart ("


def format_restart_run_title(trigger_id: str) -> str:
    """Return the exact GitHub Actions display_title produced by hf-restart.yml for ``trigger_id``."""
    return f"{RESTART_RUN_TITLE_PREFIX}{trigger_id})"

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


def compute_hard_deadline_wall(
    start_wall: datetime,
    *,
    max_wait_secs: float | None,
    shutdown_cutoff_taipei: str | None,
    shutdown_safety_margin_secs: float,
) -> datetime | None:
    """Compute the earliest UTC wall-clock deadline from max wait and Taipei shutdown margin."""
    deadlines: list[datetime] = []
    if max_wait_secs is not None:
        deadlines.append(start_wall + timedelta(seconds=max_wait_secs))
    if shutdown_cutoff_taipei:
        hour, minute = parse_hhmm(shutdown_cutoff_taipei)
        st = start_wall.astimezone(TAIPEI_TZ)
        cutoff = datetime(st.year, st.month, st.day, hour, minute, tzinfo=TAIPEI_TZ) - timedelta(
            seconds=shutdown_safety_margin_secs
        )
        deadlines.append(cutoff.astimezone(timezone.utc))
    return min(deadlines) if deadlines else None


def is_probe_gap_exceeded(
    last_ok_wall: datetime | None, last_ok_mono: float | None, cur_wall: datetime, cur_mono: float, max_gap: float
) -> tuple[bool, float, float]:
    """Return whether wall/monotonic clock gap between readiness probes indicates sleep or stall."""
    if last_ok_wall is None or last_ok_mono is None:
        return False, 0.0, 0.0
    wall_gap, mono_gap = (cur_wall - last_ok_wall).total_seconds(), cur_mono - last_ok_mono
    return (wall_gap < 0.0 or wall_gap > max_gap or mono_gap < 0.0 or mono_gap > max_gap), wall_gap, mono_gap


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


def parse_iso_utc(raw: Any, *, require_tz: bool = True) -> datetime | None:
    """Parse an ISO-8601 timestamp into UTC; reject missing, invalid, or timezone-naive values by default."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None if require_tz else dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_rate_limit_delay_headers(
    headers: Mapping[str, str], now_wall: datetime, default_delay: float
) -> float:
    """Compute GitHub API rate-limit backoff delay from standard HTTP headers."""
    lowered = {k.lower(): v for k, v in headers.items()}
    retry_after = lowered.get("retry-after")
    if retry_after and retry_after.strip().isdigit():
        return max(default_delay, float(int(retry_after.strip())))
    reset_hdr = lowered.get("x-ratelimit-reset")
    if reset_hdr and reset_hdr.strip().isdigit():
        return max(default_delay, float(int(reset_hdr.strip())) - now_wall.timestamp() + 5.0)
    return max(default_delay, 300.0)


def _is_non_bool_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_optional_ts(
    obj: Mapping[str, Any],
    key: str,
    *,
    label: str,
    min_utc: datetime,
    max_utc: datetime,
) -> tuple[datetime | None, str | None]:
    if key not in obj or obj[key] is None:
        return None, None
    parsed = parse_iso_utc(obj[key], require_tz=True)
    if parsed is None:
        return None, f"{label} invalid or timezone-naive {key}"
    if parsed < min_utc:
        return None, f"contradictory {label} {key} ({parsed.isoformat()} < {min_utc.isoformat()})"
    if parsed > max_utc:
        return None, f"contradictory {label} {key} in future ({parsed.isoformat()} > {max_utc.isoformat()})"
    return parsed, None


def select_latest_today_schedule_run(
    payload: Any,
    *,
    taipei_day: date,
    min_created_taipei: datetime,
    now_wall: datetime,
    expected_trigger_id: str | None = None,
) -> tuple[dict[str, Any] | None, datetime | None, str, str]:
    """Select ONLY the latest matching restart run for ``taipei_day``; never fall back to an older run on failure."""
    raw_runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(raw_runs, list):
        return None, None, "github_error", "github runs missing workflow_runs"

    expected_event = "workflow_dispatch" if expected_trigger_id else "schedule"
    expected_title = format_restart_run_title(expected_trigger_id) if expected_trigger_id else None
    max_future_utc = now_wall.astimezone(timezone.utc)
    matching: list[tuple[datetime, int, dict[str, Any]]] = []
    for run in raw_runs:
        if not isinstance(run, dict):
            return None, None, "github_error", "github runs contains non-object entry"
        if run.get("event") != expected_event:
            continue
        if expected_title is not None and run.get("display_title") != expected_title:
            continue
        created_utc = parse_iso_utc(run.get("created_at"), require_tz=True)
        if created_utc is None:
            return None, None, "github_error", f"schedule run {run.get('id')!r} missing, invalid, or timezone-naive created_at"
        if created_utc > max_future_utc:
            return None, None, "github_error", f"schedule run {run.get('id')!r} contradictory future created_at ({created_utc.isoformat()})"
        created_taipei = created_utc.astimezone(TAIPEI_TZ)
        if created_taipei.date() == taipei_day and created_taipei >= min_created_taipei:
            run_id = run.get("id")
            if not _is_non_bool_int(run_id):
                return None, None, "github_error", f"schedule run has invalid id ({run_id!r})"
            matching.append((created_utc, run_id, run))

    if not matching:
        if expected_trigger_id:
            return None, None, "no_today_schedule", f"no workflow_dispatch run yet for trigger_id={expected_trigger_id}"
        return None, None, "no_today_schedule", f"no schedule run yet for Taipei day {taipei_day.isoformat()}"

    matching.sort(key=lambda item: (item[0], item[1]), reverse=True)
    created_utc, run_id, latest = matching[0]
    for opt_key in ("run_started_at", "updated_at"):
        _, ts_err = _validate_optional_ts(
            latest, opt_key, label=f"schedule run {run_id}", min_utc=created_utc, max_utc=max_future_utc
        )
        if ts_err is not None:
            return None, None, "github_error", ts_err

    status = str(latest.get("status") or "")
    if status in IN_FLIGHT_RUN_STATUSES:
        return latest, created_utc, "github_in_progress", f"latest schedule run {run_id} in progress (status={status})"
    if status != "completed":
        return None, None, "github_error", f"latest schedule run {run_id} incomplete (status={status!r})"
    if "conclusion" in latest and latest["conclusion"] != "success":
        return None, None, "github_error", f"latest schedule run {run_id} failed (conclusion={latest.get('conclusion')!r})"
    return latest, created_utc, "ok", "ok"


def validate_restart_step_success(
    jobs_payload: Any,
    *,
    run: Mapping[str, Any],
    created_utc: datetime,
    job_name: str,
    step_name: str,
    now_wall: datetime,
) -> tuple[bool, datetime | None, str, str]:
    """Verify the latest matching restart job & step succeeded with valid, timezone-aware, consistent timestamps."""
    jobs = jobs_payload.get("jobs") if isinstance(jobs_payload, dict) else None
    if not isinstance(jobs, list):
        return False, None, "github_error", "invalid jobs payload"
    max_future_utc = now_wall.astimezone(timezone.utc)

    matched_jobs: list[tuple[int, int, dict[str, Any]]] = []
    for idx, job in enumerate(jobs):
        if not isinstance(job, dict):
            return False, None, "github_error", "invalid jobs payload entry"
        if job_name and job.get("name") != job_name:
            continue
        jid = job.get("id")
        matched_jobs.append((jid if _is_non_bool_int(jid) else -1, idx, job))
    if not matched_jobs:
        return False, None, "github_error", f"job {job_name!r} not found"

    matched_jobs.sort(key=lambda item: (item[0], item[1]), reverse=True)
    job = matched_jobs[0][2]
    if "status" in job:
        j_status = str(job.get("status") or "")
        if j_status in IN_FLIGHT_RUN_STATUSES:
            return False, None, "github_in_progress", f"job {job_name!r} in progress (status={j_status})"
        if j_status != "completed":
            return False, None, "github_error", f"job {job_name!r} incomplete (status={j_status!r})"
    if "conclusion" in job and job["conclusion"] != "success":
        return False, None, "github_error", f"job {job_name!r} failed (conclusion={job.get('conclusion')!r})"

    job_started, err = _validate_optional_ts(job, "started_at", label="restart job", min_utc=created_utc, max_utc=max_future_utc)
    if err:
        return False, None, "github_error", err
    job_completed, err = _validate_optional_ts(
        job, "completed_at", label="restart job", min_utc=job_started or created_utc, max_utc=max_future_utc
    )
    if err:
        return False, None, "github_error", err

    steps = job.get("steps")
    if not isinstance(steps, list):
        return False, None, "github_error", f"job {job_name!r} missing steps list"
    matched_steps = [s for s in steps if isinstance(s, dict) and s.get("name") == step_name]
    if not matched_steps:
        return False, None, "github_error", f"step {step_name!r} not found"

    step = matched_steps[-1]
    s_status, s_conclusion = str(step.get("status") or ""), str(step.get("conclusion") or "")
    if s_status in IN_FLIGHT_RUN_STATUSES:
        return False, None, "github_in_progress", f"restart step in progress (status={s_status})"
    if s_status != "completed" or s_conclusion != "success":
        return False, None, "github_error", f"restart step status={s_status} conclusion={s_conclusion}"

    completed_at = parse_iso_utc(step.get("completed_at"), require_tz=True)
    if completed_at is None:
        return False, None, "github_error", "restart step missing, invalid, or timezone-naive completed_at"
    if completed_at < created_utc:
        return False, None, "github_error", f"contradictory restart timestamps (completed_at={completed_at.isoformat()} < created_at={created_utc.isoformat()})"
    if completed_at > max_future_utc:
        return False, None, "github_error", f"contradictory restart completed_at in future ({completed_at.isoformat()})"

    step_started, err = _validate_optional_ts(step, "started_at", label="restart step", min_utc=created_utc, max_utc=max_future_utc)
    if err:
        return False, None, "github_error", err
    if step_started is not None and completed_at < step_started:
        return False, None, "github_error", f"contradictory restart step timestamps (completed_at={completed_at.isoformat()} < started_at={step_started.isoformat()})"

    run_started = parse_iso_utc(run.get("run_started_at"), require_tz=True) if run.get("run_started_at") is not None else None
    if run_started is not None and completed_at < run_started:
        return False, None, "github_error", f"contradictory restart timestamps (completed_at={completed_at.isoformat()} < run_started_at={run_started.isoformat()})"
    if job_started is not None and completed_at < job_started:
        return False, None, "github_error", f"contradictory restart timestamps (completed_at={completed_at.isoformat()} < job_started_at={job_started.isoformat()})"
    if job_completed is not None and job_completed < completed_at:
        return False, None, "github_error", f"contradictory restart timestamps (job_completed_at={job_completed.isoformat()} < step completed_at={completed_at.isoformat()})"
    return True, completed_at, "ok", "ok"
