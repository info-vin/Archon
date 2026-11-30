"""Provider-specific model discovery handlers (OpenAI, Google, Anthropic, Grok, Ollama)."""

from typing import Any
from urllib.parse import urlparse

import aiohttp
import openai

from src.server.config.config import get_config
from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NetworkConfig

from . import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL_PATTERNS,
    MODEL_CONTEXT_WINDOWS,
    VISION_MODEL_PATTERNS,
    ModelSpec,
)

logger = get_logger(__name__)


async def discover_openai_models(api_key: str) -> list[ModelSpec]:
    """Discover OpenAI models using the OpenAI SDK."""
    models: list[ModelSpec] = []
    try:
        client = openai.AsyncOpenAI(api_key=api_key, timeout=10, max_retries=0)
        response = await client.models.list()

        model_specs = {
            "gpt-4o": ModelSpec("gpt-4o", "openai", 128000, True, True, False, None, 2.50, 10.00, "Most capable GPT-4 model with vision"),
            "gpt-4o-mini": ModelSpec("gpt-4o-mini", "openai", 128000, True, True, False, None, 0.15, 0.60, "Affordable GPT-4 model"),
            "gpt-4-turbo": ModelSpec("gpt-4-turbo", "openai", 128000, True, True, False, None, 10.00, 30.00, "GPT-4 Turbo with vision"),
            "gpt-3.5-turbo": ModelSpec("gpt-3.5-turbo", "openai", 16385, True, False, False, None, 0.50, 1.50, "Fast and efficient model"),
            "text-embedding-3-large": ModelSpec("text-embedding-3-large", "openai", 8191, False, False, True, 3072, 0.13, 0, "High-quality embedding model"),
            "text-embedding-3-small": ModelSpec("text-embedding-3-small", "openai", 8191, False, False, True, 1536, 0.02, 0, "Efficient embedding model"),
            "text-embedding-ada-002": ModelSpec("text-embedding-ada-002", "openai", 8191, False, False, True, 1536, 0.10, 0, "Legacy embedding model"),
        }

        for model in response.data:
            if model.id in model_specs:
                models.append(model_specs[model.id])
            else:
                models.append(ModelSpec(name=model.id, provider="openai", context_window=4096, description=f"OpenAI model {model.id}"))

        logger.info(f"Discovered {len(models)} OpenAI models")
    except Exception as e:
        logger.error("Error discovering OpenAI models: %s status_code=%s", type(e).__name__, getattr(e, "status_code", None))
    return models


async def discover_google_models(api_key: str, session: aiohttp.ClientSession) -> list[ModelSpec]:
    """Discover Google Gemini models filtered by SSOT pricing_db."""
    models: list[ModelSpec] = []
    try:
        base_url = NetworkConfig().google_base_url.replace("openai/", "models")
        headers = {"x-goog-api-key": api_key}
        pricing_db = get_config().token_pricing

        async with session.get(base_url, headers=headers) as response:
            if response.status == 200:
                data = await response.json()
                active_model_names = [m["name"].split("/")[-1] for m in data.get("models", [])]

                for name in active_model_names:
                    if name in pricing_db:
                        cost = pricing_db[name]
                        is_embed = "embed" in name
                        is_pro = "pro" in name
                        models.append(
                            ModelSpec(
                                name=name,
                                provider="google",
                                context_window=2048 if is_embed else (2097152 if is_pro else 1048576),
                                supports_tools=not is_embed,
                                supports_vision=not is_embed,
                                supports_embeddings=is_embed,
                                embedding_dimensions=768 if is_embed else None,
                                pricing_input=cost.get("input", 0.0),
                                pricing_output=cost.get("output", 0.0),
                                description="Dynamically discovered model",
                            )
                        )
                logger.info(f"Discovered {len(models)} Google models after SSOT filtering")
            else:
                logger.warning(f"Google API returned status {response.status}")
    except Exception as e:
        logger.error(f"Error discovering Google models: {e}")
    return models


async def discover_anthropic_models(api_key: str) -> list[ModelSpec]:
    """Return known Anthropic Claude model specifications."""
    if not api_key:
        return []
    models = [
        ModelSpec("claude-3-5-sonnet-20241022", "anthropic", 200000, True, True, False, None, 3.00, 15.00, "Most intelligent Claude model"),
        ModelSpec("claude-3-5-haiku-20241022", "anthropic", 200000, True, False, False, None, 0.25, 1.25, "Fast and cost-effective Claude model"),
        ModelSpec("claude-3-opus-20240229", "anthropic", 200000, True, True, False, None, 15.00, 75.00, "Powerful model for complex tasks"),
        ModelSpec("claude-3-sonnet-20240229", "anthropic", 200000, True, True, False, None, 3.00, 15.00, "Balanced performance and cost"),
        ModelSpec("claude-3-haiku-20240307", "anthropic", 200000, True, False, False, None, 0.25, 1.25, "Fast responses and cost-effective"),
    ]
    logger.info(f"Discovered {len(models)} Anthropic models")
    return models


async def discover_grok_models(api_key: str) -> list[ModelSpec]:
    """Return known Grok model specifications."""
    if not api_key:
        return []
    models = [
        ModelSpec("grok-3-mini", "grok", 32768, True, True, False, None, 0.15, 0.60, "Fast and efficient Grok model"),
        ModelSpec("grok-3", "grok", 32768, True, True, False, None, 2.00, 10.00, "Standard Grok model"),
        ModelSpec("grok-4", "grok", 32768, True, True, False, None, 5.00, 25.00, "Advanced Grok model"),
        ModelSpec("grok-2-vision", "grok", 8192, True, True, True, None, 3.00, 15.00, "Grok model with vision capabilities"),
        ModelSpec("grok-2-latest", "grok", 8192, True, True, False, None, 2.00, 10.00, "Latest Grok 2 model"),
    ]
    logger.info(f"Discovered {len(models)} Grok models")
    return models


async def discover_ollama_models(
    base_urls: list[str], session: aiohttp.ClientSession, test_tool_fn: Any
) -> list[ModelSpec]:
    """Discover Ollama models from one or more base URLs."""
    all_models: list[ModelSpec] = []
    for base_url in base_urls:
        try:
            parsed = urlparse(base_url)
            api_url = base_url.replace("/v1", "") if parsed.path.endswith("/v1") else base_url

            async with session.get(f"{api_url}/api/tags") as response:
                if response.status == 200:
                    data = await response.json()
                    models = []
                    for model_info in data.get("models", []):
                        full_name = model_info.get("name", "")
                        model_name = full_name.split(":")[0]

                        supports_tools = await test_tool_fn(model_name, api_url)
                        supports_vision = any(p in model_name.lower() for p in VISION_MODEL_PATTERNS)
                        supports_embeddings = any(p in model_name.lower() for p in EMBEDDING_MODEL_PATTERNS)

                        context_window = 4096
                        for family, window_size in MODEL_CONTEXT_WINDOWS.items():
                            if family in model_name.lower():
                                context_window = window_size
                                break

                        embedding_dims = next(
                            (dims for pattern, dims in EMBEDDING_DIMENSIONS.items() if pattern in model_name.lower()),
                            None,
                        )

                        models.append(
                            ModelSpec(
                                name=full_name,
                                provider="ollama",
                                context_window=context_window,
                                supports_tools=supports_tools,
                                supports_vision=supports_vision,
                                supports_embeddings=supports_embeddings,
                                embedding_dimensions=embedding_dims,
                                description=f"Ollama model on {base_url}",
                                aliases=[model_name] if ":" in full_name else [],
                            )
                        )
                    all_models.extend(models)
                    logger.info(f"Discovered {len(models)} Ollama models from {base_url}")
        except Exception as e:
            logger.error(
                "Error discovering Ollama models: %s status_code=%s",
                type(e).__name__,
                getattr(e, "status_code", None),
            )
    return all_models
