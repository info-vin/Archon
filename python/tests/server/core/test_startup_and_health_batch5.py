from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.ollama.health import router as ollama_health_router
from src.server.api_routes.system_api import router as system_router
from src.server.auth.dependencies import get_current_user
from src.server.core.lifespan import lazy_mcp_neural_wiring
from src.server.models.auth_models import UserProfileDTO
from src.server.services.system.database_provisioner import (
    VECTOR_DIM_OFFLINE,
    VECTOR_DIM_ONLINE,
    VECTOR_TABLES,
    adapt_vector_dimensions_for_offline_mode,
)


class TestDatabaseProvisioner:
    async def test_skip_when_no_db_url_or_prod_downscale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "src.server.services.system.database_provisioner.get_config",
            lambda: SimpleNamespace(offline_mode=False, supabase_db_url=None, archon_env="dev"),
        )
        await adapt_vector_dimensions_for_offline_mode()

        monkeypatch.setattr(
            "src.server.services.system.database_provisioner.get_config",
            lambda: SimpleNamespace(offline_mode=True, supabase_db_url="postgresql://x", archon_env="prod"),
        )
        await adapt_vector_dimensions_for_offline_mode()

    async def test_already_adapted_no_ddl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "src.server.services.system.database_provisioner.get_config",
            lambda: SimpleNamespace(offline_mode=False, supabase_db_url="postgresql://x", archon_env="dev"),
        )
        cursor = MagicMock()
        cursor.fetchone.return_value = (VECTOR_DIM_ONLINE,)
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)

        conn = MagicMock()
        conn.cursor.return_value = cursor
        with patch("psycopg2.connect", return_value=conn):
            await adapt_vector_dimensions_for_offline_mode()

        # Only SELECT checks ran, no ALTER TABLE
        assert cursor.execute.call_count == len(VECTOR_TABLES)
        conn.close.assert_called_once()

    async def test_dimension_mismatch_executes_ddl_and_handles_connect_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "src.server.services.system.database_provisioner.get_config",
            lambda: SimpleNamespace(offline_mode=True, supabase_db_url="postgresql://x", archon_env="dev"),
        )
        cursor = MagicMock()
        cursor.fetchone.return_value = (VECTOR_DIM_ONLINE,)
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)

        conn = MagicMock()
        conn.cursor.return_value = cursor
        with patch("psycopg2.connect", return_value=conn):
            await adapt_vector_dimensions_for_offline_mode()

        executed_sql = "\n".join(str(call.args[0]) for call in cursor.execute.call_args_list)
        assert f"vector({VECTOR_DIM_OFFLINE})" in executed_sql
        conn.close.assert_called_once()

        with patch("psycopg2.connect", side_effect=RuntimeError("pg down")):
            await adapt_vector_dimensions_for_offline_mode()


class TestSystemApiRoutes:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        app = FastAPI()
        app.include_router(system_router)
        admin = UserProfileDTO(id="u1", email="admin@x.com", role="admin", name="Admin")
        app.dependency_overrides[get_current_user] = lambda: admin
        monkeypatch.setattr("src.server.auth.dependencies.get_current_user", lambda: admin)
        monkeypatch.setattr(
            "src.server.services.rbac_service.RBACService.get_role_permissions",
            AsyncMock(return_value={"mcp:manage", "task:read:team"}),
        )
        return TestClient(app)

    def test_scout_ingest_and_rag_health(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client(monkeypatch)
        scout_mock = MagicMock()
        scout_mock.ingest_reports = AsyncMock(return_value={"status": "success", "ingested_count": 2, "errors": []})
        monkeypatch.setattr("src.server.services.scout_ingestion_service.scout_ingestion_service", scout_mock)
        assert client.post("/api/system/scout/ingest").status_code == 200

        scout_mock.ingest_reports = AsyncMock(side_effect=RuntimeError("ingest err"))
        assert client.post("/api/system/scout/ingest").status_code == 500

        health_inst = MagicMock()
        health_inst.check_rag_integrity = AsyncMock(return_value={"status": "healthy", "score": 100, "details": {}})
        monkeypatch.setattr("src.server.api_routes.system_api.HealthService", lambda: health_inst)
        assert client.get("/api/system/health/rag").status_code == 200

    def test_ai_model_health_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client(monkeypatch)
        monkeypatch.setattr(
            "src.server.config.model_ssot.get_target_models",
            lambda: [
                {"id": "m-ok", "agent": "devbot", "provider": "openai"},
                {"id": "m-miss", "agent": "marketbot", "provider": "google"},
            ],
        )
        disc_mock = MagicMock()
        disc_mock.get_all_available_models = AsyncMock(
            return_value={"openai": [SimpleNamespace(name="m-ok", latency_ms=12.5)]}
        )
        disc_mock.check_provider_health = AsyncMock(
            return_value=SimpleNamespace(is_available=False, error_message="bad key")
        )
        monkeypatch.setattr("src.server.services.discovery.provider_discovery_service", disc_mock)

        cred_mock = MagicMock()
        cred_mock.get_credential = AsyncMock(return_value="gk-1")
        monkeypatch.setattr("src.server.services.credential_service.credential_service", cred_mock)

        res = client.get("/api/system/health/ai")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "degraded"
        assert body["models"][0]["status"] == "healthy"
        assert body["models"][1]["status"] == "error"

        disc_mock.get_all_available_models = AsyncMock(side_effect=RuntimeError("boom"))
        res_err = client.get("/api/system/health/ai")
        assert res_err.status_code == 200
        assert res_err.json()["status"] == "unhealthy"

    def test_logs_settings_and_fallback_status(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client(monkeypatch)
        sys_svc = MagicMock()
        sys_svc.list_connectivity_logs = AsyncMock(return_value=[])
        sys_svc.list_system_settings = AsyncMock(return_value=[])
        sys_svc.update_system_setting = AsyncMock(
            return_value={"id": "1", "key": "K", "value": "V", "is_encrypted": False}
        )
        monkeypatch.setattr("src.server.services.system_service.system_service", sys_svc)

        assert client.get("/api/system/logs/connectivity").status_code == 200
        assert client.get("/api/system/settings").status_code == 200
        assert client.patch("/api/system/settings/K", json={}).status_code == 400
        assert client.patch("/api/system/settings/K", json={"value": "V"}).status_code == 200

        sys_svc.update_system_setting = AsyncMock(side_effect=KeyError("missing"))
        assert client.patch("/api/system/settings/K", json={"value": "V"}).status_code == 404

        cred_mock = MagicMock()
        cred_mock.get_active_tier.return_value = 1
        monkeypatch.setattr("src.server.services.credential_service.credential_service", cred_mock)
        settings_inst = MagicMock()
        settings_inst.get_setting.return_value = "1.1.1.1"
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)

        import socket

        with patch.object(socket.socket, "connect", return_value=None):
            res_fb = client.get("/api/system/fallback/status")
        assert res_fb.status_code == 200
        assert res_fb.json()["internet_connected"] is True


class TestOllamaHealthApi:
    def _client(self) -> TestClient:
        app = FastAPI()
        app.include_router(ollama_health_router)
        return TestClient(app)

    def test_instances_health_and_validate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client()
        disc = MagicMock()
        disc.check_instance_health = AsyncMock(
            side_effect=[
                SimpleNamespace(
                    is_healthy=True,
                    response_time_ms=25.0,
                    models_available=3,
                    error_message=None,
                    last_checked="2026-11-30T00:00:00",
                ),
                RuntimeError("conn refused"),
            ]
        )
        monkeypatch.setattr("src.server.api_routes.ollama.health.model_discovery_service", disc)

        res = client.get("/instances/health?instance_urls=http://h1:11434/&instance_urls=http://h2:11434&include_models=true")
        assert res.status_code == 200
        summary = res.json()["summary"]
        assert summary["healthy_instances"] == 1
        assert summary["unhealthy_instances"] == 1
        assert summary["average_response_time_ms"] == 25.0

        monkeypatch.setattr(
            "src.server.api_routes.ollama.health.validate_provider_instance",
            AsyncMock(return_value={"is_valid": True, "response_time_ms": 10.0, "capabilities": {}}),
        )
        disc.check_instance_health = AsyncMock(
            return_value=SimpleNamespace(is_healthy=True, models_available=2, last_checked="now", error_message=None)
        )
        res_val = client.post("/validate", json={"instance_url": "http://h1:11434/"})
        assert res_val.status_code == 200
        assert res_val.json()["is_valid"] is True

        monkeypatch.setattr(
            "src.server.api_routes.ollama.health.validate_provider_instance",
            AsyncMock(side_effect=RuntimeError("validate fail")),
        )
        res_val_err = client.post("/validate", json={"instance_url": "http://h1:11434"})
        assert res_val_err.status_code == 200
        assert res_val_err.json()["is_valid"] is False


class TestLifespanWiring:
    async def test_lazy_mcp_neural_wiring_retries_then_connects(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_MCP_RETRY_DELAY", "0.0")
        mcp_client = MagicMock()
        mcp_client.list_tools = AsyncMock(side_effect=[[], ["tool_a"]])
        monkeypatch.setattr("src.agents.mcp_client.get_mcp_client", AsyncMock(return_value=mcp_client))
        agent_svc = MagicMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_svc)

        await lazy_mcp_neural_wiring()
        assert agent_svc.mcp_client is mcp_client
