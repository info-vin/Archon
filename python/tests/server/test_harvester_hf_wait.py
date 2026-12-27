"""Tests for scheduled Mac mini HF restart verification, 900s settle, oversleep/cutoff, and SSOT guards."""

from __future__ import annotations

import math
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvester_client import ReceiptProbeAuthError, ReceiptProbeProtocolError  # noqa: E402
from scripts.harvester_config import load_harvester_config  # noqa: E402
from scripts.harvester_hf_wait import wait_for_hf_ready_and_settle  # noqa: E402
from scripts.harvester_schedule_ssot import TAIPEI_TZ, parse_hf_restart_schedule_taipei  # noqa: E402
from scripts.mac_run_harvester import ALLOWED_ENV_KEYS, scheduled_run_env_defaults  # noqa: E402


class _SimClock:
    """Deterministic simulated monotonic + wall clock for testing 899/900s settle, jumps, and delays."""

    def __init__(self, start_wall: datetime, *, sleep_jump_at: dict[int, float] | None = None) -> None:
        self.mono = 0.0
        self.wall = start_wall
        self.sleeps: list[float] = []
        self._sleep_jump_at = sleep_jump_at or {}

    def now_mono(self) -> float:
        return self.mono

    def now_wall(self) -> datetime:
        return self.wall

    async def sleep(self, secs: float) -> None:
        assert secs >= 0
        idx = len(self.sleeps)
        self.sleeps.append(secs)
        actual = self._sleep_jump_at.get(idx, secs)
        self.mono += actual
        self.wall = self.wall + timedelta(seconds=actual)


def _ok_health_resp(started_at: str = "2026-12-26T23:21:30+00:00", git_sha: str = "same-sha") -> httpx.Response:
    return httpx.Response(200, json={"status": "healthy", "ready": True, "schema_valid": True, "git_sha": git_sha, "started_at": started_at})


def _ok_receipt_resp() -> httpx.Response:
    return httpx.Response(
        200,
        json={"protocol_version": RECEIPT_PROTOCOL_VERSION, "action": "trigger-downstream", "run_id": "protocol-probe", "batch_id": DOWNSTREAM_BATCH_ID, "status": "not_found", "response": None},
    )


def _ok_gh_handler(run_id: int = 52045553999, created_at: str = "2026-12-26T23:21:05Z") -> httpx.MockTransport:
    def _handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/runs"):
            return httpx.Response(200, json={"workflow_runs": [{"id": run_id, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": created_at}]})
        return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": created_at}]}]})
    return httpx.MockTransport(_handle)


@pytest.mark.asyncio
async def test_899_vs_900_settle_cold_start_and_cross_utc_taipei_day() -> None:
    clock = _SimClock(datetime(2026, 12, 27, 7, 21, 0, tzinfo=TAIPEI_TZ))
    gh_headers_seen: list[dict[str, str]] = []

    def gh_handler(req: httpx.Request) -> httpx.Response:
        gh_headers_seen.append(dict(req.headers))
        return _ok_gh_handler().handle_request(req)

    health_calls, receipt_calls = 0, 0
    first_full_ready_mono: float | None = None

    def hf_handler(req: httpx.Request) -> httpx.Response:
        nonlocal health_calls, receipt_calls, first_full_ready_mono
        if req.url.path == "/health":
            health_calls += 1
            if health_calls == 1:
                return httpx.Response(503, text="starting")
            if health_calls == 2:
                return httpx.Response(200, json={"status": "initializing", "ready": False, "schema_valid": False})
            if health_calls == 3:
                return httpx.Response(200, json={"status": "migration_required", "ready": True, "schema_valid": False, "started_at": "2026-12-26T23:21:30+00:00"})
            return _ok_health_resp()
        receipt_calls += 1
        if receipt_calls == 1:
            return httpx.Response(503, text="warming")
        if first_full_ready_mono is None:
            first_full_ready_mono = clock.mono
        return _ok_receipt_resp()

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c,
        httpx.AsyncClient(transport=httpx.MockTransport(hf_handler)) as hf_c,
    ):
        res = await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", settle_secs=900.0, recheck_interval_secs=899.0,
            ready_poll_delay_secs=10.0, http_client=hf_c, github_http_client=gh_c,
            clock_fn=clock.now_mono, wall_clock_fn=clock.now_wall, sleep_fn=clock.sleep,
        )

    assert first_full_ready_mono is not None
    assert clock.mono - first_full_ready_mono == pytest.approx(900.0)
    assert 899.0 in clock.sleeps and 1.0 in clock.sleeps
    assert res["restart_run_id"] == 52045553999
    assert all("authorization" not in {k.lower() for k in h} for h in gh_headers_seen)


@pytest.mark.asyncio
async def test_old_200_delayed_hours_ignores_old_and_manual_runs_and_rate_limit() -> None:
    clock = _SimClock(datetime(2026, 12, 27, 7, 21, 0, tzinfo=TAIPEI_TZ))
    hf_health_times: list[datetime] = []
    gh_poll_count = 0

    def gh_handler(req: httpx.Request) -> httpx.Response:
        nonlocal gh_poll_count
        if req.url.path.endswith("/runs"):
            gh_poll_count += 1
            if gh_poll_count == 3:
                return httpx.Response(
                    403,
                    headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.wall.timestamp()) + 240)},
                    json={"message": "API rate limit exceeded"},
                )
            runs = [
                {"id": 1001, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-26T02:38:00Z"},
                {"id": 1002, "event": "workflow_dispatch", "status": "completed", "conclusion": "success", "created_at": "2026-12-27T00:00:00Z"},
            ]
            if clock.wall >= datetime(2026, 12, 27, 10, 51, 0, tzinfo=TAIPEI_TZ):
                runs.insert(0, {"id": 52045553999, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-27T02:38:42Z"})
            return httpx.Response(200, json={"workflow_runs": runs})
        return httpx.Response(
            200,
            json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": "2026-12-27T02:51:00Z"}]}]},
        )

    def hf_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            hf_health_times.append(clock.wall)
            return _ok_health_resp("2026-12-27T02:51:15+00:00")
        return _ok_receipt_resp()

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(gh_handler)) as gh_c,
        httpx.AsyncClient(transport=httpx.MockTransport(hf_handler)) as hf_c,
    ):
        res = await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", settle_secs=900.0, github_poll_interval_secs=180.0,
            recheck_interval_secs=300.0, http_client=hf_c, github_http_client=gh_c,
            clock_fn=clock.now_mono, wall_clock_fn=clock.now_wall, sleep_fn=clock.sleep,
        )

    assert res["restart_run_id"] == 52045553999
    assert hf_health_times and hf_health_times[0] >= datetime(2026, 12, 27, 10, 51, 0, tzinfo=TAIPEI_TZ)
    assert clock.wall >= datetime(2026, 12, 27, 11, 6, 0, tzinfo=TAIPEI_TZ)


@pytest.mark.asyncio
async def test_sleep_jump_1210_to_125459_blocked_and_mid_settle_oversleep_resets_900s() -> None:
    """r2: sleep jumping 12:10 -> 12:54:59 MUST raise TimeoutError; mid-settle oversleep before cutoff MUST reset 900s."""
    # Case 1: starts 12:10 Taipei, sleep #0 jumps +2699s to 12:54:59 Taipei (past 12:30 cutoff & 12:50 shutdown!)
    clock_jump = _SimClock(datetime(2026, 12, 27, 12, 10, 0, tzinfo=TAIPEI_TZ), sleep_jump_at={0: 2699.0})

    def hf_ok(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            return _ok_health_resp()
        return _ok_receipt_resp()

    async with (
        httpx.AsyncClient(transport=_ok_gh_handler()) as gh_c,
        httpx.AsyncClient(transport=httpx.MockTransport(hf_ok)) as hf_c,
    ):
        with pytest.raises(TimeoutError, match="cutoff"):
            await wait_for_hf_ready_and_settle(
                "https://hf.example.com", "tok", settle_secs=900.0, recheck_interval_secs=60.0,
                shutdown_cutoff_taipei="12:50", shutdown_safety_margin_secs=1200.0,
                http_client=hf_c, github_http_client=gh_c,
                clock_fn=clock_jump.now_mono, wall_clock_fn=clock_jump.now_wall, sleep_fn=clock_jump.sleep,
            )

    # Case 2: starts 08:00 Taipei; sleep #0 requests 60s but OS sleeps 1200s (to 08:20) -> MUST reset 900s timer -> finishes at 08:35 (2100s total)!
    clock_oversleep = _SimClock(datetime(2026, 12, 27, 8, 0, 0, tzinfo=TAIPEI_TZ), sleep_jump_at={0: 1200.0})
    async with (
        httpx.AsyncClient(transport=_ok_gh_handler()) as gh_c,
        httpx.AsyncClient(transport=httpx.MockTransport(hf_ok)) as hf_c,
    ):
        await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", settle_secs=900.0, recheck_interval_secs=60.0,
            http_client=hf_c, github_http_client=gh_c,
            clock_fn=clock_oversleep.now_mono, wall_clock_fn=clock_oversleep.now_wall, sleep_fn=clock_oversleep.sleep,
        )
    assert clock_oversleep.mono == pytest.approx(2100.0)
    assert clock_oversleep.wall == datetime(2026, 12, 27, 8, 35, 0, tzinfo=TAIPEI_TZ)


@pytest.mark.asyncio
async def test_disconnect_duplicate_prestart_fail_and_auth_protocol_errors() -> None:
    clock = _SimClock(datetime(2026, 12, 27, 7, 25, 0, tzinfo=TAIPEI_TZ))

    def gh_dup(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/runs"):
            done = clock.mono >= 30.0
            return httpx.Response(
                200,
                json={"workflow_runs": [
                    {"id": 201, "event": "schedule", "status": "completed" if done else "in_progress", "conclusion": "success" if done else None, "created_at": "2026-12-26T23:24:00Z"},
                    {"id": 200, "event": "schedule", "status": "completed", "conclusion": "success", "created_at": "2026-12-26T23:21:05Z"},
                ]},
            )
        done = clock.mono >= 30.0
        return httpx.Response(
            200,
            json={"jobs": [{"name": "manage-space", "steps": [{"name": "Perform Action", "status": "completed" if done else "in_progress", "conclusion": "success" if done else None, "completed_at": "2026-12-26T23:25:30Z" if done else None}]}]},
        )

    dropped_once = False

    def hf_drop(req: httpx.Request) -> httpx.Response:
        nonlocal dropped_once
        if req.url.path == "/health":
            if not dropped_once and clock.mono >= 330.0:
                dropped_once = True
                raise httpx.ConnectError("restarted mid-settle")
            return _ok_health_resp("2026-12-26T23:26:00+00:00")
        return _ok_receipt_resp()

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(gh_dup)) as gh_c,
        httpx.AsyncClient(transport=httpx.MockTransport(hf_drop)) as hf_c,
    ):
        res = await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", settle_secs=900.0, recheck_interval_secs=300.0,
            ready_poll_delay_secs=30.0, http_client=hf_c, github_http_client=gh_c,
            clock_fn=clock.now_mono, wall_clock_fn=clock.now_wall, sleep_fn=clock.sleep,
        )
    assert res["restart_run_id"] == 201 and dropped_once is True
    assert clock.mono == pytest.approx(1260.0)  # 30 (dup) + 300 (drop) + 30 (recover) + 900 (reset)

    for bad_code, exc_cls in ((403, ReceiptProbeAuthError), (404, ReceiptProbeProtocolError)):
        calls = 0

        def hf_bad(req: httpx.Request, code: int = bad_code) -> httpx.Response:
            nonlocal calls
            if req.url.path == "/health":
                return _ok_health_resp()
            calls += 1
            return httpx.Response(code, text="bad")

        c2 = _SimClock(datetime(2026, 12, 27, 7, 25, 0, tzinfo=TAIPEI_TZ))
        async with (
            httpx.AsyncClient(transport=_ok_gh_handler()) as gh_c,
            httpx.AsyncClient(transport=httpx.MockTransport(hf_bad)) as hf_c,
        ):
            with pytest.raises(exc_cls):
                await wait_for_hf_ready_and_settle(
                    "https://hf.example.com", "tok", settle_secs=900.0,
                    http_client=hf_c, github_http_client=gh_c,
                    clock_fn=c2.now_mono, wall_clock_fn=c2.now_wall, sleep_fn=c2.sleep,
                )
        assert calls == 1 and c2.sleeps == []


@pytest.mark.asyncio
async def test_rejects_nan_inf_settle_bypass_and_timeout_blocks_send() -> None:
    """r2: reject NaN/inf, reject scheduled settle < 900s, and verify TimeoutError blocks harvest/push."""
    for bad_settle in (math.nan, math.inf, -math.inf, -1.0, 0.0, 899.0):
        with pytest.raises(ValueError):
            await wait_for_hf_ready_and_settle(
                "https://hf.example.com", "tok", require_today_restart=True, settle_secs=bad_settle,
            )

    for bad_env in (
        {"HARVESTER_REQUIRE_HF_RESTART": "true", "HARVESTER_HF_READY_SETTLE_SECS": "0"},
        {"HARVESTER_REQUIRE_HF_RESTART": "true", "HARVESTER_HF_READY_SETTLE_SECS": "nan"},
        {"HARVESTER_REQUIRE_HF_RESTART": "true", "HARVESTER_HF_READY_SETTLE_SECS": "inf"},
        {"HARVESTER_REQUIRE_HF_RESTART": "true", "HARVESTER_SHUTDOWN_SAFETY_MARGIN_SECS": "nan"},
    ):
        with patch.dict("os.environ", {"ARCHON_API_URL": "https://hf.example.com", "ARCHON_INTERNAL_TOKEN": "tok", **bad_env}, clear=False):
            with pytest.raises(ValueError):
                load_harvester_config(dry_run=False, keywords_arg="AI")

    with patch.dict("os.environ", {"ARCHON_API_URL": "https://hf.example.com", "ARCHON_INTERNAL_TOKEN": "tok", "HARVESTER_REQUIRE_HF_RESTART": "true", "HARVESTER_HF_READY_SETTLE_SECS": "900"}, clear=False):
        cfg = load_harvester_config(dry_run=False, keywords_arg="AI")
    mock_harvest, mock_push = AsyncMock(), AsyncMock()
    with (
        patch("scripts.grok_vm_lead_harvester.wait_for_hf_ready_and_settle", side_effect=TimeoutError("cutoff")),
        patch("scripts.grok_vm_lead_harvester.harvest_jobs", mock_harvest),
        patch("scripts.grok_vm_lead_harvester.push_leads_to_archon", mock_push),
        pytest.raises(TimeoutError, match="cutoff"),
    ):
        await run_harvester(cfg, wait_for_ready=True)
    mock_harvest.assert_not_awaited()
    mock_push.assert_not_awaited()


def test_ssot_schedule_parser_mac_runner_no_bypass_and_isolated_ib_plist() -> None:
    """r2: shared 07:21 parser, .env cannot bypass 900s, manual ops unaffected, python -IB --plist works."""
    assert parse_hf_restart_schedule_taipei(_REPO_ROOT) == (7, 21)
    assert "HARVESTER_HF_READY_SETTLE_SECS" not in ALLOWED_ENV_KEYS
    assert "HARVESTER_REQUIRE_HF_RESTART" not in ALLOWED_ENV_KEYS

    run_env = scheduled_run_env_defaults(["--run"])
    assert run_env == {
        "HARVESTER_REQUIRE_HF_RESTART": "true",
        "HARVESTER_HF_READY_SETTLE_SECS": "900",
        "HARVESTER_SHUTDOWN_CUTOFF_TAIPEI": "12:50",
        "HARVESTER_SHUTDOWN_SAFETY_MARGIN_SECS": "1200",
    }
    for manual_argv in (
        ["--isolate-pending", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "why"],
        ["--resume-unsent", "--run-id", "r1"],
        ["--close-isolated-batch", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "ok"],
    ):
        assert scheduled_run_env_defaults(manual_argv) == {}

    proc = subprocess.run(
        [sys.executable, "-IB", str(_REPO_ROOT / "scripts/mac_run_harvester.py"), "--plist"],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "<integer>7</integer>" in proc.stdout and "<integer>21</integer>" in proc.stdout


@pytest.mark.asyncio
async def test_stale_old_instance_same_sha_bad_started_at_and_mid_settle_reset() -> None:
    """Old HF instance (ready=True, same git_sha, started_at < restart_completed_at) & missing/naive/invalid started_at must never start or keep settle timer."""
    clock = _SimClock(datetime(2026, 12, 27, 10, 51, 5, tzinfo=TAIPEI_TZ))
    gh_transport = _ok_gh_handler(run_id=52045553999, created_at="2026-12-27T02:51:00Z")
    probes, flapped_back = 0, False

    bad_health = [
        _ok_health_resp("2026-12-26T23:00:00+00:00", git_sha="same-sha"),  # stale old instance, same SHA
        httpx.Response(200, json={"status": "healthy", "ready": True, "schema_valid": True, "git_sha": "same-sha"}),  # missing
        _ok_health_resp("2026-12-27T02:52:00", git_sha="same-sha"),  # timezone-naive
        _ok_health_resp("not-a-timestamp", git_sha="same-sha"),  # invalid
    ]

    def hf_handler(req: httpx.Request) -> httpx.Response:
        nonlocal probes, flapped_back
        if req.url.path == "/health":
            probes += 1
            if probes <= len(bad_health):
                return bad_health[probes - 1]
            if not flapped_back and clock.mono >= 360.0:
                flapped_back = True
                return _ok_health_resp("2026-12-26T23:00:00+00:00", git_sha="same-sha")  # mid-settle revert
            return _ok_health_resp("2026-12-27T02:51:05+00:00", git_sha="same-sha")
        return _ok_receipt_resp()

    async with httpx.AsyncClient(transport=gh_transport) as gh_c, httpx.AsyncClient(transport=httpx.MockTransport(hf_handler)) as hf_c:
        res = await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", settle_secs=900.0, recheck_interval_secs=300.0,
            ready_poll_delay_secs=15.0, http_client=hf_c, github_http_client=gh_c,
            clock_fn=clock.now_mono, wall_clock_fn=clock.now_wall, sleep_fn=clock.sleep,
        )
    assert res["restart_run_id"] == 52045553999 and flapped_back is True
    assert clock.mono == pytest.approx(1275.0)  # 4*15 (rejected) + 300 (flap) + 15 (recover) + 900 (reset settle)


@pytest.mark.asyncio
async def test_health_started_at_fixed_utc_aware_iso_and_manual_mode_unchanged() -> None:
    """check_system_health returns fixed UTC-aware ISO started_at; non-restart mode does not require started_at."""
    from src.server.core import health as health_mod

    with (
        patch.object(health_mod.app_state, "initialization_complete", True),
        patch.object(health_mod, "_check_database_schema", AsyncMock(return_value={"valid": True, "message": "ok"})),
    ):
        h1, h2 = await health_mod.check_system_health(), await health_mod.check_system_health()
    assert h1["started_at"] == h2["started_at"] == health_mod._PROCESS_STARTED_AT
    parsed = datetime.fromisoformat(h1["started_at"])
    assert parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0)

    clock = _SimClock(datetime(2026, 12, 27, 8, 0, 0, tzinfo=TAIPEI_TZ))
    hf_no_started = httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "healthy", "ready": True, "schema_valid": True}) if r.url.path == "/health" else _ok_receipt_resp())
    async with httpx.AsyncClient(transport=hf_no_started) as hf_c, httpx.AsyncClient(transport=_ok_gh_handler()) as gh_c:
        res = await wait_for_hf_ready_and_settle(
            "https://hf.example.com", "tok", require_today_restart=False, settle_secs=0.0,
            http_client=hf_c, github_http_client=gh_c, clock_fn=clock.now_mono, wall_clock_fn=clock.now_wall, sleep_fn=clock.sleep,
        )
    assert res["restart_run_id"] is None
