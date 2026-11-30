"""
Capability Detection Engine for Ollama Discovery Service (Phase 4.6.12 Hardening)

Handles model capability testing (chat, embedding, structured output),
metadata enrichment via /api/show, and pattern matching.
"""

import time
from typing import TYPE_CHECKING

from src.server.config.logfire_config import get_logger

from .capability_tester import (
    get_model_details_logic,
    test_chat_capability_fast_logic,
    test_chat_capability_logic,
    test_embedding_capability_fast_logic,
    test_embedding_capability_logic,
    test_function_calling_capability_logic,
    test_structured_output_capability_fast_logic,
    test_structured_output_capability_logic,
)
from .models import ModelCapabilities, OllamaModel, OllamaModelDetailsDTO

if TYPE_CHECKING:
    from ..model_discovery_service import ModelDiscoveryService

logger = get_logger(__name__)

# Expose enrich_model_capabilities_logic for backwards compatibility and easy import
__all__ = [
    "enrich_model_capabilities_logic",
    "detect_model_capabilities_logic",
    "get_model_details_logic",
    "test_chat_capability_logic",
    "test_embedding_capability_logic",
    "test_function_calling_capability_logic",
    "test_structured_output_capability_logic",
    "test_chat_capability_fast_logic",
    "test_embedding_capability_fast_logic",
    "test_structured_output_capability_fast_logic",
]


async def detect_model_capabilities_logic(
    service_instance: "ModelDiscoveryService",
    model_name: str,
    instance_url: str,
    optimized: bool = False,
) -> ModelCapabilities:
    """Detect capabilities with CONCURRENCY LOCK."""
    cache_key = f"{model_name}@{instance_url}"

    async with service_instance.capability_lock:
        if cache_key in service_instance.capability_cache:
            return service_instance.capability_cache[cache_key]

        caps = ModelCapabilities()
        try:
            if optimized:
                if any(p in model_name.lower() for p in ["embed", "embedding"]):  # 合法
                    dims = await test_embedding_capability_fast_logic(model_name, instance_url)
                    if dims:
                        caps.supports_embedding = True
                        caps.embedding_dimensions = dims
                        service_instance.capability_cache[cache_key] = caps
                        return caps

                if await test_chat_capability_fast_logic(model_name, instance_url):
                    caps.supports_chat = True
                    if await test_structured_output_capability_fast_logic(model_name, instance_url):
                        caps.supports_structured_output = True
            else:
                dims = await test_embedding_capability_logic(model_name, instance_url)
                if dims:
                    caps.supports_embedding = True
                    caps.embedding_dimensions = dims

                if await test_chat_capability_logic(model_name, instance_url):
                    caps.supports_chat = True
                    if await test_function_calling_capability_logic(model_name, instance_url):
                        caps.supports_function_calling = True
                    if await test_structured_output_capability_logic(model_name, instance_url):
                        caps.supports_structured_output = True

            info = await get_model_details_logic(model_name, instance_url)
            if info:
                param_cnt = info.get("parameter_count")
                caps.parameter_count = str(param_cnt) if param_cnt is not None else None
                caps.model_family = info.get("family")
                caps.quantization = info.get("quantization")

            service_instance.capability_cache[cache_key] = caps
        except Exception as e:
            logger.warning(f"Capability detection failed for {model_name}: {e}")
            caps.supports_chat = True

        return caps


if TYPE_CHECKING:
    from ..model_discovery_service import ModelDiscoveryService

logger = get_logger(__name__)

# PERFORMANCE: Pre-compiled tuples to prevent redundant allocations inside the loop
EMBEDDING_PATTERNS = (
    "embed",
    "embedding",
    "bge-",
    "e5-",
    "sentence-",
    "arctic-embed",
    "nomic-embed",
    "mxbai-embed",
    "snowflake-arctic-embed",
    "gte-",
    "stella-",
)

CHAT_PATTERNS = (
    "phi",
    "qwen",
    "llama",
    "mistral",
    "gemma",
    "deepseek",
    "codellama",
    "orca",
    "vicuna",
    "wizardlm",
    "solar",
    "mixtral",
    "chatglm",
    "baichuan",
    "yi",
    "zephyr",
    "openchat",
    "starling",
    "nous-hermes",
)

FUNCTION_CALLING_PATTERNS = ("qwen", "llama3", "phi3", "mistral")
STRUCTURED_OUTPUT_PATTERNS = ("llama", "phi", "gemma")
UNKNOWN_EMBEDDING_PATTERNS = ("embed", "embedding", "vector")


async def enrich_model_capabilities_logic(
    service_instance: "ModelDiscoveryService",
    models: list[OllamaModel],
    instance_url: str,
    fetch_details: bool = False,
) -> list[OllamaModel]:
    """Pattern-match and enrich model capabilities from Ollama API."""
    start_time = time.time()
    enriched_models: list[OllamaModel] = []
    unknown_models: list[OllamaModel] = []

    for model in models:
        model_name_lower = model.name.lower()

        is_embedding_model = any(pattern in model_name_lower for pattern in EMBEDDING_PATTERNS)

        if is_embedding_model:
            model.capabilities = ["embedding"]
            if "nomic" in model_name_lower:
                model.embedding_dimensions = 768
            elif "bge" in model_name_lower:
                model.embedding_dimensions = 1024 if "large" in model_name_lower else 768
            elif "e5" in model_name_lower:
                model.embedding_dimensions = 1024 if "large" in model_name_lower else 768
            elif "arctic" in model_name_lower:
                model.embedding_dimensions = 1024
            else:
                model.embedding_dimensions = 768
            logger.debug(f"Pattern-matched embedding model {model.name}")
            enriched_models.append(model)
        else:
            if any(pattern in model_name_lower for pattern in CHAT_PATTERNS):
                model.capabilities = ["chat"]
                if any(p in model_name_lower for p in FUNCTION_CALLING_PATTERNS):
                    model.capabilities.extend(["function_calling", "structured_output"])  # 合法
                elif any(p in model_name_lower for p in STRUCTURED_OUTPUT_PATTERNS):
                    model.capabilities.append("structured_output")

                if fetch_details:
                    try:
                        detailed_info = await get_model_details_logic(model.name, instance_url)
                        if detailed_info:
                            _map_details_to_model(model, detailed_info)
                    except Exception as e:
                        logger.debug(f"Could not get details for {model.name}: {e}")
                enriched_models.append(model)
            else:
                unknown_models.append(model)

    if unknown_models:
        for model in unknown_models:
            model.capabilities = ["chat"]
            model_name_lower = model.name.lower()
            if any(h in model_name_lower for h in UNKNOWN_EMBEDDING_PATTERNS):
                model.capabilities = ["embedding"]
                model.embedding_dimensions = 768
            enriched_models.append(model)

    logger.info(f"Model enrichment complete for {instance_url} in {time.time() - start_time:.2f}s")
    return enriched_models


def _map_details_to_model(model: OllamaModel, info: OllamaModelDetailsDTO) -> None:
    """Internal helper to map /api/show dict to OllamaModel object."""
    model.context_window = info.get("context_window")
    model.max_context_length = info.get("max_context_length")
    model.base_context_length = info.get("base_context_length")
    model.custom_context_length = info.get("custom_context_length")
    model.architecture = info.get("architecture")
    model.block_count = info.get("block_count")
    model.attention_heads = info.get("attention_heads")
    model.format = info.get("format")
    model.parent_model = info.get("parent_model")
    model.family = info.get("family")
    model.parameter_size = info.get("parameter_size")
    model.quantization = info.get("quantization")

    param_cnt = info.get("parameter_count")
    if isinstance(param_cnt, int):
        model.parameter_count = param_cnt
    elif isinstance(param_cnt, str) and param_cnt.isdigit():
        model.parameter_count = int(param_cnt)

    ft_val = info.get("file_type")
    if isinstance(ft_val, int):
        model.file_type = ft_val
    elif isinstance(ft_val, str) and ft_val.isdigit():
        model.file_type = int(ft_val)

    qv_val = info.get("quantization_version")
    if isinstance(qv_val, int):
        model.quantization_version = qv_val
    elif isinstance(qv_val, str) and qv_val.isdigit():
        model.quantization_version = int(qv_val)

    model.basename = info.get("basename")
    model.size_label = info.get("size_label")
    model.license = info.get("license")
    model.finetune = info.get("finetune")
    model.embedding_dimension = info.get("embedding_dimension")

    api_caps = info.get("capabilities", [])
    if api_caps:
        model.capabilities = list(set(model.capabilities + api_caps))

    params = info.get("parameters")
    if params:
        if model.parameters:
            model.parameters.update(params)
        else:
            model.parameters = dict(params)
