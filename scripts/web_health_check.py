#!/usr/bin/env python3
"""Stdlib-only Web UI Health Check script for Vercel deployments.

Runs directly on built-in ``python3`` with zero third-party dependency install overhead,
retries transient HTTP 429/5xx and network/timeout blips, and reports trigger timing
honestly without claiming to solve external GitHub Actions cron delays or drops.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
SCHEDULED_MINUTE = 17
RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})

URLS: tuple[str, ...] = (
    "https://archon-jet.vercel.app/",
    "https://archon-enduser.vercel.app/",
)


def compute_offset_from_latest_minute_17(now_utc: datetime, *, scheduled_minute: int = SCHEDULED_MINUTE) -> float:
    """Return modulo offset (0..59.99 min) from the most recent ``:17`` boundary only.

    Note: modulo arithmetic cannot distinguish a multi-hour skipped cron from a same-hour lag;
    true multi-hour gaps require comparing consecutive successful run timestamps.
    """
    utc_dt = now_utc.astimezone(UTC)
    delta_mins = (utc_dt.minute - scheduled_minute) % 60
    return round(delta_mins + utc_dt.second / 60.0, 2)


def compute_consecutive_run_gap_minutes(previous_utc: datetime | None, current_utc: datetime) -> float | None:
    """Return elapsed minutes since a prior successful run timestamp when provided."""
    if previous_utc is None:
        return None
    return round((current_utc.astimezone(UTC) - previous_utc.astimezone(UTC)).total_seconds() / 60.0, 2)


def _default_opener(url: str, timeout_secs: float) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "Archon-UI-HealthCheck/2.0"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_secs) as resp:
        return int(resp.status)


def check_url(
    url: str,
    *,
    opener: Callable[[str, float], int] = _default_opener,
    timeout_secs: float = 10.0,
    max_retries: int = 4,
    initial_delay: float = 2.0,
    max_delay: float = 15.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Probe one URL with bounded exponential backoff on transient HTTP 429/5xx and network/timeout errors."""
    started = time.monotonic()
    last_status: int | None = None
    last_error: str | None = None
    total_attempts = max(1, max_retries + 1)

    for attempt in range(1, total_attempts + 1):
        try:
            code = opener(url, timeout_secs)
            last_status = code
            if code == 200:
                return {
                    "url": url,
                    "ok": True,
                    "status_code": code,
                    "attempts": attempt,
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
                    "error": None,
                }
            last_error = f"HTTP {code}"
            retryable = code in RETRYABLE_HTTP_STATUSES
        except urllib.error.HTTPError as err:
            last_status = int(err.code)
            last_error = f"HTTP {err.code}"
            retryable = last_status in RETRYABLE_HTTP_STATUSES
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_status = None
            last_error = f"{type(err).__name__}: {err}"
            retryable = True

        if attempt >= total_attempts or not retryable:
            break
        delay = min(max_delay, initial_delay * (2 ** (attempt - 1)))
        if delay > 0:
            sleep_fn(delay)

    return {
        "url": url,
        "ok": False,
        "status_code": last_status,
        "attempts": attempt,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        "error": last_error,
    }


def check_all_urls(
    urls: list[str] | tuple[str, ...] = URLS,
    *,
    opener: Callable[[str, float], int] = _default_opener,
    timeout_secs: float = 10.0,
    max_retries: int = 4,
    initial_delay: float = 2.0,
    max_delay: float = 15.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_utc: datetime | None = None,
    event_name: str | None = None,
    previous_success_utc: datetime | None = None,
) -> dict[str, Any]:
    """Probe all target URLs and return structured status + honest schedule timing diagnostics."""
    ts_utc = (now_utc or datetime.now(UTC)).astimezone(UTC)
    ev = (event_name if event_name is not None else os.getenv("GITHUB_EVENT_NAME", "")).strip()
    results = [
        check_url(
            url,
            opener=opener,
            timeout_secs=timeout_secs,
            max_retries=max_retries,
            initial_delay=initial_delay,
            max_delay=max_delay,
            sleep_fn=sleep_fn,
        )
        for url in urls
    ]
    is_sched = ev == "schedule"
    return {
        "ok": all(r["ok"] for r in results),
        "checked_at_utc": ts_utc.isoformat(),
        "checked_at_taipei": ts_utc.astimezone(TAIPEI_TZ).isoformat(),
        "event_name": ev or None,
        "run_id": os.getenv("GITHUB_RUN_ID", "").strip() or None,
        "offset_from_latest_minute_17_minutes": compute_offset_from_latest_minute_17(ts_utc) if is_sched else None,
        "offset_metric_note": (
            "Modulo offset relative to the most recent :17 boundary only; multi-hour skipped crons require consecutive run gap."
            if is_sched
            else None
        ),
        "minutes_since_previous_success": compute_consecutive_run_gap_minutes(previous_success_utc, ts_utc),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lightweight stdlib Web UI Health Check for Vercel deployments.")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-attempt HTTP timeout seconds.")
    parser.add_argument("--max-retries", type=int, default=4, help="Retry count on transient errors.")
    args = parser.parse_args(argv)
    report = check_all_urls(timeout_secs=args.timeout, max_retries=args.max_retries)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
