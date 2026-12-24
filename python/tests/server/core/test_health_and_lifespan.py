import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI

from src.server.core import health
from src.server.core.app_state import app_state

lifespan_mod = importlib.import_module("src.server.core.lifespan")


@pytest.fixture(autouse=True)
def _reset_health_and_app_state():
    orig_cache = dict(health._schema_check_cache)
    orig_init = app_state.initialization_complete
    health._schema_check_cache.clear()
    health._schema_check_cache.update({"valid": None, "checked_at": 0.0})
    app_state.initialization_complete = False
    yield
    health._schema_check_cache.clear()
    health._schema_check_cache.update(orig_cache)
    app_state.initialization_complete = orig_init


@pytest.mark.asyncio
async def test_check_system_health_initializing():
    app_state.initialization_complete = False
    res = await health.check_system_health()
    assert res["status"] == "initializing"
    assert res["ready"] is False


@pytest.mark.asyncio
async def test_check_system_health_schema_ok_and_cached():
    app_state.initialization_complete = True
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.limit.return_value.execute.return_value = MagicMock()

    with patch("src.server.services.client_manager.get_supabase_client", return_value=mock_client):
        res1 = await health.check_system_health()
        assert res1["status"] == "healthy"
        assert res1["ready"] is True

        # Second call uses cache (does not query Supabase again)
        res2 = await health.check_system_health()
        assert res2["status"] == "healthy"
        assert mock_client.table.call_count == 1


@pytest.mark.asyncio
async def test_check_system_health_migration_required_and_backoff():
    app_state.initialization_complete = True
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.limit.return_value.execute.side_effect = RuntimeError(
        'relation "archon_projects" does not exist'
    )

    with patch("src.server.services.client_manager.get_supabase_client", return_value=mock_client):
        res1 = await health.check_system_health()
        assert res1["status"] == "migration_required"
        assert res1["ready"] is False

        # Within 30s backoff window, uses cached failure
        res2 = await health.check_system_health()
        assert res2["status"] == "migration_required"
        assert mock_client.table.call_count == 1


@pytest.mark.asyncio
async def test_check_system_health_inconclusive_error():
    app_state.initialization_complete = True
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.limit.return_value.execute.side_effect = RuntimeError(
        "temporary network timeout"
    )

    with patch("src.server.services.client_manager.get_supabase_client", return_value=mock_client):
        res = await health.check_system_health()
        assert res["status"] == "healthy"
        assert res["ready"] is True


@pytest.mark.asyncio
async def test_lazy_mcp_neural_wiring_success():
    fake_mcp_client = AsyncMock()
    fake_mcp_client.list_tools.return_value = [{"name": "rag_search"}]
    fake_agent_svc = SimpleNamespace(mcp_client=None)

    fake_mcp_mod = SimpleNamespace(get_mcp_client=AsyncMock(return_value=fake_mcp_client))
    fake_agent_mod = SimpleNamespace(agent_service=fake_agent_svc)

    with patch.dict(
        "sys.modules",
        {
            "src.agents.mcp_client": fake_mcp_mod,
            "src.server.services.agent_service": fake_agent_mod,
        },
    ):
        await lifespan_mod.lazy_mcp_neural_wiring()
    assert fake_agent_svc.mcp_client is fake_mcp_client


def _build_fake_lifespan_modules(mock_scheduler, mock_worker, background_enabled: bool):
    mock_prompt_svc = MagicMock()
    mock_prompt_svc.load_prompts = AsyncMock()
    mock_rerank = MagicMock()
    mock_rerank.is_available.return_value = True
    return {
        "src.server.config.config": SimpleNamespace(
            get_config=lambda: SimpleNamespace(background_enabled=background_enabled)
        ),
        "src.server.config.logfire_config": SimpleNamespace(
            api_logger=MagicMock(), setup_logfire=MagicMock()
        ),
        "src.server.services.credential_service": SimpleNamespace(initialize_credentials=AsyncMock()),
        "src.server.services.system.database_provisioner": SimpleNamespace(
            adapt_vector_dimensions_for_offline_mode=AsyncMock()
        ),
        "src.server.services.search.reranking_strategy": SimpleNamespace(reranking_strategy=mock_rerank),
        "src.server.services.prompt_service": SimpleNamespace(prompt_service=mock_prompt_svc),
        "src.server.services.background_task_manager": SimpleNamespace(
            get_task_manager=MagicMock(), cleanup_task_manager=AsyncMock()
        ),
        "src.server.services.crawler_manager": SimpleNamespace(cleanup_crawler=AsyncMock()),
        "src.server.services.scheduler_service": SimpleNamespace(SchedulerService=lambda: mock_scheduler),
        "src.server.services.system.worker_service": SimpleNamespace(worker_service=mock_worker),
    }


@pytest.mark.asyncio
async def test_server_lifespan_startup_and_shutdown():
    app = FastAPI()
    mock_scheduler = MagicMock()
    mock_scheduler.start = AsyncMock()
    mock_scheduler.shutdown = MagicMock()

    mock_worker = MagicMock()
    mock_worker.start = AsyncMock()
    mock_worker.stop = AsyncMock()

    fake_modules = _build_fake_lifespan_modules(mock_scheduler, mock_worker, background_enabled=True)

    with (
        patch.dict("sys.modules", fake_modules),
        patch.object(lifespan_mod, "lazy_mcp_neural_wiring", AsyncMock()),
    ):
        async with lifespan_mod.lifespan(app):
            assert app_state.initialization_complete is True
            mock_scheduler.start.assert_awaited_once()
            mock_worker.start.assert_awaited_once()
        mock_scheduler.shutdown.assert_called_once()
        mock_worker.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_server_lifespan_background_disabled_across_two_reloads():
    app = FastAPI()
    mock_scheduler = MagicMock()
    mock_scheduler.start = AsyncMock()
    mock_scheduler.shutdown = MagicMock()

    mock_worker = MagicMock()
    mock_worker.start = AsyncMock()
    mock_worker.stop = AsyncMock()

    fake_modules = _build_fake_lifespan_modules(mock_scheduler, mock_worker, background_enabled=False)

    with (
        patch.dict("sys.modules", fake_modules),
        patch.object(lifespan_mod, "lazy_mcp_neural_wiring", AsyncMock()),
    ):
        for _ in range(2):
            async with lifespan_mod.lifespan(app):
                assert app_state.initialization_complete is True
            assert app_state.initialization_complete is False

    mock_scheduler.start.assert_not_called()
    mock_scheduler.shutdown.assert_not_called()
    mock_worker.start.assert_not_called()
    mock_worker.stop.assert_not_called()


@pytest.mark.asyncio
async def test_server_lifespan_partial_startup_failure_cleans_only_initialized():
    app = FastAPI()
    mock_scheduler = MagicMock()
    mock_scheduler.start = AsyncMock()
    mock_scheduler.shutdown = MagicMock()

    mock_worker = MagicMock()
    mock_worker.start = AsyncMock(side_effect=RuntimeError("worker init failed"))
    mock_worker.stop = AsyncMock()

    fake_modules = _build_fake_lifespan_modules(mock_scheduler, mock_worker, background_enabled=True)

    with (
        patch.dict("sys.modules", fake_modules),
        patch.object(lifespan_mod, "lazy_mcp_neural_wiring", AsyncMock()),
        pytest.raises(RuntimeError, match="worker init failed"),
    ):
        async with lifespan_mod.lifespan(app):
            pass

    mock_scheduler.start.assert_awaited_once()
    mock_scheduler.shutdown.assert_called_once()
    mock_worker.start.assert_awaited_once()
    mock_worker.stop.assert_not_called()


@pytest.mark.asyncio
async def test_trigger_downstream_returns_503_when_scheduler_disabled():
    from fastapi import HTTPException

    from src.server.api_routes import internal_leads_api

    fake_scheduler_svc = SimpleNamespace(_scheduler=None, trigger_lead_downstream_events=MagicMock())
    with patch.dict(
        "sys.modules",
        {"src.server.services.scheduler_service": SimpleNamespace(scheduler_service=fake_scheduler_svc)},
    ):
        with pytest.raises(HTTPException) as exc_info:
            await internal_leads_api.trigger_lead_downstream(_=None)
    assert exc_info.value.status_code == 503
    fake_scheduler_svc.trigger_lead_downstream_events.assert_not_called()


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (None, False),
        ("false", False),
        ("FALSE", False),
        ("true", True),
        (" True ", True),
    ],
)
def test_load_environment_config_background_enabled_valid(monkeypatch, raw_value, expected):
    from src.server.config.config import load_environment_config

    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "sb_secret_test_key")
    monkeypatch.setenv("ARCHON_MCP_PORT", "8051")
    if raw_value is None:
        monkeypatch.delenv("ARCHON_BACKGROUND_ENABLED", raising=False)
    else:
        monkeypatch.setenv("ARCHON_BACKGROUND_ENABLED", raw_value)

    cfg = load_environment_config()
    assert cfg.background_enabled is expected


@pytest.mark.parametrize("bad_value", ["1", "0", "yes", "on", ""])
def test_load_environment_config_background_enabled_invalid(monkeypatch, bad_value):
    from src.server.config.config import ConfigurationError, load_environment_config

    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "sb_secret_test_key")
    monkeypatch.setenv("ARCHON_MCP_PORT", "8051")
    monkeypatch.setenv("ARCHON_BACKGROUND_ENABLED", bad_value)

    with pytest.raises(ConfigurationError, match="ARCHON_BACKGROUND_ENABLED"):
        load_environment_config()
