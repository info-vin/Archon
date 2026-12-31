"""Scheduled Hugging Face restart verification, genuine readiness probe, and 900s settle wait."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any, NoReturn

import httpx

from scripts.harvester_client import (
    ReceiptProbeAuthError,
    ReceiptProbeProtocolError,
    ReceiptProbeRateLimitError,
    ReceiptProbeUnavailableError,
    verify_receipt_protocol,
)
from scripts.harvester_github_dispatch import (
    build_github_headers,
    dispatch_hf_restart_workflow,
    make_trigger_id,
)
from scripts.harvester_schedule_ssot import (
    DEFAULT_DISPATCH_REF,
    DEFAULT_HF_READY_SETTLE_SECS,
    DEFAULT_SHUTDOWN_CUTOFF_TAIPEI,
    DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS,
    SCHEDULE_SKEW_MINUTES,
    TAIPEI_TZ,
    compute_hard_deadline_wall,
    is_probe_gap_exceeded,
    parse_hf_restart_schedule_taipei,
    parse_iso_utc,
    parse_rate_limit_delay_headers,
    select_latest_today_schedule_run,
    validate_finite_nonneg_float,
    validate_restart_step_success,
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


async def _find_today_restart_success(
    gh_client: httpx.AsyncClient, *, repo: str, workflow: str, taipei_day: date,
    min_created_taipei: datetime, job_name: str, step_name: str, now_wall: datetime, default_poll_delay: float,
    dispatch_token: str | None = None, expected_trigger_id: str | None = None,
) -> tuple[dict[str, Any] | None, float, str, str]:
    headers = build_github_headers(dispatch_token)
    event_filter = "workflow_dispatch" if expected_trigger_id else "schedule"
    try:
        resp = await gh_client.get(
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs",
            params={"event": event_filter, "per_page": 10}, headers=headers, timeout=15.0,
        )
    except httpx.HTTPError as exc:
        return None, default_poll_delay, "github_error", f"github runs error: {type(exc).__name__}"
    if resp.status_code in (403, 429):
        delay = parse_rate_limit_delay_headers(resp.headers, now_wall, default_poll_delay)
        return None, delay, "github_error", f"github rate-limited (HTTP {resp.status_code})"
    if resp.status_code != 200:
        return None, default_poll_delay, "github_error", f"github runs HTTP {resp.status_code}"
    rate_limited = resp.headers.get("X-RateLimit-Remaining") == "0"
    next_delay = parse_rate_limit_delay_headers(resp.headers, now_wall, default_poll_delay) if rate_limited else default_poll_delay
    try:
        payload = resp.json()
    except ValueError:
        return None, next_delay, "github_error", "github runs invalid JSON"

    latest_run, created_utc, category, reason = select_latest_today_schedule_run(
        payload, taipei_day=taipei_day, min_created_taipei=min_created_taipei,
        now_wall=now_wall, expected_trigger_id=expected_trigger_id,
    )
    if category == "github_in_progress":
        in_flight_delay = next_delay if rate_limited else min(next_delay, 30.0)
        return None, in_flight_delay, category, reason
    if category != "ok" or latest_run is None or created_utc is None:
        return None, next_delay, category, reason

    run_id = latest_run["id"]
    try:
        jobs_resp = await gh_client.get(
            f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
            params={"per_page": 10}, headers=headers, timeout=15.0,
        )
    except httpx.HTTPError as exc:
        return None, next_delay, "github_error", f"github jobs error: {type(exc).__name__}"
    if jobs_resp.status_code in (403, 429):
        delay = parse_rate_limit_delay_headers(jobs_resp.headers, now_wall, default_poll_delay)
        return None, delay, "github_error", f"github jobs rate-limited (HTTP {jobs_resp.status_code})"
    if jobs_resp.status_code != 200:
        return None, next_delay, "github_error", f"github jobs HTTP {jobs_resp.status_code}"
    if jobs_resp.headers.get("X-RateLimit-Remaining") == "0":
        rate_limited = True
        next_delay = max(next_delay, parse_rate_limit_delay_headers(jobs_resp.headers, now_wall, default_poll_delay))
    try:
        jobs_payload = jobs_resp.json()
    except ValueError:
        return None, next_delay, "github_error", "github jobs invalid JSON"

    step_ok, completed_at, step_cat, step_reason = validate_restart_step_success(
        jobs_payload, run=latest_run, created_utc=created_utc, job_name=job_name, step_name=step_name, now_wall=now_wall
    )
    if step_ok and completed_at is not None:
        return {"run_id": run_id, "created_at": created_utc.isoformat(), "restart_completed_at": completed_at.isoformat()}, 0.0, "ok", "ok"
    if step_cat == "github_in_progress":
        in_flight_delay = next_delay if rate_limited else min(next_delay, 30.0)
        return None, in_flight_delay, step_cat, f"schedule run {run_id} in progress ({step_reason})"
    return None, next_delay, "github_error", f"schedule run {run_id} restart not succeeded ({step_reason})"


async def _check_hf_fully_ready(
    client: httpx.AsyncClient, api_url: str, internal_token: str, *,
    min_started_at: datetime | None = None, now_wall: datetime | None = None,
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
    started_at = parse_iso_utc(payload.get("started_at"), require_tz=True)
    if min_started_at is not None:
        if started_at is None:
            return None, "health missing, invalid, or timezone-naive started_at"
        if started_at < min_started_at:
            return None, f"health stale instance (started_at={started_at.isoformat()} < {min_started_at.isoformat()})"
        if now_wall is not None and started_at > now_wall.astimezone(UTC):
            return None, f"health contradictory future started_at ({started_at.isoformat()} > {now_wall.astimezone(UTC).isoformat()})"
    try:
        await verify_receipt_protocol(api_url, internal_token, http_client=client)
    except (ReceiptProbeAuthError, ReceiptProbeProtocolError):
        raise
    except (ReceiptProbeUnavailableError, ReceiptProbeRateLimitError, httpx.HTTPError, ValueError) as exc:
        return None, f"receipt probe not ready: {exc}"
    return started_at, None


def _normalize_timeout_category(category: str) -> str:
    if category in ("no_today_schedule", "github_error", "hf_not_ready", "cutoff_reached"):
        return category
    return "github_error" if category == "github_in_progress" else "cutoff_reached"


def _raise_cutoff_timeout(category: str, msg: str) -> NoReturn:
    norm_cat = _normalize_timeout_category(category)
    logger.error("HF wait timed out [%s]: %s", norm_cat, msg)
    raise TimeoutError(msg)


def _assert_deadline_allows(
    hard_deadline_wall: datetime | None, now_wall: datetime, needed_secs: float, context: str, *, category: str
) -> float | None:
    if hard_deadline_wall is None:
        return None
    remaining = (hard_deadline_wall - now_wall).total_seconds()
    if remaining <= needed_secs:
        norm_cat = _normalize_timeout_category(category)
        msg = (
            f"Cannot finish HF wait/settle [{norm_cat}] ({needed_secs:.0f}s needed, {remaining:.0f}s left) "
            f"before cutoff deadline {hard_deadline_wall.astimezone(TAIPEI_TZ).isoformat()} (last_reason={context})"
        )
        _raise_cutoff_timeout(norm_cat, msg)
    return remaining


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
    dispatch_token: str | None = None, dispatch_ref: str = DEFAULT_DISPATCH_REF,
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
    hard_deadline_wall = compute_hard_deadline_wall(
        start_wall, max_wait_secs=max_wait_secs, shutdown_cutoff_taipei=shutdown_cutoff_taipei,
        shutdown_safety_margin_secs=shutdown_safety_margin_secs,
    )
    restart_info: dict[str, Any] | None = None

    async def _run(hf_c: httpx.AsyncClient, gh_c: httpx.AsyncClient) -> dict[str, Any]:
        nonlocal restart_info
        if require_today_restart:
            clean_token = (dispatch_token or "").strip() or None
            trigger_id = make_trigger_id(taipei_day) if clean_token else None
            dispatched, dispatch_ambiguous = trigger_id is None, False
            last_gh_cat, last_gh_reason = "cutoff_reached", "before first GitHub restart poll"
            while restart_info is None:
                cur_wall = now_wall().astimezone(UTC)
                _assert_deadline_allows(hard_deadline_wall, cur_wall, settle_secs, last_gh_reason, category=last_gh_cat)
                found: dict[str, Any] | None = None
                if not dispatched and clean_token and trigger_id and dispatch_ambiguous:
                    found, next_delay, gh_cat, reason = await _find_today_restart_success(
                        gh_c, repo=github_repo, workflow=restart_workflow, taipei_day=taipei_day,
                        min_created_taipei=min_created_taipei, job_name=restart_job_name,
                        step_name=restart_step_name, now_wall=cur_wall, default_poll_delay=github_poll_interval_secs,
                        dispatch_token=clean_token, expected_trigger_id=trigger_id,
                    )
                    if found is not None or gh_cat == "github_in_progress":
                        dispatched, dispatch_ambiguous = True, False
                if not dispatched and clean_token and trigger_id and found is None:
                    dispatched, next_delay, gh_cat, reason = await dispatch_hf_restart_workflow(
                        gh_c, repo=github_repo, workflow=restart_workflow, ref=dispatch_ref,
                        trigger_id=trigger_id, dispatch_token=clean_token, now_wall=cur_wall,
                        default_poll_delay=github_poll_interval_secs,
                    )
                    if dispatched:
                        logger.info("Dispatched hf-restart.yml workflow_dispatch trigger_id=%s ref=%s", trigger_id, dispatch_ref)
                        next_delay, gh_cat, reason = 15.0, "github_in_progress", "awaiting dispatched run"
                    elif "rate-limited" not in reason:
                        dispatch_ambiguous = True
                elif found is None:
                    found, next_delay, gh_cat, reason = await _find_today_restart_success(
                        gh_c, repo=github_repo, workflow=restart_workflow, taipei_day=taipei_day,
                        min_created_taipei=min_created_taipei, job_name=restart_job_name,
                        step_name=restart_step_name, now_wall=cur_wall, default_poll_delay=github_poll_interval_secs,
                        dispatch_token=clean_token, expected_trigger_id=trigger_id,
                    )
                post_wall = now_wall().astimezone(UTC)
                if found is not None:
                    restart_info = found
                    logger.info("Confirmed today's hf-restart.yml run %s (%s at %s)", found["run_id"], restart_step_name, found["restart_completed_at"])
                    _assert_deadline_allows(
                        hard_deadline_wall, post_wall, settle_secs,
                        f"confirmed restart run {found['run_id']}, insufficient time for {settle_secs:.0f}s settle",
                        category="cutoff_reached",
                    )
                    break
                last_gh_cat = _normalize_timeout_category(gh_cat)
                last_gh_reason = reason
                remaining = _assert_deadline_allows(
                    hard_deadline_wall, post_wall, settle_secs, last_gh_reason, category=last_gh_cat
                )
                sleep_dur = min(next_delay, (remaining - settle_secs) if remaining is not None else next_delay)
                if sleep_dur <= 0:
                    _raise_cutoff_timeout(
                        last_gh_cat,
                        f"Cutoff deadline reached [{last_gh_cat}] while waiting for today's hf-restart.yml (last_reason={last_gh_reason})",
                    )
                logger.info("Waiting for today's hf-restart.yml [%s] (%s); next check in %.0fs", last_gh_cat, reason, sleep_dur)
                await do_sleep(sleep_dur)

        min_started_at = parse_iso_utc(restart_info["restart_completed_at"], require_tz=True) if restart_info is not None else None
        if restart_info is not None and min_started_at is None:
            raise ValueError("restart_info missing valid timezone-aware restart_completed_at")

        instance: datetime | None = None
        ready_since: float | None = None
        last_ok_mono: float | None = None
        last_ok_wall: datetime | None = None
        last_requested_sleep = 0.0
        last_hf_cat = "cutoff_reached"
        last_hf_reason = "before first HF readiness probe"
        while True:
            pre_wall, pre_mono = now_wall().astimezone(UTC), now_mono()
            pre_cat = "cutoff_reached" if ready_since is not None else last_hf_cat
            pre_reason = "settling (before HF readiness probe)" if ready_since is not None else last_hf_reason
            _assert_deadline_allows(hard_deadline_wall, pre_wall, 0.0, pre_reason, category=pre_cat)
            max_gap = max(last_requested_sleep, recheck_interval_secs) + PROBE_GAP_TOLERANCE_SECS
            if ready_since is not None:
                exceeded, wall_gap, mono_gap = is_probe_gap_exceeded(last_ok_wall, last_ok_mono, pre_wall, pre_mono, max_gap)
                if exceeded:
                    logger.warning("Unverified sleep/probe gap (wall=%.1fs mono=%.1fs max=%.1fs); resetting %.0fs timer.", wall_gap, mono_gap, max_gap, settle_secs)
                    ready_since = last_ok_mono = last_ok_wall = None

            started_at, probe_error = await _check_hf_fully_ready(
                hf_c, api_url, internal_token, min_started_at=min_started_at, now_wall=pre_wall
            )
            post_wall, post_mono = now_wall().astimezone(UTC), now_mono()

            if probe_error is not None:
                if ready_since is not None:
                    logger.warning("HF readiness lost during settle (%s); resetting %.0fs timer.", probe_error, settle_secs)
                ready_since = last_ok_mono = last_ok_wall = None
                last_hf_cat, last_hf_reason = "hf_not_ready", probe_error
                _assert_deadline_allows(hard_deadline_wall, post_wall, 0.0, probe_error, category="hf_not_ready")
                remaining = _assert_deadline_allows(hard_deadline_wall, post_wall, settle_secs, probe_error, category="hf_not_ready")
                sleep_dur = min(ready_poll_delay_secs, (remaining - settle_secs) if remaining is not None else ready_poll_delay_secs)
                if sleep_dur <= 0:
                    _raise_cutoff_timeout(
                        "hf_not_ready",
                        f"Cutoff deadline reached [hf_not_ready] while waiting for HF readiness (last_reason={probe_error})",
                    )
                logger.info("Waiting for HF readiness [hf_not_ready] (%s); next check in %.0fs", probe_error, sleep_dur)
                last_requested_sleep = sleep_dur
                await do_sleep(sleep_dur)
                continue

            _assert_deadline_allows(hard_deadline_wall, post_wall, 0.0, "after HF readiness probe", category="cutoff_reached")
            if ready_since is not None:
                exceeded, wall_gap, mono_gap = is_probe_gap_exceeded(last_ok_wall, last_ok_mono, post_wall, post_mono, max_gap)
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
                _assert_deadline_allows(
                    hard_deadline_wall, now_wall().astimezone(UTC), 0.0, "before returning ready", category="cutoff_reached"
                )
                return {
                    "restart_run_id": restart_info["run_id"] if restart_info else None,
                    "restart_completed_at": restart_info["restart_completed_at"] if restart_info else None,
                    "deadline": hard_deadline_wall,
                    "ready_since_mono": ready_since,
                    "waited_settle_secs": elapsed,
                }
            rem_settle = settle_secs - elapsed
            _assert_deadline_allows(
                hard_deadline_wall, post_wall, rem_settle, f"settling ({elapsed:.0f}/{settle_secs:.0f}s)", category="cutoff_reached"
            )
            last_requested_sleep = min(recheck_interval_secs, rem_settle)
            await do_sleep(last_requested_sleep)

    if http_client is not None and github_http_client is not None:
        return await _run(http_client, github_http_client)
    hf_ctx = httpx.AsyncClient(timeout=15.0) if http_client is None else nullcontext(http_client)
    gh_ctx = httpx.AsyncClient(timeout=15.0) if github_http_client is None else nullcontext(github_http_client)
    async with hf_ctx as hf_c, gh_ctx as gh_c:
        return await _run(hf_c, gh_c)
