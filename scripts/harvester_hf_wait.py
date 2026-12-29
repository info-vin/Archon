"""Scheduled Hugging Face restart verification, genuine readiness probe, and 900s settle wait."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from scripts.harvester_client import (
    ReceiptProbeAuthError,
    ReceiptProbeProtocolError,
    ReceiptProbeRateLimitError,
    ReceiptProbeUnavailableError,
    verify_receipt_protocol,
)
from scripts.harvester_schedule_ssot import (
    DEFAULT_HF_READY_SETTLE_SECS,
    DEFAULT_SHUTDOWN_CUTOFF_TAIPEI,
    DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS,
    SCHEDULE_SKEW_MINUTES,
    TAIPEI_TZ,
    parse_hf_restart_schedule_taipei,
    parse_hhmm,
    validate_finite_nonneg_float,
)

logger = logging.getLogger("grok_vm_lead_harvester")

DEFAULT_GITHUB_REPO = "info-vin/Archon"
DEFAULT_HF_RESTART_WORKFLOW = "hf-restart.yml"
DEFAULT_HF_RESTART_JOB_NAME = "manage-space"
DEFAULT_HF_RESTART_STEP_NAME = "Perform Action"
DEFAULT_GITHUB_POLL_INTERVAL_SECS = 180.0
DEFAULT_READY_RECHECK_INTERVAL_SECS = 60.0
DEFAULT_READY_POLL_DELAY_SECS = 15.0
PROBE_GAP_TOLERANCE_SECS = 30.0

_GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "Archon-Harvester"}
_IN_FLIGHT_RUN_STATUSES = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})


def _parse_iso_utc(raw: Any, *, require_tz: bool = False) -> datetime | None:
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
        return None if require_tz else dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _compute_hard_deadline_wall(
    start_wall: datetime,
    *,
    max_wait_secs: float | None,
    shutdown_cutoff_taipei: str | None,
    shutdown_safety_margin_secs: float,
) -> datetime | None:
    deadlines: list[datetime] = []
    if max_wait_secs is not None:
        deadlines.append(start_wall + timedelta(seconds=max_wait_secs))
    if shutdown_cutoff_taipei:
        hour, minute = parse_hhmm(shutdown_cutoff_taipei)
        st = start_wall.astimezone(TAIPEI_TZ)
        cutoff = datetime(st.year, st.month, st.day, hour, minute, tzinfo=TAIPEI_TZ) - timedelta(
            seconds=shutdown_safety_margin_secs
        )
        deadlines.append(cutoff.astimezone(UTC))
    return min(deadlines) if deadlines else None


def _parse_rate_limit_delay(resp: httpx.Response, now_wall: datetime, default_delay: float) -> float:
    retry_after = resp.headers.get("Retry-After")
    if retry_after and retry_after.strip().isdigit():
        return max(default_delay, float(int(retry_after.strip())))
    reset_hdr = resp.headers.get("X-RateLimit-Reset")
    if reset_hdr and reset_hdr.strip().isdigit():
        return max(default_delay, float(int(reset_hdr.strip())) - now_wall.timestamp() + 5.0)
    return max(default_delay, 300.0)


def _extract_restart_step_success(jobs_payload: Any, *, job_name: str, step_name: str) -> tuple[bool, datetime | None, str]:
    jobs = jobs_payload.get("jobs") if isinstance(jobs_payload, dict) else None
    if not isinstance(jobs, list):
        return False, None, "invalid jobs payload"
    for job in jobs:
        if not isinstance(job, dict) or (job_name and job.get("name") != job_name):
            continue
        for step in (job.get("steps") if isinstance(job.get("steps"), list) else []):
            if not isinstance(step, dict) or step.get("name") != step_name:
                continue
            status, conclusion = str(step.get("status") or ""), str(step.get("conclusion") or "")
            if status == "completed" and conclusion == "success":
                completed_at = _parse_iso_utc(step.get("completed_at"))
                return (True, completed_at, "ok") if completed_at else (False, None, "restart step missing completed_at")
            return False, None, f"restart step status={status} conclusion={conclusion}"
    return False, None, f"step {step_name!r} not found"


async def _find_today_restart_success(
    gh_client: httpx.AsyncClient, *, repo: str, workflow: str, taipei_day: date,
    min_created_taipei: datetime, job_name: str, step_name: str, now_wall: datetime, default_poll_delay: float,
) -> tuple[dict[str, Any] | None, float, str]:
    try:
        resp = await gh_client.get(
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs",
            params={"event": "schedule", "per_page": 10}, headers=_GITHUB_HEADERS, timeout=15.0,
        )
    except httpx.HTTPError as exc:
        return None, default_poll_delay, f"github runs error: {type(exc).__name__}"
    if resp.status_code in (403, 429):
        return None, _parse_rate_limit_delay(resp, now_wall, default_poll_delay), f"github rate-limited (HTTP {resp.status_code})"
    if resp.status_code != 200:
        return None, default_poll_delay, f"github runs HTTP {resp.status_code}"
    next_delay = _parse_rate_limit_delay(resp, now_wall, default_poll_delay) if resp.headers.get("X-RateLimit-Remaining") == "0" else default_poll_delay
    try:
        payload = resp.json()
    except ValueError:
        return None, next_delay, "github runs invalid JSON"
    raw_runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(raw_runs, list):
        return None, next_delay, "github runs missing workflow_runs"

    matching: list[tuple[datetime, dict[str, Any]]] = []
    for run in raw_runs:
        if not isinstance(run, dict) or run.get("event") != "schedule":
            continue
        created_utc = _parse_iso_utc(run.get("created_at"))
        if created_utc is None:
            continue
        created_taipei = created_utc.astimezone(TAIPEI_TZ)
        if created_taipei.date() == taipei_day and created_taipei >= min_created_taipei:
            matching.append((created_utc, run))
    if not matching:
        return None, next_delay, f"no schedule run yet for Taipei day {taipei_day.isoformat()}"

    matching.sort(key=lambda pair: pair[0], reverse=True)
    last_reason = "no succeeded restart step"
    for idx, (created_utc, run) in enumerate(matching):
        run_id = run.get("id")
        if not isinstance(run_id, int) or isinstance(run_id, bool):
            continue
        is_in_flight = str(run.get("status") or "") in _IN_FLIGHT_RUN_STATUSES
        try:
            jobs_resp = await gh_client.get(
                f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
                params={"per_page": 10}, headers=_GITHUB_HEADERS, timeout=15.0,
            )
        except httpx.HTTPError as exc:
            return None, next_delay, f"github jobs error: {type(exc).__name__}"
        if jobs_resp.status_code in (403, 429):
            return None, _parse_rate_limit_delay(jobs_resp, now_wall, default_poll_delay), f"github jobs rate-limited (HTTP {jobs_resp.status_code})"
        if jobs_resp.status_code != 200:
            return None, next_delay, f"github jobs HTTP {jobs_resp.status_code}"
        try:
            jobs_payload = jobs_resp.json()
        except ValueError:
            return None, next_delay, "github jobs invalid JSON"
        step_ok, completed_at, reason = _extract_restart_step_success(jobs_payload, job_name=job_name, step_name=step_name)
        if step_ok and completed_at is not None:
            return {"run_id": run_id, "created_at": created_utc.isoformat(), "restart_completed_at": completed_at.isoformat()}, 0.0, "ok"
        if idx == 0 and is_in_flight:
            return None, min(next_delay, 30.0), f"schedule run {run_id} in progress ({reason})"
        last_reason = f"schedule run {run_id} restart not succeeded ({reason})"
    return None, next_delay, last_reason


async def _check_hf_fully_ready(
    client: httpx.AsyncClient, api_url: str, internal_token: str, *, min_started_at: datetime | None = None
) -> tuple[datetime | None, str | None]:
    health_url = f"{api_url.rstrip('/')}/health"
    try:
        resp = await client.get(health_url, timeout=10.0)
    except httpx.HTTPError as exc:
        return None, f"health {type(exc).__name__}: {exc}"
    if resp.status_code in (401, 403):
        raise ReceiptProbeAuthError(f"HF health denied (HTTP {resp.status_code})")
    if resp.status_code != 200:
        return None, f"health HTTP {resp.status_code}"
    try:
        payload = resp.json()
    except ValueError:
        return None, "health invalid JSON"
    if not isinstance(payload, dict) or payload.get("ready") is not True or payload.get("schema_valid") is not True:
        return None, (
            f"health not ready (ready={payload.get('ready') if isinstance(payload, dict) else None}, "
            f"schema_valid={payload.get('schema_valid') if isinstance(payload, dict) else None})"
        )
    started_at = _parse_iso_utc(payload.get("started_at"), require_tz=True)
    if min_started_at is not None:
        if started_at is None:
            return None, "health missing, invalid, or timezone-naive started_at"
        if started_at < min_started_at:
            return None, f"health stale instance (started_at={started_at.isoformat()} < {min_started_at.isoformat()})"
    try:
        await verify_receipt_protocol(api_url, internal_token, http_client=client)
    except (ReceiptProbeAuthError, ReceiptProbeProtocolError):
        raise
    except (ReceiptProbeUnavailableError, ReceiptProbeRateLimitError, httpx.HTTPError, ValueError) as exc:
        return None, f"receipt probe not ready: {exc}"
    return started_at, None


def _assert_deadline_allows(hard_deadline_wall: datetime | None, now_wall: datetime, needed_secs: float, context: str) -> float | None:
    if hard_deadline_wall is None:
        return None
    remaining = (hard_deadline_wall - now_wall).total_seconds()
    if remaining <= needed_secs:
        raise TimeoutError(
            f"Cannot finish HF wait/settle ({needed_secs:.0f}s needed, {remaining:.0f}s left) "
            f"before cutoff deadline {hard_deadline_wall.astimezone(TAIPEI_TZ).isoformat()} ({context})"
        )
    return remaining


def _is_probe_gap_exceeded(
    last_ok_wall: datetime | None, last_ok_mono: float | None, cur_wall: datetime, cur_mono: float, max_gap: float
) -> tuple[bool, float, float]:
    if last_ok_wall is None or last_ok_mono is None:
        return False, 0.0, 0.0
    wall_gap, mono_gap = (cur_wall - last_ok_wall).total_seconds(), cur_mono - last_ok_mono
    return (wall_gap < 0.0 or wall_gap > max_gap or mono_gap < 0.0 or mono_gap > max_gap), wall_gap, mono_gap


def _validate_wait_params(
    *, require_today_restart: bool, settle_secs: float, github_poll_interval_secs: float,
    recheck_interval_secs: float, ready_poll_delay_secs: float, max_wait_secs: float | None,
    shutdown_safety_margin_secs: float,
) -> None:
    validate_finite_nonneg_float("settle_secs", settle_secs)
    if require_today_restart and settle_secs < DEFAULT_HF_READY_SETTLE_SECS:
        raise ValueError(f"Scheduled HF wait requires settle_secs >= {DEFAULT_HF_READY_SETTLE_SECS:.0f}, got {settle_secs!r}")
    for name, val in (("github_poll_interval_secs", github_poll_interval_secs), ("recheck_interval_secs", recheck_interval_secs), ("ready_poll_delay_secs", ready_poll_delay_secs)):
        if validate_finite_nonneg_float(name, val) <= 0.0:
            raise ValueError(f"{name} must be > 0")
    if max_wait_secs is not None:
        validate_finite_nonneg_float("max_wait_secs", max_wait_secs)
    validate_finite_nonneg_float("shutdown_safety_margin_secs", shutdown_safety_margin_secs)


async def wait_for_hf_ready_and_settle(
    api_url: str, internal_token: str, *,
    require_today_restart: bool = True, settle_secs: float = DEFAULT_HF_READY_SETTLE_SECS,
    github_repo: str = DEFAULT_GITHUB_REPO, restart_workflow: str = DEFAULT_HF_RESTART_WORKFLOW,
    restart_job_name: str = DEFAULT_HF_RESTART_JOB_NAME, restart_step_name: str = DEFAULT_HF_RESTART_STEP_NAME,
    github_poll_interval_secs: float = DEFAULT_GITHUB_POLL_INTERVAL_SECS,
    recheck_interval_secs: float = DEFAULT_READY_RECHECK_INTERVAL_SECS,
    ready_poll_delay_secs: float = DEFAULT_READY_POLL_DELAY_SECS,
    max_wait_secs: float | None = None, shutdown_cutoff_taipei: str | None = DEFAULT_SHUTDOWN_CUTOFF_TAIPEI,
    shutdown_safety_margin_secs: float = DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS,
    schedule_hour_taipei: int | None = None, schedule_minute_taipei: int | None = None,
    http_client: httpx.AsyncClient | None = None, github_http_client: httpx.AsyncClient | None = None,
    clock_fn: Callable[[], float] | None = None, wall_clock_fn: Callable[[], datetime] | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Wait for today's hf-restart.yml schedule restart success, then require continuous HF readiness for settle_secs."""
    _validate_wait_params(
        require_today_restart=require_today_restart, settle_secs=settle_secs,
        github_poll_interval_secs=github_poll_interval_secs, recheck_interval_secs=recheck_interval_secs,
        ready_poll_delay_secs=ready_poll_delay_secs, max_wait_secs=max_wait_secs,
        shutdown_safety_margin_secs=shutdown_safety_margin_secs,
    )
    if schedule_hour_taipei is None or schedule_minute_taipei is None:
        parsed_h, parsed_m = parse_hf_restart_schedule_taipei()
        sched_hour = parsed_h if schedule_hour_taipei is None else schedule_hour_taipei
        sched_min = parsed_m if schedule_minute_taipei is None else schedule_minute_taipei
    else:
        sched_hour, sched_min = schedule_hour_taipei, schedule_minute_taipei

    loop = asyncio.get_running_loop()
    now_mono = clock_fn or loop.time
    now_wall = wall_clock_fn or (lambda: datetime.now(UTC))
    do_sleep = sleep_fn or asyncio.sleep

    start_wall = now_wall().astimezone(UTC)
    taipei_day = start_wall.astimezone(TAIPEI_TZ).date()
    min_created_taipei = datetime(
        taipei_day.year, taipei_day.month, taipei_day.day, sched_hour, sched_min, tzinfo=TAIPEI_TZ
    ) - timedelta(minutes=SCHEDULE_SKEW_MINUTES)
    hard_deadline_wall = _compute_hard_deadline_wall(
        start_wall, max_wait_secs=max_wait_secs, shutdown_cutoff_taipei=shutdown_cutoff_taipei,
        shutdown_safety_margin_secs=shutdown_safety_margin_secs,
    )
    restart_info: dict[str, Any] | None = None

    async def _run(hf_c: httpx.AsyncClient, gh_c: httpx.AsyncClient) -> dict[str, Any]:
        nonlocal restart_info
        if require_today_restart:
            while restart_info is None:
                cur_wall = now_wall().astimezone(UTC)
                _assert_deadline_allows(hard_deadline_wall, cur_wall, settle_secs, "before GitHub restart poll")
                found, next_delay, reason = await _find_today_restart_success(
                    gh_c, repo=github_repo, workflow=restart_workflow, taipei_day=taipei_day,
                    min_created_taipei=min_created_taipei, job_name=restart_job_name,
                    step_name=restart_step_name, now_wall=cur_wall, default_poll_delay=github_poll_interval_secs,
                )
                post_wall = now_wall().astimezone(UTC)
                remaining = _assert_deadline_allows(hard_deadline_wall, post_wall, settle_secs, "after GitHub restart poll")
                if found is not None:
                    restart_info = found
                    logger.info("Confirmed today's scheduled hf-restart.yml run %s (%s at %s)", found["run_id"], restart_step_name, found["restart_completed_at"])
                    break
                sleep_dur = min(next_delay, (remaining - settle_secs) if remaining is not None else next_delay)
                if sleep_dur <= 0:
                    raise TimeoutError(f"Cutoff deadline reached while waiting for today's hf-restart.yml ({reason})")
                logger.info("Waiting for today's scheduled hf-restart.yml (%s); next check in %.0fs", reason, sleep_dur)
                await do_sleep(sleep_dur)

        min_started_at = _parse_iso_utc(restart_info["restart_completed_at"], require_tz=True) if restart_info is not None else None
        if restart_info is not None and min_started_at is None:
            raise ValueError("restart_info missing valid timezone-aware restart_completed_at")

        instance: datetime | None = None
        ready_since: float | None = None
        last_ok_mono: float | None = None
        last_ok_wall: datetime | None = None
        last_requested_sleep = 0.0
        while True:
            pre_wall, pre_mono = now_wall().astimezone(UTC), now_mono()
            _assert_deadline_allows(hard_deadline_wall, pre_wall, 0.0, "before HF readiness probe")
            max_gap = max(last_requested_sleep, recheck_interval_secs) + PROBE_GAP_TOLERANCE_SECS
            if ready_since is not None:
                exceeded, wall_gap, mono_gap = _is_probe_gap_exceeded(last_ok_wall, last_ok_mono, pre_wall, pre_mono, max_gap)
                if exceeded:
                    logger.warning("Unverified sleep/probe gap (wall=%.1fs mono=%.1fs max=%.1fs); resetting %.0fs timer.", wall_gap, mono_gap, max_gap, settle_secs)
                    ready_since = last_ok_mono = last_ok_wall = None

            started_at, probe_error = await _check_hf_fully_ready(hf_c, api_url, internal_token, min_started_at=min_started_at)
            post_wall, post_mono = now_wall().astimezone(UTC), now_mono()
            _assert_deadline_allows(hard_deadline_wall, post_wall, 0.0, "after HF readiness probe")

            if probe_error is not None:
                if ready_since is not None:
                    logger.warning("HF readiness lost during settle (%s); resetting %.0fs timer.", probe_error, settle_secs)
                ready_since = last_ok_mono = last_ok_wall = None
                remaining = _assert_deadline_allows(hard_deadline_wall, post_wall, settle_secs, probe_error)
                sleep_dur = min(ready_poll_delay_secs, (remaining - settle_secs) if remaining is not None else ready_poll_delay_secs)
                if sleep_dur <= 0:
                    raise TimeoutError(f"Cutoff deadline reached while waiting for HF readiness ({probe_error})")
                last_requested_sleep = sleep_dur
                await do_sleep(sleep_dur)
                continue

            if ready_since is not None:
                exceeded, wall_gap, mono_gap = _is_probe_gap_exceeded(last_ok_wall, last_ok_mono, post_wall, post_mono, max_gap)
                if exceeded:
                    logger.warning("Probe stall/oversleep (wall=%.1fs mono=%.1fs max=%.1fs); resetting %.0fs timer.", wall_gap, mono_gap, max_gap, settle_secs)
                    ready_since = post_mono

            if ready_since is not None and instance != started_at:
                logger.warning("HF instance changed (%s -> %s), restarting timer", instance, started_at)
                ready_since = None
            instance = started_at
            if ready_since is None:
                ready_since = post_mono
                logger.info("HF verified ready (started_at=%s), starting %.0fs settle timer.", started_at, settle_secs)
            last_ok_mono, last_ok_wall = post_mono, post_wall

            elapsed = post_mono - ready_since
            if elapsed >= settle_secs:
                _assert_deadline_allows(hard_deadline_wall, now_wall().astimezone(UTC), 0.0, "before returning ready")
                return {
                    "restart_run_id": restart_info["run_id"] if restart_info else None,
                    "restart_completed_at": restart_info["restart_completed_at"] if restart_info else None,
                    "deadline": hard_deadline_wall,
                    "ready_since_mono": ready_since,
                    "waited_settle_secs": elapsed,
                }
            rem_settle = settle_secs - elapsed
            _assert_deadline_allows(hard_deadline_wall, post_wall, rem_settle, f"settling ({elapsed:.0f}/{settle_secs:.0f}s)")
            last_requested_sleep = min(recheck_interval_secs, rem_settle)
            await do_sleep(last_requested_sleep)

    if http_client is not None and github_http_client is not None:
        return await _run(http_client, github_http_client)
    async with (
        httpx.AsyncClient(timeout=15.0) if http_client is None else nullcontext(http_client)
    ) as hf_c, (
        httpx.AsyncClient(timeout=15.0) if github_http_client is None else nullcontext(github_http_client)
    ) as gh_c:
        return await _run(hf_c, gh_c)
