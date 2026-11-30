"""Provider catalog discovery. HTTP and the OpenAI client are mocked."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.server.services.discovery.providers.anthropic_grok_handler import (
    discover_anthropic_models,
    discover_grok_models,
)
from src.server.services.discovery.providers.ollama_handler import discover_ollama_models
from src.server.services.discovery.providers.openai_handler import discover_openai_models


class _Response:
    def __init__(self, status: int, payload: dict[str, object]) -> None:
        self.status = status
        self._payload = payload

    async def json(self) -> dict[str, object]:
        return self._payload

    async def __aenter__(self) -> "_Response":
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


class _Session:
    def __init__(self, responses: dict[str, object]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    def get(self, url: str) -> object:
        self.urls.append(url)
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return result


async def test_ollama_discovery_classifies_models_and_skips_failures(caplog: pytest.LogCaptureFixture) -> None:
    tags = {
        "models": [
            {"name": "llava-llama3:latest"},
            {"name": "nomic-embed-text"},
            {"name": "mystery"},
        ]
    }
    session = _Session(
        {
            "http://127.0.0.1:11434/api/tags": _Response(200, tags),
            "http://127.0.0.1:11435/api/tags": _Response(404, {}),
            "http://127.0.0.1:11436/api/tags": RuntimeError("down sk-ollamafragment"),
        }
    )
    probe = AsyncMock(return_value=True)
    with caplog.at_level(logging.ERROR):
        models = await discover_ollama_models(
            [
                "http://127.0.0.1:11434/v1",
                "http://127.0.0.1:11435",
                "http://127.0.0.1:11436",
            ],
            session,  # type: ignore[arg-type]
            probe,
        )
    assert session.urls[0] == "http://127.0.0.1:11434/api/tags"
    by_name = {model.name: model for model in models}
    vision = by_name["llava-llama3:latest"]
    assert vision.supports_vision is True
    assert vision.supports_tools is True
    assert vision.context_window == 8192
    assert vision.aliases == ["llava-llama3"]
    embed = by_name["nomic-embed-text"]
    assert embed.supports_embeddings is True
    assert embed.embedding_dimensions == 768
    assert embed.aliases == []
    assert by_name["mystery"].context_window == 4096
    assert len(models) == 3
    assert "sk-ollamafragment" not in caplog.text
    assert "127.0.0.1:11436" not in caplog.text


async def test_discover_openai_and_google_treat_empty_list_as_cache_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.server.services.discovery import ProviderDiscoveryService
    from src.server.services.discovery.engine import DiscoveryEngine
    from src.server.services.discovery.providers import google_handler, openai_handler

    service = ProviderDiscoveryService()
    monkeypatch.setattr(DiscoveryEngine, "get_cached_result", lambda _key: [])
    openai_called = AsyncMock(side_effect=AssertionError("should not fetch openai on empty cache hit"))
    google_called = AsyncMock(side_effect=AssertionError("should not fetch google on empty cache hit"))
    monkeypatch.setattr(openai_handler, "discover_openai_models", openai_called)
    monkeypatch.setattr(google_handler, "discover_google_models", google_called)

    assert await service.discover_openai_models("sk-test") == []
    assert await service.discover_google_models("gk-test") == []
    openai_called.assert_not_awaited()
    google_called.assert_not_awaited()


class _OpenAIClient:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs

    async def list(self) -> SimpleNamespace:
        list_result = self.kwargs.get("list_result")
        if isinstance(list_result, Exception):
            raise list_result
        if isinstance(list_result, SimpleNamespace):
            return list_result
        return SimpleNamespace(data=[])

    @property
    def models(self) -> "_OpenAIClient":
        return self


def _patch_openai(monkeypatch: pytest.MonkeyPatch, seen: dict[str, object], list_result: object) -> None:
    class Client(_OpenAIClient):
        def __init__(self, **kwargs: object) -> None:
            seen.clear()
            seen.update(kwargs)
            super().__init__(**kwargs, list_result=list_result)

    monkeypatch.setattr("src.server.services.discovery.providers.openai_handler.openai.AsyncOpenAI", Client)


async def test_openai_discovery_passes_timeout_and_maps_models(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}
    _patch_openai(
        monkeypatch,
        seen,
        SimpleNamespace(data=[SimpleNamespace(id="gpt-4o"), SimpleNamespace(id="custom-x")]),
    )
    models = await discover_openai_models("test-openai-key")
    assert seen["timeout"] == 10
    assert seen["max_retries"] == 0
    assert [model.name for model in models] == ["gpt-4o", "custom-x"]
    assert models[0].supports_vision is True
    assert models[1].description == "OpenAI model custom-x"
    assert "test-openai-key" not in models[1].description


async def test_openai_error_log_keeps_type_and_status_without_key_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fragment = "sk-testfragment"

    class KeyEcho(Exception):
        def __init__(self) -> None:
            super().__init__(f"rejected {fragment}")
            self.status_code = 401

    seen: dict[str, object] = {}
    _patch_openai(monkeypatch, seen, KeyEcho())
    with caplog.at_level(logging.ERROR):
        assert await discover_openai_models("test-openai-key") == []
    assert seen["timeout"] == 10
    assert seen["max_retries"] == 0
    assert fragment not in caplog.text
    assert "KeyEcho" in caplog.text
    assert "status_code=401" in caplog.text


@pytest.mark.parametrize(
    ("discover", "expected"),
    [
        (discover_anthropic_models, 5),
        (discover_grok_models, 5),
    ],
)
async def test_static_catalogs_require_a_key(discover, expected: int) -> None:
    assert await discover("") == []
    models = await discover("test-provider-key")
    assert len(models) == expected
    assert all(model.name for model in models)
    assert all("test-provider-key" not in model.description for model in models)
