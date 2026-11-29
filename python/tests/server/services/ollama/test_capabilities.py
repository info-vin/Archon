"""Capability detection orchestration. The HTTP probes underneath are mocked."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.server.services.ollama.discovery import capabilities


def _service() -> SimpleNamespace:
    return SimpleNamespace(capability_lock=asyncio.Lock(), capability_cache={})


def _patch(monkeypatch: pytest.MonkeyPatch, **overrides: AsyncMock) -> dict[str, AsyncMock]:
    names = [
        "test_embedding_capability_fast_logic",
        "test_chat_capability_fast_logic",
        "test_structured_output_capability_fast_logic",
        "test_embedding_capability_logic",
        "test_chat_capability_logic",
        "test_function_calling_capability_logic",
        "test_structured_output_capability_logic",
        "get_model_details_logic",
    ]
    mocks: dict[str, AsyncMock] = {}
    for name in names:
        mock = overrides.get(name, AsyncMock(return_value=None))
        monkeypatch.setattr(capabilities, name, mock)
        mocks[name] = mock
    return mocks


async def test_optimized_embed_result_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    mocks = _patch(
        monkeypatch,
        test_embedding_capability_fast_logic=AsyncMock(return_value=768),
    )
    service = _service()
    first = await capabilities.detect_model_capabilities_logic(
        service, "nomic-embed-text", "http://127.0.0.1:11434", optimized=True
    )
    second = await capabilities.detect_model_capabilities_logic(
        service, "nomic-embed-text", "http://127.0.0.1:11434", optimized=True
    )
    assert first is second
    assert first.supports_embedding is True
    assert first.embedding_dimensions == 768
    assert mocks["test_embedding_capability_fast_logic"].await_count == 1
    mocks["get_model_details_logic"].assert_not_awaited()


async def test_optimized_path_falls_through_to_chat_and_details(monkeypatch: pytest.MonkeyPatch) -> None:
    mocks = _patch(
        monkeypatch,
        test_embedding_capability_fast_logic=AsyncMock(return_value=None),
        test_chat_capability_fast_logic=AsyncMock(return_value=True),
        test_structured_output_capability_fast_logic=AsyncMock(return_value=True),
        get_model_details_logic=AsyncMock(return_value={"parameter_count": None, "family": "llama", "quantization": "Q4"}),
    )
    service = _service()
    caps = await capabilities.detect_model_capabilities_logic(
        service, "embed-but-chat", "http://127.0.0.1:11434", optimized=True
    )
    assert caps.supports_embedding is False
    assert caps.supports_chat is True
    assert caps.supports_structured_output is True
    assert caps.parameter_count is None
    assert caps.model_family == "llama"
    assert caps.quantization == "Q4"
    mocks["test_chat_capability_logic"].assert_not_awaited()


async def test_full_probe_records_tools_embeddings_and_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(
        monkeypatch,
        test_embedding_capability_logic=AsyncMock(return_value=384),
        test_chat_capability_logic=AsyncMock(return_value=True),
        test_function_calling_capability_logic=AsyncMock(return_value=True),
        test_structured_output_capability_logic=AsyncMock(return_value=True),
        get_model_details_logic=AsyncMock(return_value={"parameter_count": 7, "family": "qwen", "quantization": "Q8"}),
    )
    caps = await capabilities.detect_model_capabilities_logic(_service(), "qwen", "http://127.0.0.1:11434")
    assert caps.supports_embedding is True
    assert caps.embedding_dimensions == 384
    assert caps.supports_function_calling is True
    assert caps.supports_structured_output is True
    assert caps.parameter_count == "7"


async def test_full_probe_without_capabilities_still_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    mocks = _patch(monkeypatch, test_chat_capability_fast_logic=AsyncMock(return_value=False))
    service = _service()
    caps = await capabilities.detect_model_capabilities_logic(service, "plain", "http://127.0.0.1:11434", optimized=True)
    assert caps.supports_chat is False
    mocks["test_structured_output_capability_fast_logic"].assert_not_awaited()
    again = await capabilities.detect_model_capabilities_logic(service, "plain", "http://127.0.0.1:11434")
    assert again is caps


async def test_probe_failure_defaults_to_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, test_embedding_capability_logic=AsyncMock(side_effect=RuntimeError("offline")))
    caps = await capabilities.detect_model_capabilities_logic(_service(), "llama", "http://127.0.0.1:11434")
    assert caps.supports_chat is True
