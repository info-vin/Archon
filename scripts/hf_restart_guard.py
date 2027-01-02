#!/usr/bin/env python3
"""Stdlib-only guard preventing delayed GitHub schedule runs from duplicating today's HF restart.

Preserves fault fallback: if no prior run in today's Asia/Taipei schedule window succeeded at
``Perform Action`` (e.g., Mac mini offline or prior dispatch failed), returns ``should_restart=true``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvester_schedule_ssot import (  # noqa: E402
    SCHEDULE_SKEW_MINUTES,
    TAIPEI_TZ,
    parse_hf_restart_schedule_taipei,
    parse_iso_utc,
    validate_restart_step_success,
)

DEFAULT_WORKFLOW_FILE = "hf-restart.yml"
DEFAULT_JOB_NAME = "manage-space"
DEFAULT_STEP_NAME = "Perform Action"
DEFAULT_SPACE_URL = "https://chiawei6-myrmidon.hf.space"


async def _http_get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout_secs: float = 15.0,
    client: Any | None = None,
) -> tuple[int, Any]:
    if client is not None:
        resp = await client.get(url, headers=headers, timeout=timeout_secs)
        try:
            data = resp.json() if resp.status_code == 200 else None
        except ValueError:
            data = None
        return int(resp.status_code), data

    def _sync_get() -> tuple[int, Any]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_secs) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    return int(resp.status), json.loads(raw)
                except ValueError:
                    return int(resp.status), None
        except urllib.error.HTTPError as err:
            return int(err.code), None
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0, None

    return await asyncio.to_thread(_sync_get)


async def evaluate_hf_restart_guard(
    *,
    event_name: str,
    repo: str,
    current_run_id: int | None,
    github_token: str | None = None,
    workflow_file: str = DEFAULT_WORKFLOW_FILE,
    job_name: str = DEFAULT_JOB_NAME,
    step_name: str = DEFAULT_STEP_NAME,
    space_url: str = DEFAULT_SPACE_URL,
    now_wall: datetime | None = None,
    gh_client: Any | None = None,
    hf_client: Any | None = None,
) -> dict[str, Any]:
    """Decide whether this workflow run should restart HF Space or skip a duplicate schedule restart."""
    clean_event = (event_name or "").strip().lower()
    if clean_event != "schedule":
        return {"should_restart": True, "matched_run_id": None, "reason": f"event:{clean_event or 'unknown'}"}

    now_utc = (now_wall or datetime.now(UTC)).astimezone(UTC)
    taipei_day = now_utc.astimezone(TAIPEI_TZ).date()
    sched_h, sched_m = parse_hf_restart_schedule_taipei(_REPO_ROOT)
    min_created_taipei = datetime(
        taipei_day.year, taipei_day.month, taipei_day.day, sched_h, sched_m, tzinfo=TAIPEI_TZ
    ) - timedelta(minutes=SCHEDULE_SKEW_MINUTES)
    min_created_utc = min_created_taipei.astimezone(UTC)

    gh_headers = {"Accept": "application/vnd.github+json", "User-Agent": "Archon-HF-Restart-Guard"}
    if github_token:
        gh_headers["Authorization"] = f"Bearer {github_token}"

    gh_ok = False
    runs_url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/runs?per_page=20"
    status, payload = await _http_get_json(runs_url, headers=gh_headers, client=gh_client)
    if status == 200 and isinstance(payload, dict) and isinstance(payload.get("workflow_runs"), list):
        gh_ok = True
        candidates: list[tuple[datetime, int, dict[str, Any]]] = []
        for run in payload["workflow_runs"]:
            if not isinstance(run, dict):
                continue
            rid = run.get("id")
            if not isinstance(rid, int) or isinstance(rid, bool) or (current_run_id is not None and rid == current_run_id):
                continue
            if run.get("event") not in ("workflow_dispatch", "schedule"):
                continue
            created_utc = parse_iso_utc(run.get("created_at"), require_tz=True)
            if created_utc is None or created_utc > now_utc:
                continue
            created_taipei = created_utc.astimezone(TAIPEI_TZ)
            if created_taipei.date() == taipei_day and created_taipei >= min_created_taipei:
                candidates.append((created_utc, rid, run))

        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for created_utc, rid, run in candidates:
            jobs_url = f"https://api.github.com/repos/{repo}/actions/runs/{rid}/jobs?per_page=10"
            j_status, jobs_payload = await _http_get_json(jobs_url, headers=gh_headers, client=gh_client)
            if j_status != 200:
                gh_ok = False
                continue
            step_ok, completed_at, _, _ = validate_restart_step_success(
                jobs_payload,
                run=run,
                created_utc=created_utc,
                job_name=job_name,
                step_name=step_name,
                now_wall=now_utc,
            )
            if step_ok and completed_at is not None:
                return {
                    "should_restart": False,
                    "matched_run_id": rid,
                    "matched_event": run.get("event"),
                    "matched_completed_at": completed_at.isoformat(),
                    "reason": f"already_restarted_today_by_run:{rid}",
                }

    if gh_ok:
        return {
            "should_restart": True,
            "matched_run_id": None,
            "reason": f"fallback_no_prior_successful_restart_for_{taipei_day.isoformat()}",
        }

    # Secondary safety check when GitHub API is unavailable: check HF /health started_at
    health_status, health_body = await _http_get_json(
        f"{space_url.rstrip('/')}/health", headers={"User-Agent": "Archon-HF-Restart-Guard"}, client=hf_client
    )
    if health_status == 200 and isinstance(health_body, dict) and health_body.get("ready") is True:
        started_at = parse_iso_utc(health_body.get("started_at"), require_tz=True)
        if started_at is not None and min_created_utc <= started_at <= now_utc:
            return {
                "should_restart": False,
                "matched_run_id": None,
                "reason": f"hf_health_already_restarted_at:{started_at.isoformat()}",
            }

    return {
        "should_restart": True,
        "matched_run_id": None,
        "reason": "github_api_unavailable_fallback_restart",
    }


def _write_github_output(decision: dict[str, Any]) -> None:
    out_path = os.getenv("GITHUB_OUTPUT", "").strip()
    if not out_path:
        return
    with open(out_path, "a", encoding="utf-8") as fh:
        fh.write(f"should_restart={'true' if decision['should_restart'] else 'false'}\n")
        fh.write(f"reason={decision['reason']}\n")
        if decision.get("matched_run_id") is not None:
            fh.write(f"matched_run_id={decision['matched_run_id']}\n")


def main() -> int:
    event_name = os.getenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    repo = os.getenv("GITHUB_REPOSITORY", "info-vin/Archon")
    raw_run_id = os.getenv("GITHUB_RUN_ID", "").strip()
    current_run_id = int(raw_run_id) if raw_run_id.isdigit() else None
    github_token = os.getenv("GITHUB_TOKEN", "").strip() or None
    space_url = os.getenv("HF_SPACE_URL", DEFAULT_SPACE_URL).strip() or DEFAULT_SPACE_URL

    decision = asyncio.run(
        evaluate_hf_restart_guard(
            event_name=event_name,
            repo=repo,
            current_run_id=current_run_id,
            github_token=github_token,
            space_url=space_url,
        )
    )
    _write_github_output(decision)
    print(json.dumps(decision, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
