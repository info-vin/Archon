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


@pytest.mark.asyncio
async def test_agent_xp_stats_avoids_n_plus_one_sync_agent_lookups() -> None:
    """get_agent_xp_stats must batch archon_agents once instead of calling sync get_agent_config/get_agent_uuid."""
    from src.server.services.stats.performance import PerformanceManager

    pm = PerformanceManager.__new__(PerformanceManager)
    pm.supabase = MagicMock()
    pm.execute_query_async = AsyncMock(
        side_effect=[
            (True, {"data": [{"details": {"agent_name": "Archon MarketBot", "xp_change": 10}}]}),
            (True, {"data": []}),
            (True, {"data": [{"user_id": "uuid-mb", "cost_usd": 0.5}]}),
            (True, {"data": [{"id": "uuid-mb", "agent_key": "market-bot", "name": "Archon MarketBot"}]}),
        ]
    )

    with (
        patch("src.server.services.agent_registry.get_agent_config", side_effect=AssertionError("sync call")),
        patch("src.server.services.agent_registry.get_agent_uuid", side_effect=AssertionError("sync call")),
    ):
        stats = await pm.get_agent_xp_stats()

    assert len(stats) == 1
    assert stats[0]["agent_id"] == "ai-market-bot"
    assert stats[0]["total_xp"] == 10
    assert stats[0]["total_cost"] == 0.5


@pytest.mark.asyncio
async def test_ai_usage_settings_and_visit_prompt_list_use_async_paths() -> None:
    """get_detailed_ai_usage, list_logs, and list_prompts must not block the event loop."""
    from src.server.services.prompt_service import PromptService
    from src.server.services.stats.domains.system_metrics import SystemMetrics
    from src.server.services.visit_log_service import VisitLogService

    def _slow_all_settings() -> dict[str, str]:
        time.sleep(0.2)
        return {"WEEKLY_BUDGET_THRESHOLD": "10.0"}

    sm = SystemMetrics.__new__(SystemMetrics)
    sm.supabase = MagicMock()
    fake_settings = MagicMock()
    fake_settings.get_all_settings.side_effect = _slow_all_settings

    max_gap = 0.0
    stop = asyncio.Event()

    async def _ticker() -> None:
        nonlocal max_gap
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(0.02)
            now = time.perf_counter()
            max_gap = max(max_gap, now - last)
            last = now

    with (
        patch("src.server.services.token_usage_service.TokenUsageService.get_daily_cost", AsyncMock(return_value=[])),
        patch("src.server.services.settings_service.SettingsService", return_value=fake_settings),
    ):
        t = asyncio.create_task(_ticker())
        await asyncio.sleep(0.03)
        res = await sm.get_detailed_ai_usage(days=30)
        stop.set()
        await t

    assert res["budget_limit"] > 0
    assert max_gap < 0.15, f"Event loop blocked for {max_gap:.3f}s during get_detailed_ai_usage"

    vl = VisitLogService.__new__(VisitLogService)
    vl.supabase_client = MagicMock()
    vl.execute_query = MagicMock(side_effect=AssertionError("sync execute_query forbidden in list_logs"))  # type: ignore[method-assign]
    vl.execute_query_async = AsyncMock(return_value=(True, {"data": []}))  # type: ignore[method-assign]
    ok_vl, rows_vl = await vl.list_logs()
    assert ok_vl is True and rows_vl == []

    ps = PromptService.__new__(PromptService)
    ps.supabase_client = MagicMock()
    ps.execute_query = MagicMock(side_effect=AssertionError("sync execute_query forbidden in list_prompts"))  # type: ignore[method-assign]
    ps.execute_query_async = AsyncMock(return_value=(True, {"data": []}))  # type: ignore[method-assign]
    ok_ps, res_ps = await ps.list_prompts()
    assert ok_ps is True and res_ps["prompts"] == []


@pytest.mark.asyncio
async def test_auth_and_rbac_caches_coalesce_concurrent_cold_requests() -> None:
    """Concurrent cold requests for the same token or RBAC matrix must execute only once (singleflight)."""
    from fastapi import Request

    from src.server.auth import dependencies as auth_deps
    from src.server.services.rbac_service import RBACService

    auth_calls = 0
    profile_calls = 0

    async def _slow_get_user(_tok: str) -> object:
        nonlocal auth_calls
        auth_calls += 1
        await asyncio.sleep(0.05)
        return SimpleNamespace(id="u-1", email="m@example.com")

    def _slow_get_profile(_uid: str) -> tuple[bool, dict[str, object]]:
        nonlocal profile_calls
        profile_calls += 1
        time.sleep(0.03)
        return True, {"id": "u-1", "email": "m@example.com", "role": "manager"}

    req = Request({"type": "http", "method": "GET", "path": "/api/auth/permissions", "headers": []})
    auth_deps._AUTH_USER_CACHE.clear()
    with (
        patch.object(auth_deps, "_cache_enabled", return_value=True),
        patch.object(auth_deps, "get_user_from_token", side_effect=_slow_get_user),
        patch("src.server.auth.dependencies.ProfileService") as mock_ps_cls,
    ):
        mock_ps_cls.return_value.get_profile.side_effect = _slow_get_profile
        users = await asyncio.gather(*[auth_deps.get_current_user(req, "tok-stampede") for _ in range(8)])

    assert len(users) == 8 and all(u.id == "u-1" for u in users)
    assert auth_calls == 1, f"Expected 1 auth lookup, got {auth_calls}"
    assert profile_calls == 1, f"Expected 1 profile lookup, got {profile_calls}"
    auth_deps._AUTH_USER_CACHE.clear()

    rbac_calls = 0

    def _slow_rbac_query(*_args: object, **_kwargs: object) -> tuple[bool, dict[str, object]]:
        nonlocal rbac_calls
        rbac_calls += 1
        time.sleep(0.05)
        return True, {"data": [{"role": "manager", "permissions": ["task:read:team"]}]}

    RBACService._matrix_cache = None
    svc = RBACService.__new__(RBACService)
    svc.supabase_client = MagicMock()
    svc.execute_query = _slow_rbac_query  # type: ignore[method-assign]
    matrices = await asyncio.gather(*[svc.get_matrix() for _ in range(8)])
    assert len(matrices) == 8 and all("manager" in m for m in matrices)
    assert rbac_calls == 1, f"Expected 1 RBAC DB fetch, got {rbac_calls}"
    RBACService._matrix_cache = None


@pytest.mark.asyncio
async def test_format_projects_with_sources_uses_async_query() -> None:
    """SourceLinkingService.format_projects_with_sources must use execute_query_async."""
    from src.server.services.projects.source_linking_service import SourceLinkingService

    svc = SourceLinkingService.__new__(SourceLinkingService)
    svc.supabase_client = MagicMock()
    svc.execute_query = MagicMock(side_effect=AssertionError("sync execute_query forbidden"))  # type: ignore[method-assign]
    svc.execute_query_async = AsyncMock(return_value=(True, {"data": []}))  # type: ignore[method-assign]
    out = await svc.format_projects_with_sources([{"id": "p-1", "title": "P1"}])
    assert out[0]["technical_sources"] == []
    assert out[0]["business_sources"] == []
    svc.execute_query_async.assert_awaited_once()


def test_get_supabase_client_reuses_thread_local_instance() -> None:
    """get_supabase_client must reuse a client per (url, key) on the same thread."""
    from src.server.services import client_manager

    client_manager._THREAD_LOCAL_CLIENTS.clients = {}
    fake_cfg = SimpleNamespace(supabase_url="https://example.supabase.co", supabase_service_key="k1")
    with (
        patch("src.server.config.config.get_config", return_value=fake_cfg),
        patch.object(client_manager, "create_client", side_effect=lambda u, k, options=None: MagicMock(url=u, key=k, options=options)) as mock_create,
    ):
        c1 = client_manager.get_supabase_client()
        c2 = client_manager.get_supabase_client()
        assert c1 is c2
        assert mock_create.call_count == 1
        passed_opts = mock_create.call_args.kwargs.get("options")
        assert passed_opts is not None and passed_opts.postgrest_client_timeout == 20
        fake_cfg.supabase_service_key = "k2"
        c3 = client_manager.get_supabase_client()
        assert c3 is not c1
        assert mock_create.call_count == 2
    client_manager._THREAD_LOCAL_CLIENTS.clients = {}


@pytest.mark.asyncio
async def test_system_overview_cache_coalesces_concurrent_requests() -> None:
    """StatsService.get_system_health_overview must reuse 30s TTL cache and coalesce concurrent calls."""
    import sys

    svc = StatsService.__new__(StatsService)
    calls = 0

    async def _slow_compute() -> dict[str, object]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return {"status": "healthy", "errors_24h": 0}

    StatsService._overview_cache = None
    StatsService._overview_inflight.clear()
    with (
        patch.dict(sys.modules),
        patch.object(svc, "_compute_system_health_overview", side_effect=_slow_compute),
    ):
        sys.modules.pop("pytest", None)
        results = await asyncio.gather(*[svc.get_system_health_overview() for _ in range(5)])
        assert len(results) == 5 and all(r["status"] == "healthy" for r in results)
        assert calls == 1
        warm = await svc.get_system_health_overview()
        assert warm["status"] == "healthy"
        assert calls == 1
    StatsService._overview_cache = None
    StatsService._overview_inflight.clear()
