import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.ollama.discovery import router as ollama_discovery_router
from src.server.auth.dependencies import get_current_user
from src.server.models.auth_models import UserProfileDTO
from src.server.services.discovery import ProviderDiscoveryService
from src.server.services.discovery.models import ModelSpec
from src.server.services.ollama.discovery import capability_tester
from src.server.services.ollama.discovery.models import ModelCapabilities, OllamaModel
from src.server.services.ollama.embedding_router import EmbeddingRouter, RoutingDecision
from src.server.services.ollama.model_discovery_service import ModelDiscoveryService


class TestProviderDiscoveryServiceExtra:
    async def test_health_all_models_ollama_and_close(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = ProviderDiscoveryService()
        monkeypatch.setattr(
            svc,
            "discover_openai_models",
            AsyncMock(return_value=[ModelSpec(name="gpt-4o", provider="openai", context_window=128000)]),
        )
        monkeypatch.setattr(svc, "discover_google_models", AsyncMock(return_value=[]))

        st_ok = await svc.check_provider_health("openai", {"api_key": "sk-1"})
        assert st_ok.is_available is True
        assert st_ok.models_available == 1

        st_empty = await svc.check_provider_health("google", {"api_key": "gk-1"})
        assert st_empty.is_available is False

        monkeypatch.setattr(svc, "discover_openai_models", AsyncMock(side_effect=RuntimeError("boom")))
        st_err = await svc.check_provider_health("openai", {"api_key": "sk-1"})
        assert st_err.is_available is False
        assert "boom" in (st_err.error_message or "")

        with patch("src.server.services.credential_service.CredentialService.get_credential", AsyncMock(return_value=None)):
            assert await svc.get_all_available_models() == {}

        fake_session = MagicMock()
        fake_session.closed = False
        fake_session.close = AsyncMock()
        svc._session = fake_session
        monkeypatch.setattr(
            "src.server.services.discovery.providers.ollama_handler.discover_ollama_models",
            AsyncMock(return_value=[]),
        )
        assert await svc.discover_ollama_models(["http://localhost:11434"]) == []
        await svc.close()
        fake_session.close.assert_awaited_once()


class TestModelDiscoveryService:
    async def test_cache_and_discover_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = ModelDiscoveryService()
        m1 = OllamaModel(name="llama3:latest", tag="latest", size=100, digest="abc", capabilities=ModelCapabilities())
        svc._cache_models("http://h1:11434", [m1])
        cached = svc._get_cached_models("http://h1:11434")
        assert cached is not None and cached[0].name == "llama3:latest"

        # Cache hit skips scanner
        svc.scanner.fetch_tags = AsyncMock(side_effect=AssertionError("should use cache"))  # type: ignore[method-assign]
        res_cached = await svc.discover_models("http://h1:11434")
        assert len(res_cached) == 1

        # Expired cache triggers fresh discovery
        m1.last_updated = str(time.time() - 9999)
        assert svc._get_cached_models("http://h1:11434") is None

        svc.scanner.fetch_tags = AsyncMock(return_value={"models": [{"name": "nomic-embed-text", "size": 50, "digest": "d", "modified_at": "now"}]})  # type: ignore[method-assign]
        svc.parser.parse_tags_response = MagicMock(return_value=[m1])  # type: ignore[method-assign]
        monkeypatch.setattr(svc, "_enrich_model_capabilities", AsyncMock(return_value=[m1]))
        fresh = await svc.discover_models("http://h1:11434")
        assert len(fresh) == 1

        svc.scanner.fetch_tags = AsyncMock(side_effect=RuntimeError("conn err"))  # type: ignore[method-assign]
        with pytest.raises(Exception, match="Failed to discover models"):
            await svc.discover_models("http://h1:11434", fetch_details=True)


class TestCapabilityTester:
    async def test_get_model_details_and_embedding(self) -> None:
        show_payload = {
            "details": {"family": "llama", "parameter_size": "8B", "quantization_level": "Q4_0", "format": "gguf"},
            "parameters": "num_ctx 4096\ntemperature 0.7",
            "model_info": {
                "general.architecture": "llama",
                "general.parameter_count": 8000000000,
                "llama.context_length": 8192,
                "llama.embedding_length": 4096,
                "llama.block_count": 32,
                "llama.attention.head_count": 32,
            },
            "capabilities": ["completion"],
        }
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(
            side_effect=[
                SimpleNamespace(status_code=200, json=lambda: show_payload),
                SimpleNamespace(status_code=200, json=lambda: {"embedding": [0.1, 0.2, 0.3]}),
            ]
        )
        with patch("httpx.AsyncClient", return_value=client):
            details = await capability_tester.get_model_details_logic("llama3", "http://localhost:11434/v1")
            assert details is not None
            assert details["context_window"] == 4096
            assert details["embedding_dimension"] == 4096
            assert details["block_count"] == 32

            dim = await capability_tester.test_embedding_capability_logic("nomic", "http://localhost:11434")
            assert dim == 3

        with patch("httpx.AsyncClient", side_effect=RuntimeError("down")):
            assert await capability_tester.get_model_details_logic("x", "http://localhost:11434") is None
            assert await capability_tester.test_embedding_capability_logic("x", "http://localhost:11434") is None

    async def test_chat_tool_and_structured_output(self) -> None:
        llm = MagicMock()
        llm.__aenter__ = AsyncMock(return_value=llm)
        llm.__aexit__ = AsyncMock(return_value=False)
        llm.chat.completions.create = AsyncMock(
            side_effect=[
                SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]),
                SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[{"id": "1"}]))]),
                SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"a":1}'))]),
            ]
        )
        with patch("src.server.services.ollama.discovery.capability_tester.get_llm_client", return_value=llm):
            assert await capability_tester.test_chat_capability_logic("m", "http://localhost:11434") is True
            assert await capability_tester.test_function_calling_capability_logic("m", "http://localhost:11434") is True
            assert await capability_tester.test_structured_output_capability_logic("m", "http://localhost:11434") is True

        with patch("src.server.services.ollama.discovery.capability_tester.get_llm_client", side_effect=RuntimeError("fail")):
            assert await capability_tester.test_chat_capability_logic("m", "http://localhost:11434") is False
            assert await capability_tester.test_function_calling_capability_logic("m", "http://localhost:11434") is False
            assert await capability_tester.test_structured_output_capability_logic("m", "http://localhost:11434") is False


class TestEmbeddingRouter:
    async def test_route_embedding_cache_auto_mapping_and_emergency(self, monkeypatch: pytest.MonkeyPatch) -> None:
        router = EmbeddingRouter()
        cached = RoutingDecision(target_column="embedding_768", model_name="m", instance_url="http://h", dimensions=768, confidence=0.95)
        router.routing_cache["m@http://h"] = cached
        assert await router.route_embedding("m", "http://h") is cached

        monkeypatch.setattr(router, "_detect_model_dimensions", AsyncMock(return_value=768))
        monkeypatch.setattr(
            router,
            "_route_by_dimensions",
            AsyncMock(return_value=RoutingDecision("embedding_768", "m2", "http://h", 768, 0.9)),
        )
        dec = await router.route_embedding("m2", "http://h")
        assert dec.target_column == "embedding_768"

        monkeypatch.setattr(router, "_detect_model_dimensions", AsyncMock(return_value=None))
        monkeypatch.setattr(
            router,
            "_route_by_model_mapping",
            AsyncMock(return_value=RoutingDecision("embedding_1536", "m3", "http://h", 1536, 0.7, routing_strategy="model-mapping")),
        )
        dec_map = await router.route_embedding("m3", "http://h")
        assert dec_map.routing_strategy == "model-mapping"

        monkeypatch.setattr(router, "_detect_model_dimensions", AsyncMock(side_effect=RuntimeError("boom")))
        dec_em = await router.route_embedding("m4", "http://h")
        assert dec_em.fallback_applied is True
        assert dec_em.routing_strategy == "emergency-fallback"


class TestOllamaDiscoveryApiRoutes:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        app = FastAPI()
        app.include_router(ollama_discovery_router)
        admin = UserProfileDTO(id="u1", email="admin@x.com", role="admin")
        app.dependency_overrides[get_current_user] = lambda: admin
        monkeypatch.setattr("src.server.auth.dependencies.get_current_user", lambda: admin)
        return TestClient(app)

    def test_discover_store_and_get_stored_endpoints(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client(monkeypatch)
        assert client.get("/models?instance_urls=ftp://bad").status_code == 400

        disc = MagicMock()
        disc.discover_models_from_multiple_instances = AsyncMock(
            return_value={
                "models": [],
                "chat_models": [],
                "embedding_models": [],
                "host_status": {},
                "discovery_errors": [],
                "unique_model_names": [],
                "total_models": 0,
                "healthy_instances": 0,
                "discovery_time_ms": 1.0,
            }
        )
        disc.discover_models = AsyncMock(
            return_value=[OllamaModel(name="llama3:latest", tag="latest", size=1024 * 1024, digest="d", capabilities=ModelCapabilities())]
        )
        monkeypatch.setattr("src.server.api_routes.ollama.discovery.model_discovery_service", disc)
        monkeypatch.setattr("src.server.api_routes.ollama.discovery._warm_model_cache", AsyncMock())

        res_get = client.get("/models?instance_urls=http://localhost:11434")
        assert res_get.status_code == 200

        settings_inst = MagicMock()
        settings_inst.upsert_setting = AsyncMock()
        settings_inst.get_setting.return_value = None
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)

        res_store = client.post("/models/discover-and-store", json={"instance_urls": ["http://localhost:11434/v1"]})
        assert res_store.status_code == 200
        assert res_store.json()["cache_status"] == "updated"

        res_empty = client.get("/models/stored")
        assert res_empty.status_code == 200
        assert res_empty.json()["cache_status"] == "empty"

        settings_inst.get_setting.return_value = json.dumps({"models": [{"name": "llama3:latest", "host": "http://localhost:11434"}]})
        res_stored = client.get("/models/stored")
        assert res_stored.status_code == 200
        assert res_stored.json()["total_count"] == 1
