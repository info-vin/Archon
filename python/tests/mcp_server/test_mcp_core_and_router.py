import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from src.mcp_server import core as mcp_core
from src.mcp_server.router import register_custom_routes


@pytest.fixture(autouse=True)
def _reset_mcp_core_state():
    """Reset module-level state in mcp_server.core before and after each test."""
    orig_complete = mcp_core._initialization_complete
    orig_ctx = mcp_core._shared_context
    orig_registry = list(mcp_core.GLOBAL_TOOL_REGISTRY)
    mcp_core._initialization_complete = False
    mcp_core._shared_context = None
    mcp_core.GLOBAL_TOOL_REGISTRY[:] = []
    yield
    mcp_core._initialization_complete = orig_complete
    mcp_core._shared_context = orig_ctx
    mcp_core.GLOBAL_TOOL_REGISTRY[:] = orig_registry


def test_archon_context_defaults():
    ctx = mcp_core.ArchonContext(service_client=MagicMock())
    assert ctx.health_status is not None
    assert ctx.health_status["status"] == "healthy"
    assert ctx.health_status["api_service"] is False
    assert isinstance(ctx.startup_time, float)


def test_get_tool_schema_variants():
    assert mcp_core.get_tool_schema(SimpleNamespace(inputSchema={"type": "object"})) == {"type": "object"}
    assert mcp_core.get_tool_schema(SimpleNamespace(parameters={"a": 1})) == {"a": 1}

    dump_obj = SimpleNamespace(model_dump=lambda: {"inputSchema": {"b": 2}})
    assert mcp_core.get_tool_schema(dump_obj) == {"b": 2}
    assert mcp_core.get_tool_schema(object()) == {}


def test_format_and_populate_tool_registry():
    tools = [SimpleNamespace(name="search", description="Search docs", inputSchema={"type": "object"})]
    server = SimpleNamespace(_tool_manager=SimpleNamespace(list_tools=lambda: tools))
    result = mcp_core.populate_tool_registry(server)  # type: ignore[arg-type]
    assert len(result) == 1
    assert result[0]["function"]["name"] == "search"
    assert mcp_core.GLOBAL_TOOL_REGISTRY == result


@pytest.mark.asyncio
async def test_perform_health_checks_states():
    client = AsyncMock()
    client.health_check.return_value = {"api_service": True, "agents_service": True}
    ctx = mcp_core.ArchonContext(service_client=client)
    await mcp_core.perform_health_checks(ctx)
    assert ctx.health_status["status"] == "healthy"

    client.health_check.return_value = {"api_service": False, "agents_service": False}
    await mcp_core.perform_health_checks(ctx)
    assert ctx.health_status["status"] == "degraded"

    client.health_check.side_effect = RuntimeError("down")
    await mcp_core.perform_health_checks(ctx)
    assert ctx.health_status["status"] == "unhealthy"


@pytest.mark.asyncio
async def test_lifespan_startup_and_reuse():
    fake_service_client = AsyncMock()
    fake_service_client.health_check.return_value = {"api_service": True, "agents_service": False}
    fake_nb_ctx = AsyncMock()
    fake_nb_ctx.__aenter__.return_value = MagicMock()

    fake_server = SimpleNamespace(
        _tool_manager=SimpleNamespace(
            list_tools=lambda: [SimpleNamespace(name="t1", description="d1", inputSchema={})]
        )
    )

    fake_nb_mod = SimpleNamespace(
        NotebookLMClient=SimpleNamespace(from_storage=lambda keepalive=600.0: fake_nb_ctx)
    )
    fake_ctx_mod = SimpleNamespace(CancelledResearchTracker=MagicMock)

    with (
        patch("src.server.services.mcp_session_manager.get_session_manager", return_value=MagicMock()),
        patch("src.server.services.mcp_service_client.get_mcp_service_client", return_value=fake_service_client),
        patch.dict(sys.modules, {"notebooklm": fake_nb_mod, "notebooklm.mcp._context": fake_ctx_mod}),
    ):
        async with mcp_core.lifespan(fake_server) as ctx1:  # type: ignore[arg-type]
            assert ctx1.service_client is fake_service_client
            assert len(mcp_core.GLOBAL_TOOL_REGISTRY) == 1

        # Second entry reuses cached context
        async with mcp_core.lifespan(fake_server) as ctx2:  # type: ignore[arg-type]
            assert ctx2 is ctx1


@pytest.mark.asyncio
async def test_router_health_sessions_and_rpc(tmp_path, monkeypatch):
    mcp = FastMCP("test-mcp")
    register_custom_routes(mcp)

    @mcp.tool()
    async def echo(text: str) -> str:
        return f"echo:{text}"

    cache_file = tmp_path / "mcp_tools.json"
    monkeypatch.setattr("src.mcp_server.router.MCP_TOOLS_CACHE_PATH", str(cache_file))

    mock_rbac = MagicMock()
    mock_rbac.get_restricted_mcp_tools = AsyncMock(return_value=[])

    app = mcp.streamable_http_app()
    client = TestClient(app)

    assert client.get("/health").json() == {"status": "healthy"}
    assert client.get("/sessions").json() == {"active_sessions": 0}

    with patch("src.server.services.rbac_service.RBACService", return_value=mock_rbac):
        # 1. list_tools via live fallback (no disk cache)
        resp = client.post("/rpc", json={"jsonrpc": "2.0", "method": "list_tools", "id": 1})
        assert resp.status_code == 200
        names = [t["function"]["name"] for t in resp.json()["result"]]
        assert "echo" in names

        # 2. list_tools via disk cache + RBAC filtering
        cache_file.write_text(json.dumps([
            {"type": "function", "function": {"name": "echo", "description": "", "parameters": {}}},
            {"type": "function", "function": {"name": "secret_tool", "description": "", "parameters": {}}},
        ]))
        mock_rbac.get_restricted_mcp_tools = AsyncMock(return_value=["secret_tool"])
        resp_cached = client.post("/rpc", json={"jsonrpc": "2.0", "method": "list_tools", "id": 2})
        assert [t["function"]["name"] for t in resp_cached.json()["result"]] == ["echo"]

        # 3. RBAC 403 block on execution
        resp_forbidden = client.post(
            "/rpc",
            json={"jsonrpc": "2.0", "method": "secret_tool", "params": {}, "id": 3},
            headers={"X-Agent-Type": "alice"},
        )
        assert resp_forbidden.status_code == 403

        # 4. Successful tool execution records telemetry (list_tools does not)
        mock_rbac.get_restricted_mcp_tools = AsyncMock(return_value=[])
        telemetry_mock = AsyncMock()
        monkeypatch.setattr("src.mcp_server.router._record_mcp_tool_telemetry", telemetry_mock)
        resp_ok = client.post(
            "/rpc",
            json={"jsonrpc": "2.0", "method": "echo", "params": {"text": "hi"}, "id": 4},
            headers={"X-Agent-Type": "cursor-ide"},
        )
        assert resp_ok.status_code == 200
        assert "echo:hi" in str(resp_ok.json()["result"])
        telemetry_mock.assert_awaited_once_with("echo", "cursor-ide")


@pytest.mark.asyncio
async def test_record_mcp_tool_telemetry_writes_and_fails_safely(monkeypatch):
    from src.mcp_server.router import _record_mcp_tool_telemetry

    mock_sb = MagicMock()
    monkeypatch.setattr("src.server.services.client_manager.get_supabase_client", lambda: mock_sb)
    await _record_mcp_tool_telemetry("rag_search_knowledge_base", "market-bot")
    mock_sb.table.assert_called_once_with("archon_logs")
    payload = mock_sb.table.return_value.insert.call_args.args[0]
    assert payload["source"] == "mcp_tool_call"
    assert payload["details"] == {"tool_name": "rag_search_knowledge_base", "agent_type": "market-bot"}

    # Telemetry failure must never raise
    monkeypatch.setattr(
        "src.server.services.client_manager.get_supabase_client",
        lambda: (_ for _ in ()).throw(RuntimeError("db down")),
    )
    await _record_mcp_tool_telemetry("echo", "anonymous")


def test_mcp_server_persist_and_register_modules(tmp_path, monkeypatch):
    # Import mcp_server with mocked register_modules to avoid side effects during test
    import src.mcp_server.mcp_server as mcp_srv

    monkeypatch.delenv("MCP_ENABLED_MODULES", raising=False)
    monkeypatch.delenv("MCP_DISABLED_MODULES", raising=False)

    fake_mcp = SimpleNamespace(
        _tool_manager=SimpleNamespace(
            list_tools=lambda: [SimpleNamespace(name="ping", description="pong", inputSchema={})]
        )
    )
    out_file = tmp_path / "tools.json"
    count = mcp_srv.persist_tools_cache(fake_mcp, cache_path=str(out_file))  # type: ignore[arg-type]
    assert count == 1
    assert json.loads(out_file.read_text())[0]["function"]["name"] == "ping"

    # Test table-driven register_modules
    called = []
    fake_mod = SimpleNamespace(reg_ok=lambda m: called.append(m))
    monkeypatch.setattr(
        mcp_srv,
        "_TOOL_MODULE_SPECS",
        (("fake.mod", "reg_ok", "ok"), ("missing.mod", "reg_fail", "fail")),
    )
    with patch("src.mcp_server.mcp_server.importlib.import_module", side_effect=[fake_mod, ImportError("no mod")]):
        total = mcp_srv.register_modules(target_mcp=fake_mcp, cache_path=str(out_file))  # type: ignore[arg-type]
    assert total == 1
    assert called == [fake_mcp]

    # All modules failing raises RuntimeError
    monkeypatch.setattr(mcp_srv, "_TOOL_MODULE_SPECS", (("missing.mod", "reg_fail", "fail"),))
    with patch("src.mcp_server.mcp_server.importlib.import_module", side_effect=ImportError("no mod")):
        with pytest.raises(RuntimeError, match="No MCP modules available"):
            mcp_srv.register_modules(target_mcp=fake_mcp, cache_path=str(out_file))  # type: ignore[arg-type]


def test_register_modules_env_filtering(monkeypatch, tmp_path):
    """Verify MCP_DISABLED_MODULES and MCP_ENABLED_MODULES filter without hardcoding."""
    import src.mcp_server.mcp_server as mcp_srv

    registered: list[str] = []
    fake_mcp = SimpleNamespace(
        _tool_manager=SimpleNamespace(list_tools=lambda: [])
    )
    fake_mod = SimpleNamespace(
        register_rag_tools=lambda _m: registered.append("rag"),
        register_notebooklm_tools=lambda _m: registered.append("notebooklm"),
        register_gdrive_tools=lambda _m: registered.append("gdrive"),
    )
    monkeypatch.setattr(
        mcp_srv,
        "_TOOL_MODULE_SPECS",
        (
            ("src.mcp_server.features.rag", "register_rag_tools", "RAG"),
            ("src.mcp_server.features.notebooklm", "register_notebooklm_tools", "NotebookLM"),
            ("src.mcp_server.features.google_drive", "register_gdrive_tools", "GDrive"),
        ),
    )
    out_file = tmp_path / "filtered_tools.json"

    with patch("src.mcp_server.mcp_server.importlib.import_module", return_value=fake_mod):
        monkeypatch.setenv("MCP_DISABLED_MODULES", "notebooklm,google_drive")
        monkeypatch.delenv("MCP_ENABLED_MODULES", raising=False)
        assert mcp_srv.register_modules(target_mcp=fake_mcp, cache_path=str(out_file)) == 1  # type: ignore[arg-type]
        assert registered == ["rag"]

        registered.clear()
        monkeypatch.delenv("MCP_DISABLED_MODULES", raising=False)
        monkeypatch.setenv("MCP_ENABLED_MODULES", "rag,gdrive")
        assert mcp_srv.register_modules(target_mcp=fake_mcp, cache_path=str(out_file)) == 2  # type: ignore[arg-type]
        assert registered == ["rag", "gdrive"]
