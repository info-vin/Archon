"""Provider Discovery Package (Consolidated)."""

import logging
import time
from dataclasses import dataclass
from typing import Any, cast

import aiohttp

from ..credential_service import credential_service

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 300

CHAT_MODEL_PATTERNS = ["llama", "qwen", "mistral", "codellama", "phi", "gemma", "vicuna", "orca"]  # 合法
EMBEDDING_MODEL_PATTERNS = ["embed", "embedding"]  # 合法
VISION_MODEL_PATTERNS = ["vision", "llava", "moondream"]  # 合法

MODEL_CONTEXT_WINDOWS = {
    "llama3": 8192,
    "qwen": 32768,
    "mistral": 8192,
    "codellama": 16384,
    "phi": 4096,
    "gemma": 8192,
}

EMBEDDING_DIMENSIONS = {
    "nomic-embed": 768,
    "mxbai-embed": 1024,
    "all-minilm": 384,
}


@dataclass
class ModelSpec:
    name: str
    provider: str
    context_window: int
    supports_tools: bool = False
    supports_vision: bool = False
    supports_embeddings: bool = False
    embedding_dimensions: int | None = None
    pricing_input: float | None = None
    pricing_output: float | None = None
    description: str = ""
    aliases: list[str] | None = None

    def __post_init__(self) -> None:
        if self.aliases is None:
            self.aliases = []


@dataclass
class ProviderStatus:
    provider: str
    is_available: bool
    response_time_ms: float | None = None
    error_message: str | None = None
    models_available: int = 0
    base_url: str | None = None
    last_checked: float | None = None


_provider_cache: dict[str, tuple[Any, float]] = {}


class DiscoveryEngine:
    """Core logic for model caching and tool testing."""

    @staticmethod
    def get_cached_result(cache_key: str) -> Any | None:
        if cache_key in _provider_cache:
            result, timestamp = _provider_cache[cache_key]
            if time.time() - timestamp < _CACHE_TTL_SECONDS:
                return result
        return None

    @staticmethod
    def cache_result(cache_key: str, result: Any) -> None:
        _provider_cache[cache_key] = (result, time.time())

    @staticmethod
    async def test_tool_support(model_name: str, api_url: str, session: aiohttp.ClientSession) -> bool:
        """Physical test for function calling support."""
        try:
            async with session.post(
                f"{api_url}/v1/chat/completions",
                json={
                    "model": model_name,
                    "messages": [{"role": "user", "content": "test"}],
                    "tools": [{"type": "function", "function": {"name": "test", "parameters": {}}}],
                    "max_tokens": 1,
                },
                timeout=aiohttp.ClientTimeout(total=5),
            ) as response:
                return bool(response.status == 200)
        except Exception:
            return False


class ProviderDiscoveryService:
    """Facade for multi-provider AI model discovery and health checking."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=30, connect=10)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._session:
            await self._session.close()

    async def discover_openai_models(self, api_key: str) -> list[ModelSpec]:
        from . import providers as provider_handlers

        cache_key = f"openai_{hash(api_key)}"
        cached = DiscoveryEngine.get_cached_result(cache_key)
        if cached is not None:
            return cast(list[ModelSpec], cached)

        models = await provider_handlers.discover_openai_models(api_key)
        DiscoveryEngine.cache_result(cache_key, models)
        return models

    async def discover_google_models(self, api_key: str) -> list[ModelSpec]:
        from . import providers as provider_handlers

        cache_key = f"google_{hash(api_key)}"
        cached = DiscoveryEngine.get_cached_result(cache_key)
        if cached is not None:
            return cast(list[ModelSpec], cached)

        session = await self._get_session()
        models = await provider_handlers.discover_google_models(api_key, session)
        DiscoveryEngine.cache_result(cache_key, models)
        return models

    async def discover_ollama_models(self, base_urls: list[str]) -> list[ModelSpec]:
        from . import providers as provider_handlers

        session = await self._get_session()
        return await provider_handlers.discover_ollama_models(base_urls, session, DiscoveryEngine.test_tool_support)

    async def check_provider_health(self, provider: str, config: dict[str, Any]) -> ProviderStatus:
        """End-to-end health check for a provider."""
        start_time = time.time()
        try:
            api_key = config.get("api_key")
            models = []
            if provider == "openai" and isinstance(api_key, str):
                models = await self.discover_openai_models(api_key)
            elif provider == "google" and isinstance(api_key, str):
                models = await self.discover_google_models(api_key)

            return ProviderStatus(
                provider=provider,
                is_available=len(models) > 0,
                response_time_ms=(time.time() - start_time) * 1000,
                models_available=len(models),
                last_checked=time.time(),
            )
        except Exception as e:
            return ProviderStatus(provider=provider, is_available=False, error_message=str(e), last_checked=time.time())

    async def get_all_available_models(self) -> dict[str, list[ModelSpec]]:
        """Consolidated discovery logic."""
        results: dict[str, list[ModelSpec]] = {}
        openai_key = await credential_service.get_credential("OPENAI_API_KEY")
        if isinstance(openai_key, str):
            results["openai"] = await self.discover_openai_models(openai_key)
        return results


provider_discovery_service = ProviderDiscoveryService()
