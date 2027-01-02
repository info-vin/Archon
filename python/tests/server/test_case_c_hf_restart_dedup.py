"""Case C isolated tests: prevent delayed GitHub schedule duplicate HF restart while preserving fault fallback."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvester_schedule_ssot import TAIPEI_TZ, parse_hf_restart_schedule_taipei  # noqa: E402


def test_case_c_hf_restart_workflow_has_concurrency_and_guard_while_keeping_schedule_ssot() -> None:
    """hf-restart.yml keeps single 21 23 * * * cron, adds concurrency cancel-in-progress: false, and gates restart on guard."""
    assert parse_hf_restart_schedule_taipei(_REPO_ROOT) == (7, 21)
    wf = (_REPO_ROOT / ".github/workflows/hf-restart.yml").read_text(encoding="utf-8")
    assert "concurrency:" in wf
    assert "cancel-in-progress: false" in wf
    assert "scripts/hf_restart_guard.py" in wf
    assert "steps.restart-guard.outputs.should_restart == 'true'" in wf


@pytest.mark.asyncio
async def test_case_c_guard_skips_delayed_schedule_after_0721_dispatch_across_utc_boundary() -> None:
    """Mini 07:21 Taipei dispatch (23:21 UTC Jan 1) succeeded -> delayed 11:31 Taipei schedule (03:31 UTC Jan 2) MUST skip restart."""
    from scripts.hf_restart_guard import evaluate_hf_restart_guard

    now_taipei = datetime(2027, 1, 2, 11, 31, 0, tzinfo=TAIPEI_TZ)

    def gh_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/runs"):
            return httpx.Response(200, json={"workflow_runs": [
                {"id": 9002, "event": "schedule", "status": "in_progress", "conclusion": None, "created_at": "2027-01-02T03:31:00Z"},
                {"id": 9001, "event": "workflow_dispatch", "display_title": "HF Restart (mini-2027-01-02-abcd1234)", "status": "completed", "conclusion": "success", "created_at": "2027-01-01T23:21:05Z"},
            ]})
        assert "/9001/" in req.url.path
        return httpx.Response(200, json={"jobs": [{
            "id": 501,
            "name": "manage-space",
            "status": "completed",
            "conclusion": "success",
            "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2027-01-01T23:21:12Z"}],
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c:
        decision = await evaluate_hf_restart_guard(
            event_name="schedule",
            repo="info-vin/Archon",
            current_run_id=9002,
            github_token="ghs_test",
            now_wall=now_taipei,
            gh_client=gh_c,
        )
    assert decision["should_restart"] is False
    assert decision["matched_run_id"] == 9001


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["no_prior_run_today", "prior_dispatch_failed_restart", "workflow_dispatch_event"])
async def test_case_c_guard_preserves_fault_fallback_and_allows_dispatch(scenario: str) -> None:
    """When mini is offline, prior dispatch failed Perform Action, or event is workflow_dispatch, restart MUST proceed."""
    from scripts.hf_restart_guard import evaluate_hf_restart_guard

    now_taipei = datetime(2027, 1, 2, 11, 31, 0, tzinfo=TAIPEI_TZ)

    def gh_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/runs"):
            if scenario == "no_prior_run_today":
                return httpx.Response(200, json={"workflow_runs": [
                    {"id": 9100, "event": "schedule", "status": "in_progress", "conclusion": None, "created_at": "2027-01-02T03:31:00Z"},
                    {"id": 8999, "event": "workflow_dispatch", "status": "completed", "conclusion": "success", "created_at": "2026-12-31T23:21:05Z"},
                ]})
            return httpx.Response(200, json={"workflow_runs": [
                {"id": 9102, "event": "schedule", "status": "in_progress", "conclusion": None, "created_at": "2027-01-02T03:31:00Z"},
                {"id": 9101, "event": "workflow_dispatch", "status": "completed", "conclusion": "failure", "created_at": "2027-01-01T23:21:05Z"},
            ]})
        return httpx.Response(200, json={"jobs": [{
            "id": 601,
            "name": "manage-space",
            "status": "completed",
            "conclusion": "failure",
            "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "failure", "completed_at": "2027-01-01T23:21:12Z"}],
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c:
        decision = await evaluate_hf_restart_guard(
            event_name="workflow_dispatch" if scenario == "workflow_dispatch_event" else "schedule",
            repo="info-vin/Archon",
            current_run_id=9102,
            github_token="ghs_test",
            now_wall=now_taipei,
            gh_client=gh_c,
        )
    assert decision["should_restart"] is True


@pytest.mark.asyncio
async def test_case_c_guard_github_api_error_uses_hf_health_started_at_fallback() -> None:
    """When GitHub API is unavailable, fresh HF /health started_at skips duplicate restart while stale/503 allows fallback restart."""
    from scripts.hf_restart_guard import evaluate_hf_restart_guard

    now_taipei = datetime(2027, 1, 2, 11, 31, 0, tzinfo=TAIPEI_TZ)
    gh_err = httpx.MockTransport(lambda _r: httpx.Response(503))

    hf_fresh = httpx.MockTransport(lambda _r: httpx.Response(200, json={"ready": True, "started_at": "2027-01-01T23:22:30+00:00"}))
    async with httpx.AsyncClient(transport=gh_err) as gh_c, httpx.AsyncClient(transport=hf_fresh) as hf_c:
        d_skip = await evaluate_hf_restart_guard(
            event_name="schedule", repo="info-vin/Archon", current_run_id=9201,
            github_token="ghs_test", now_wall=now_taipei, gh_client=gh_c, hf_client=hf_c,
        )
    assert d_skip["should_restart"] is False

    hf_stale = httpx.MockTransport(lambda _r: httpx.Response(200, json={"ready": True, "started_at": "2026-12-31T23:22:30+00:00"}))
    async with httpx.AsyncClient(transport=gh_err) as gh_c, httpx.AsyncClient(transport=hf_stale) as hf_c:
        d_run = await evaluate_hf_restart_guard(
            event_name="schedule", repo="info-vin/Archon", current_run_id=9202,
            github_token="ghs_test", now_wall=now_taipei, gh_client=gh_c, hf_client=hf_c,
        )
    assert d_run["should_restart"] is True
