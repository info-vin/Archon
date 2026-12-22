import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.scheduler.utils import get_last_run_flow
from src.server.services.stats import StatsService


@pytest.mark.asyncio
async def test_get_last_run_flow_does_not_block_event_loop() -> None:
    """Sync SettingsService.get_setting inside get_last_run_flow must not freeze concurrent tasks."""
    def _slow_get_setting(_key: str) -> str:
        time.sleep(0.25)
        return "2026-12-22T08:00:00+00:00"

    fake_settings = MagicMock()
    fake_settings.get_setting.side_effect = _slow_get_setting

    max_tick_gap = 0.0
    stop = asyncio.Event()

    async def _ticker() -> None:
        nonlocal max_tick_gap
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(0.02)
            now = time.perf_counter()
            max_tick_gap = max(max_tick_gap, now - last)
            last = now

    with patch("src.server.services.settings_service.SettingsService", return_value=fake_settings):
        t = asyncio.create_task(_ticker())
        await asyncio.sleep(0.03)
        res = await get_last_run_flow("LAST_RUN_TEST_JOB")
        stop.set()
        await t

    assert res is not None
    assert max_tick_gap < 0.15, f"Event loop blocked for {max_tick_gap:.3f}s during get_last_run_flow"


@pytest.mark.asyncio
async def test_system_overview_avoids_n_plus_one_sync_agent_and_scheduler_queries() -> None:
    """get_system_health_overview must batch agents/last_run queries instead of calling sync helpers in loops."""
    svc = StatsService.__new__(StatsService)
    svc.supabase = MagicMock()
    svc.execute_query_async = AsyncMock(
        side_effect=[
            (True, {"count": 1}),
            (True, {"data": [{"cost_usd": 0.25}]}),
            (True, {"data": [{"source": "clockwork"}]}),
            (True, {"data": [{"agent_key": "clockwork", "name": "Archon Clockwork", "model_tier": "system"}]}),
            (True, {"data": [{"key": "LAST_RUN_JOB_A", "value": "2026-12-22T07:00:00+00:00"}]}),
        ]
    )

    fake_scheduler = SimpleNamespace(
        _scheduler=SimpleNamespace(
            get_jobs=lambda: [
                SimpleNamespace(id="job_a_recurring", next_run_time=None),
                SimpleNamespace(id="job_b_recurring", next_run_time=None),
            ]
        ),
        last_run_prefix=lambda: "LAST_RUN_",
        _get_last_run=AsyncMock(side_effect=AssertionError("Must not call N+1 _get_last_run inside loop")),
    )

    with (
        patch(
            "src.server.services.health_service.HealthService.check_rag_integrity",
            AsyncMock(return_value={"status": "healthy", "score": 95, "details": {"total_sources": 3}}),
        ),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=AssertionError("Must not call sync get_agent_config inside loop"),
        ),
        patch("src.server.services.scheduler_service.scheduler_service", fake_scheduler),
    ):
        overview = await svc.get_system_health_overview()

    assert overview["status"] == "healthy"
    assert overview["errors_24h"] == 1
    assert overview["cost_24h"] == 0.25
    assert len(overview["active_agents"]) > 0
    clockwork = next(a for a in overview["active_agents"] if a["id"] == "clockwork")
    assert clockwork["status"] == "active"
    job_a = next(j for j in clockwork["jobs_snapshot"] if j["id"] == "job_a")
    assert job_a["last_run"] == "2026-12-22T07:00:00+00:00"
