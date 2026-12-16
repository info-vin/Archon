import inspect
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import openai

from ...config.logfire_config import get_logger
from ...schemas.settings import NetworkConfig
from .base import DEFAULT_LLM_CONTEXT_TYPE, MockLLMClient, UsageTrackingClient

logger = get_logger(__name__)


async def _resolve_provider_settings(
    provider: str | None,
    use_embedding_provider: bool,
    resolved_api_key: str | None,
) -> tuple[str, str | None, str | None]:
    from ..credentials.provider_configs import _get_provider_api_key, _get_provider_base_url, get_active_provider
    from ..llm_provider_service import credential_service, get_cached_settings, set_cached_settings

    if provider:
        if not resolved_api_key:
            resolved_api_key = await _get_provider_api_key(credential_service, provider)
        cache_key = "rag_strategy_settings"
        rag_settings = get_cached_settings(cache_key)
        if rag_settings is None:
            rag_settings = await credential_service.get_credentials_by_category("rag_strategy")
            if isinstance(rag_settings, dict):
                set_cached_settings(cache_key, rag_settings)
        resolved_base_url = _get_provider_base_url(provider, rag_settings) if provider != "ollama" else None
        return provider, resolved_api_key, resolved_base_url

    service_type = "embedding" if use_embedding_provider else "llm"
    cache_key = f"provider_config_{service_type}"
    config = get_cached_settings(cache_key)
    if config is None:
        config = await get_active_provider(credential_service, service_type)
        if isinstance(config, dict):
            set_cached_settings(cache_key, config)
    provider_name = config["provider"]
    if not resolved_api_key:
        resolved_api_key = config["api_key"]
    resolved_base_url = config["base_url"] if provider_name != "ollama" else None
    return provider_name, resolved_api_key, resolved_base_url


def _validate_api_key(resolved_api_key: str | None) -> str | None:
    if not resolved_api_key:
        return None
    if len(resolved_api_key.strip()) == 0:
        return None
    if len(resolved_api_key) > 500:
        raise ValueError("API key length exceeds security limits")
    if any(char in resolved_api_key for char in ["\n", "\r", "\t", "\0"]):
        raise ValueError("API key contains invalid characters")
    return resolved_api_key


async def _build_provider_client(
    provider_name: str,
    resolved_api_key: str | None,
    base_url: str | None,
    instance_type: str | None,
    use_embedding_provider: bool,
) -> openai.AsyncOpenAI:
    from ..llm_provider_service import credential_service

    if provider_name == "openai":
        return openai.AsyncOpenAI(api_key=resolved_api_key)
    if provider_name == "ollama":
        url = await _get_optimal_ollama_instance(instance_type, use_embedding_provider, base_url)
        return openai.AsyncOpenAI(api_key="ollama", base_url=url)
    if provider_name == "google":
        if not resolved_api_key:
            raise ValueError("Google API key not found")
        return openai.AsyncOpenAI(
            api_key=resolved_api_key,
            base_url=NetworkConfig().google_base_url,
            default_headers={"x-goog-api-key": resolved_api_key.strip()},
        )
    if provider_name == "grok":
        if not resolved_api_key:
            raise ValueError("Grok API key not found - set GROK_API_KEY environment variable")
        return openai.AsyncOpenAI(api_key=resolved_api_key, base_url=base_url or "https://api.x.ai/v1")  # 合法
    if provider_name == "openrouter":
        if not resolved_api_key:
            raise ValueError("OpenRouter API key not found")
        return openai.AsyncOpenAI(
            api_key=resolved_api_key,
            base_url=base_url or NetworkConfig().openrouter_base_url,
            default_headers={
                "HTTP-Referer": "https://github.com/info-vin/Archon",  # 合法
                "X-Title": "Archon AI",
            },
        )
    if provider_name == "anthropic":
        if not resolved_api_key:
            raise ValueError("Anthropic API key not found")
        return openai.AsyncOpenAI(
            api_key=resolved_api_key,
            base_url=base_url or NetworkConfig().anthropic_base_url,
        )
    if provider_name == "huggingface":
        if not resolved_api_key:
            resolved_api_key = await credential_service.get_credential("HF_TOKEN")
        if not resolved_api_key:
            raise ValueError("Hugging Face API token (HF_TOKEN) not found")
        return openai.AsyncOpenAI(
            api_key=resolved_api_key,
            base_url=base_url or NetworkConfig().hf_base_url,
        )
    return openai.AsyncOpenAI(api_key=resolved_api_key or "unused", base_url=base_url)


async def close_async_client_safely(client: Any) -> None:
    """Safely close an async or sync OpenAI-compatible client (including mocks)."""
    if not client:
        return
    try:
        close_method = getattr(client, "close", None) or getattr(client, "aclose", None)
        if not callable(close_method):
            return
        if inspect.iscoroutinefunction(close_method):
            await close_method()
        else:
            res = close_method()
            if inspect.isawaitable(res):
                await res
    except Exception as cleanup_err:
        logger.warning(f"Error closing client: {cleanup_err}")


@asynccontextmanager
async def get_llm_client(
    provider: str | None = None,
    use_embedding_provider: bool = False,
    instance_type: str | None = None,
    base_url: str | None = None,
    user_id: str | None = None,
    request_id: str | None = None,
    api_key: str | None = None,
    context_type: str = DEFAULT_LLM_CONTEXT_TYPE,
) -> AsyncIterator[Any]:
    """Create an async OpenAI-compatible client based on the configured provider."""
    from ..llm_provider_service import is_valid_provider, sanitize_for_log

    client: Any = None
    try:
        provider_name, resolved_api_key, resolved_base_url = await _resolve_provider_settings(
            provider, use_embedding_provider, api_key
        )
        base_url = resolved_base_url if base_url is None else base_url

        if not is_valid_provider(provider_name):
            raise ValueError(f"Unsupported LLM provider: {provider_name}")

        resolved_api_key = _validate_api_key(resolved_api_key)

        if not resolved_api_key and provider_name in ["openai", "google", "anthropic", "grok", "openrouter"]:  # 合法
            if provider_name == "openai":
                try:
                    url = await _get_optimal_ollama_instance("chat", False, base_url)
                    logger.info(f"OpenAI key missing, falling back to Ollama at {url}")
                    client = openai.AsyncOpenAI(api_key="ollama", base_url=url)
                    provider_name = "ollama"
                    base_url = url
                except Exception:
                    raise ValueError("OpenAI API key not found and Ollama fallback failed") from None
            else:
                from ...config.config import get_config

                if not get_config().is_testing:
                    raise ValueError(
                        f"CRITICAL: {provider_name.capitalize()} API key not found in environment or database. "
                        "MockClient fallback is disabled in non-testing environments."
                    )
                logger.warning(f"No API key found for {provider_name}. Using MockClient.")
                yield MockLLMClient(provider_name)
                return

        safe_p = sanitize_for_log(provider_name) if provider_name else "unknown"
        logger.info(f"Creating LLM client for provider: {safe_p}")

        if not client:
            client = await _build_provider_client(
                provider_name, resolved_api_key, base_url, instance_type, use_embedding_provider
            )

        if client and hasattr(client, "chat") and hasattr(client.chat, "completions"):
            yield UsageTrackingClient(
                client,
                user_id,
                request_id or str(uuid.uuid4()),
                provider_name or "unknown",
                context_type=context_type,
            )
        else:
            yield client
    finally:
        await close_async_client_safely(client)


async def create_embedding_client(config: dict[str, Any]) -> openai.AsyncOpenAI:
    p = config.get("provider")
    key = config.get("api_key")
    url = config.get("base_url")

    if not p:
        raise ValueError("Provider not specified in embedding configuration")

    if p == "openai":
        if not key:
            raise ValueError("OpenAI API key not found")
        return openai.AsyncOpenAI(api_key=key)
    if p == "ollama":
        return openai.AsyncOpenAI(api_key="ollama", base_url=url)
    if p == "google":
        if not key:
            raise ValueError("Google API key not found")
        return openai.AsyncOpenAI(
            api_key=key,
            base_url=url or NetworkConfig().google_base_url,
            default_headers={"x-goog-api-key": key.strip()},
        )

    if p != "ollama":
        raise ValueError(f"Unsupported embedding provider: {p}")

    return openai.AsyncOpenAI(api_key=key, base_url=url)


async def _get_optimal_ollama_instance(instance_type: str | None = None, use_embedding: bool = False, override: str | None = None) -> str:
    if override:
        if isinstance(override, str):
            if override.endswith("/v1"):
                return override
            return f"{override}/v1"
        return override

    from ..llm_provider_service import credential_service

    rag_data = await credential_service.get_credentials_by_category("rag_strategy")

    from ...schemas.settings import NetworkConfig
    from ...services.settings_service import SettingsService
    try:
        net_config = NetworkConfig.model_validate(SettingsService().get_all_settings())
        ollama_default = net_config.ollama_base_url
    except Exception:
        ollama_default = NetworkConfig().ollama_base_url

    # DEFENSIVE: Ensure we have a real dictionary (handles Mock objects in tests)
    if not isinstance(rag_data, dict):
        return f"{ollama_default}/v1" if not ollama_default.endswith("/v1") else ollama_default

    if use_embedding or instance_type == "embedding":
        embedding_url = rag_data.get("OLLAMA_EMBEDDING_URL")
        # DEFENSIVE: Ensure we have a real string
        if isinstance(embedding_url, str) and embedding_url:
            if embedding_url.endswith("/v1"):
                return embedding_url
            return f"{embedding_url}/v1"

    url = rag_data.get("LLM_BASE_URL", ollama_default)
    # DEFENSIVE: Ensure we have a real string
    if isinstance(url, str):
        if url.endswith("/v1"):
            return url
        return f"{url}/v1"
    return f"{ollama_default}/v1" if not ollama_default.endswith("/v1") else ollama_default


async def resolve_open_fallback_target(tier: str) -> tuple[str, str, str]:
    """Resolve (model_name, base_url, api_key) for shared Tier-2 HF or Tier-3 Ollama fallback."""
    from ...config.model_ssot import get_model_path
    from ..credential_service import credential_service

    if tier == "hf":
        hf_token = await credential_service.get_credential("HF_TOKEN")
        if not hf_token:
            raise ValueError("HF_TOKEN not configured for Tier 2 fallback")
        hf_model = (await credential_service.get_credential("HF_FALLBACK_MODEL")) or get_model_path("HF_FALLBACK_MODEL")
        hf_base_url = (await credential_service.get_credential("HF_BASE_URL")) or NetworkConfig().hf_base_url
        return hf_model, hf_base_url, hf_token

    ollama_url = await _get_optimal_ollama_instance("chat", False, None)
    ollama_model = (await credential_service.get_credential("OLLAMA_FALLBACK_MODEL")) or get_model_path(
        "OLLAMA_FALLBACK_MODEL"
    )
    return ollama_model, ollama_url, "ollama"
