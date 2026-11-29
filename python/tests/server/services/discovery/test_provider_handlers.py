"""Provider catalog discovery. HTTP and the OpenAI client are mocked."""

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


async def test_ollama_discovery_classifies_models_and_skips_failures() -> None:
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
            "http://127.0.0.1:11436/api/tags": RuntimeError("down"),
        }
    )
    probe = AsyncMock(return_value=True)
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


async def test_openai_discovery_maps_known_models_and_swallows_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class Client:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        async def list(self) -> SimpleNamespace:
            return SimpleNamespace(data=[SimpleNamespace(id="gpt-4o"), SimpleNamespace(id="custom-x")])

        @property
        def models(self) -> "Client":
            return self

    monkeypatch.setattr("src.server.services.discovery.providers.openai_handler.openai.AsyncOpenAI", Client)
    models = await discover_openai_models("test-openai-key")
    assert [model.name for model in models] == ["gpt-4o", "custom-x"]
    assert models[0].supports_vision is True
    assert models[1].description == "OpenAI model custom-x"
    assert "test-openai-key" not in models[1].description

    class Boom:
        def __init__(self, api_key: str) -> None:
            raise RuntimeError("offline")

    monkeypatch.setattr("src.server.services.discovery.providers.openai_handler.openai.AsyncOpenAI", Boom)
    assert await discover_openai_models("test-openai-key") == []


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
