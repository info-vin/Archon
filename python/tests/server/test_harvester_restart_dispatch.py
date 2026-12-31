"""GitHub restart run validation, timestamp boundaries, and correlated workflow_dispatch tests."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.harvester_client import ReceiptProbeAuthError, ReceiptProbeProtocolError
from scripts.harvester_hf_wait import wait_for_hf_ready_and_settle
from scripts.harvester_schedule_ssot import TAIPEI_TZ, format_restart_run_title

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION


def _sim_clock_pair(start: datetime):
    wall, mono, sleeps = [start], [0.0], []

    async def sleep(seconds):
        sleeps.append(seconds)
        mono[0] += seconds
        wall[0] += timedelta(seconds=seconds)

    return wall, mono, sleeps, sleep


_OK_RECEIPT_JSON = {
    "protocol_version": RECEIPT_PROTOCOL_VERSION,
    "action": "trigger-downstream",
    "run_id": "protocol-probe",
    "batch_id": DOWNSTREAM_BATCH_ID,
    "status": "not_found",
    "response": None,
}


@pytest.mark.asyncio
@pytest.mark.parametrize("latest_case", ["failed_conclusion", "incomplete_status", "null_conclusion", "latest_job_failed"])
async def test_latest_github_run_failed_or_incomplete_never_falls_back_to_older_success(latest_case, caplog):
    caplog.set_level("ERROR", logger="grok_vm_lead_harvester")
    wall, mono, _, sleep = _sim_clock_pair(datetime(2026, 12, 29, 12, 12, 0, tzinfo=TAIPEI_TZ))
    older = {"id": 201, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-28T23:21:05Z"}
    latest_map = {
        "failed_conclusion": {"id": 202, "event": "schedule", "status": "completed", "conclusion": "failure", "created_at": "2026-12-29T00:00:00Z"},
        "incomplete_status": {"id": 202, "event": "schedule", "status": "stale", "conclusion": None, "created_at": "2026-12-29T00:00:00Z"},
        "null_conclusion": {"id": 202, "event": "schedule", "status": "completed", "conclusion": None, "created_at": "2026-12-29T00:00:00Z"},
        "latest_job_failed": {"id": 202, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-29T00:00:00Z"},
    }

    def gh_handler(req):
        if req.url.path.endswith("/runs"):
            return httpx.Response(200, json={"workflow_runs": [latest_map[latest_case], older]})
        if "/202/" in req.url.path and latest_case == "latest_job_failed":
            return httpx.Response(200, json={"jobs": [
                {"id": 10, "name": "manage-space", "status": "completed", "conclusion": "success", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T00:01:00Z"}]},
                {"id": 11, "name": "manage-space", "status": "completed", "conclusion": "failure", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "failure", "completed_at": "2026-12-29T00:02:00Z"}]},
            ]})
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-28T23:21:10Z"}]}]})

    hf_called = 0

    def hf_handler(_req):
        nonlocal hf_called
        hf_called += 1
        return httpx.Response(200, json={"ready": True, "schema_valid": True, "started_at": "2026-12-29T00:05:00+00:00"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(hf_handler)) as hf_c:
        with pytest.raises(TimeoutError, match=r"\[github_error\].*cutoff"):
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, http_client=hf_c, github_http_client=gh_c,
                clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
            )
    assert hf_called == 0 and any("[github_error]" in r.message and "202" in r.message for r in caplog.records)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ts_case",
    [
        "naive_created",
        "missing_created",
        "naive_completed",
        "completed_before_created",
        "future_completed",
        "future_completed_within_skew",
        "future_created_within_skew",
        "step_started_after_completed",
        "future_hf_started",
        "future_hf_started_within_skew",
    ],
)
async def test_rejects_missing_naive_and_contradictory_timestamps(ts_case):
    now_taipei = datetime(2026, 12, 29, 12, 12, 0, tzinfo=TAIPEI_TZ)
    wall, mono, _, sleep = _sim_clock_pair(now_taipei)

    def slightly_future() -> str:
        return (wall[0].astimezone(UTC) + timedelta(minutes=3)).isoformat()

    def gh_handler(req):
        if req.url.path.endswith("/runs"):
            created = {
                "naive_created": "2026-12-29T00:00:00",
                "missing_created": None,
                "future_created_within_skew": slightly_future(),
            }.get(ts_case, "2026-12-29T00:00:00Z")
            runs = [{"id": 302, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": created}]
            if ts_case in ("naive_created", "missing_created"):
                runs.append({"id": 301, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-28T23:21:05Z"})
            return httpx.Response(200, json={"workflow_runs": runs})
        step = {"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T00:01:00Z"}
        if ts_case == "naive_completed":
            step["completed_at"] = "2026-12-29T00:01:00"
        elif ts_case == "completed_before_created":
            step["completed_at"] = "2026-12-28T23:55:00Z"
        elif ts_case == "future_completed":
            step["completed_at"] = "2026-12-29T06:00:00Z"
        elif ts_case == "future_completed_within_skew":
            step["completed_at"] = slightly_future()
        elif ts_case == "step_started_after_completed":
            step["started_at"] = "2026-12-29T00:02:00Z"
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [step]}]})

    def hf_handler(req):
        if req.url.path == "/health":
            started = {
                "future_hf_started": "2026-12-29T06:00:00+00:00",
                "future_hf_started_within_skew": slightly_future(),
            }.get(ts_case, "2026-12-29T00:02:00+00:00")
            return httpx.Response(200, json={"ready": True, "schema_valid": True, "started_at": started})
        return httpx.Response(200, json=_OK_RECEIPT_JSON)

    expected_tag = "hf_not_ready" if ts_case in ("future_hf_started", "future_hf_started_within_skew") else "github_error"
    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(hf_handler)) as hf_c:
        with pytest.raises(TimeoutError, match=rf"\[{expected_tag}\].*cutoff"):
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, http_client=hf_c, github_http_client=gh_c,
                clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario,expected_cat,expected_reason", [
    ("no_today_schedule", "no_today_schedule", "no schedule run yet for Taipei day"),
    ("github_error", "github_error", "github runs HTTP 502"),
    ("hf_not_ready", "hf_not_ready", "health HTTP 503"),
    ("cutoff_reached", "cutoff_reached", "before first GitHub restart poll"),
])
async def test_timeout_logs_distinguish_four_categories_and_preserve_last_reason(scenario, expected_cat, expected_reason, caplog):
    caplog.set_level("ERROR", logger="grok_vm_lead_harvester")
    wall, mono, _, sleep = _sim_clock_pair(datetime(2026, 12, 29, 12, 15 if scenario == "cutoff_reached" else 12, 0, tzinfo=TAIPEI_TZ))

    def gh_handler(req):
        if scenario == "no_today_schedule":
            return httpx.Response(200, json={"workflow_runs": []})
        if scenario == "github_error":
            return httpx.Response(502, text="bad gateway")
        if req.url.path.endswith("/runs"):
            return httpx.Response(200, json={"workflow_runs": [{"id": 401, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-29T00:00:00Z"}]})
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T00:01:00Z"}]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503, text="starting"))) as hf_c:
        with pytest.raises(TimeoutError) as exc_info:
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, http_client=hf_c, github_http_client=gh_c,
                clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
            )
    assert f"[{expected_cat}]" in str(exc_info.value) and expected_reason in str(exc_info.value)
    assert any(f"[{expected_cat}]" in r.message and expected_reason in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_in_progress_preserves_github_rate_limit_backoff():
    wall, mono, sleeps, sleep = _sim_clock_pair(datetime(2026, 12, 29, 8, 0, 0, tzinfo=TAIPEI_TZ))
    calls = 0

    def gh_handler(req):
        nonlocal calls
        if req.url.path.endswith("/runs"):
            calls += 1
            if calls == 1:
                return httpx.Response(
                    200, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(wall[0].timestamp()) + 240)},
                    json={"workflow_runs": [{"id": 501, "event": "schedule", "status": "in_progress", "conclusion": None, "created_at": "2026-12-28T23:55:00Z"}]},
                )
            return httpx.Response(200, json={"workflow_runs": [{"id": 501, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-28T23:55:00Z"}]})
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T00:01:00Z"}]}]})

    hf_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ready": True, "schema_valid": True, "started_at": "2026-12-29T00:02:00+00:00"}) if r.url.path == "/health" else httpx.Response(200, json=_OK_RECEIPT_JSON))
    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c, httpx.AsyncClient(transport=hf_transport) as hf_c:
        res = await wait_for_hf_ready_and_settle(
            "https://hf.invalid", "tok", settle_secs=900.0, recheck_interval_secs=900.0,
            http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
        )
    assert res["restart_run_id"] == 501 and sleeps[0] >= 245.0


@pytest.mark.asyncio
async def test_workflow_dispatch_correlates_trigger_id_and_rejects_unmatched_manual_runs():
    wall, mono, _, sleep = _sim_clock_pair(datetime(2026, 12, 30, 7, 21, 0, tzinfo=TAIPEI_TZ))
    dispatched: dict[str, str] = {}
    poll_events: list[str] = []

    def gh_handler(req):
        if req.method == "POST" and req.url.path.endswith("/dispatches"):
            assert req.headers.get("Authorization") == "Bearer gh-pat-test"
            body = json.loads(req.content)
            assert body["ref"] == "dev/twins"
            dispatched["trigger_id"] = body["inputs"]["trigger_id"]
            return httpx.Response(204)
        if req.url.path.endswith("/runs"):
            poll_events.append(req.url.params.get("event", ""))
            tid = dispatched["trigger_id"]
            created = "2026-12-29T23:21:05Z"
            return httpx.Response(200, json={"workflow_runs": [
                {"id": 601, "event": "workflow_dispatch", "display_title": "HF Restart (workflow_dispatch)", "status": "completed", "conclusion": "success", "created_at": created},
                {"id": 602, "event": "workflow_dispatch", "display_title": format_restart_run_title(tid), "status": "completed", "conclusion": "success", "created_at": created},
            ]})
        assert "/602/" in req.url.path
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T23:21:10Z"}]}]})

    hf_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"ready": True, "schema_valid": True, "started_at": "2026-12-29T23:21:15+00:00"}) if r.url.path == "/health" else httpx.Response(200, json=_OK_RECEIPT_JSON))
    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c, httpx.AsyncClient(transport=hf_transport) as hf_c:
        res = await wait_for_hf_ready_and_settle(
            "https://hf.invalid", "tok", settle_secs=900.0, recheck_interval_secs=900.0,
            dispatch_token="gh-pat-test", dispatch_ref="dev/twins",
            http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
        )
    assert res["restart_run_id"] == 602 and poll_events == ["workflow_dispatch"]
    assert dispatched["trigger_id"].startswith("mini-2026-12-30-")


@pytest.mark.asyncio
async def test_workflow_dispatch_rejects_uncorrelated_manual_run_and_auth_failure():
    wall, mono, _, sleep = _sim_clock_pair(datetime(2026, 12, 30, 12, 12, 0, tzinfo=TAIPEI_TZ))

    def gh_unmatched(req):
        if req.method == "POST":
            return httpx.Response(204)
        return httpx.Response(200, json={"workflow_runs": [
            {"id": 701, "event": "workflow_dispatch", "display_title": "HF Restart (workflow_dispatch)", "status": "completed", "conclusion": "success", "created_at": "2026-12-30T04:00:00Z"},
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_unmatched)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503))) as hf_c:
        with pytest.raises(TimeoutError, match=r"\[no_today_schedule\].*trigger_id="):
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, dispatch_token="gh-pat-test",
                http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
            )

    wall2, mono2, _, sleep2 = _sim_clock_pair(datetime(2026, 12, 30, 12, 12, 0, tzinfo=TAIPEI_TZ))

    def gh_denied(_req):
        return httpx.Response(403, text="bad token")

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_denied)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503))) as hf_c:
        with pytest.raises(ReceiptProbeAuthError, match="403") as exc_info:
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, dispatch_token="secret-should-not-leak",
                http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono2[0], wall_clock_fn=lambda: wall2[0], sleep_fn=sleep2,
            )
    assert "secret-should-not-leak" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_workflow_dispatch_422_fails_fast_without_retry():
    wall, mono, sleeps, sleep = _sim_clock_pair(datetime(2026, 12, 30, 7, 21, 0, tzinfo=TAIPEI_TZ))
    post_calls = 0

    def gh_422(req):
        nonlocal post_calls
        if req.method == "POST":
            post_calls += 1
        return httpx.Response(422, json={"message": "Unexpected inputs provided"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_422)) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503))) as hf_c:
        with pytest.raises(ReceiptProbeProtocolError, match="422"):
            await wait_for_hf_ready_and_settle(
                "https://hf.invalid", "tok", settle_secs=900.0, dispatch_token="gh-pat-test",
                http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
            )
    assert post_calls == 1 and sleeps == []


@pytest.mark.asyncio
async def test_workflow_dispatch_read_timeout_checks_existing_run_before_re_dispatch():
    wall, mono, _, sleep = _sim_clock_pair(datetime(2026, 12, 30, 7, 21, 0, tzinfo=TAIPEI_TZ))
    post_calls = 0
    seen_tid: dict[str, str] = {}

    def gh_timeout_then_found(req):
        nonlocal post_calls
        if req.method == "POST" and req.url.path.endswith("/dispatches"):
            post_calls += 1
            seen_tid["id"] = json.loads(req.content)["inputs"]["trigger_id"]
            raise httpx.ReadTimeout("timed out after GitHub accepted dispatch")
        if req.url.path.endswith("/runs"):
            return httpx.Response(200, json={"workflow_runs": [{
                "id": 801, "event": "workflow_dispatch",
                "display_title": format_restart_run_title(seen_tid["id"]),
                "status": "completed", "conclusion": "success", "created_at": "2026-12-29T23:21:05Z",
            }]})
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{
            "name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-29T23:21:10Z",
        }]}]})

    hf_ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"ready": True, "schema_valid": True, "started_at": "2026-12-29T23:21:15+00:00"}) if r.url.path == "/health" else httpx.Response(200, json=_OK_RECEIPT_JSON))
    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_timeout_then_found)) as gh_c, httpx.AsyncClient(transport=hf_ok) as hf_c:
        res = await wait_for_hf_ready_and_settle(
            "https://hf.invalid", "tok", settle_secs=900.0, recheck_interval_secs=900.0,
            dispatch_token="gh-pat-test",
            http_client=hf_c, github_http_client=gh_c, clock_fn=lambda: mono[0], wall_clock_fn=lambda: wall[0], sleep_fn=sleep,
        )
    assert post_calls == 1 and res["restart_run_id"] == 801
