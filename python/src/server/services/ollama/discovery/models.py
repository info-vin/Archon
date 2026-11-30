"""
Data Models and Manifest/Network Helpers for Ollama Discovery Service.
"""

import time
from dataclasses import dataclass
from typing import Any, NotRequired, TypedDict, cast

import httpx


class ModelParametersDTO(TypedDict, total=False):
    """DTO for model parameter metadata."""

    family: str
    parameter_size: str
    quantization: str
    format: str


class OllamaModelDetailsDTO(TypedDict, total=False):
    """DTO for detailed model information returned by /api/show."""

    family: str | None
    parameter_size: str | None
    quantization: str | None
    format: str | None
    parent_model: str | None
    parameters: ModelParametersDTO
    context_window: int | None
    max_context_length: int | None
    base_context_length: int | None
    custom_context_length: int | None
    architecture: str | None
    embedding_dimension: int | None
    parameter_count: int | str | None
    capabilities: list[str]
    block_count: int | None
    attention_heads: int | None
    file_type: int | str | None
    quantization_version: int | str | None
    basename: str | None
    size_label: str | None
    license: str | None
    finetune: str | None


class ModelDictDTO(TypedDict, total=False):
    """DTO for model dictionary representation in discovery results."""

    name: str
    instance_url: str
    size: int
    parameters: dict[str, Any] | ModelParametersDTO | None
    context_window: int | None
    max_context_length: int | None
    base_context_length: int | None
    custom_context_length: int | None
    architecture: str | None
    format: str | None
    parent_model: str | None
    capabilities: list[str]
    dimensions: NotRequired[int | None]


class HostStatusDTO(TypedDict, total=False):
    """DTO for host status in multi-instance discovery."""

    status: str
    models_count: str
    instance_url: str
    error: str


class DiscoveryResultDTO(TypedDict):
    """DTO for aggregated multi-instance model discovery result."""

    total_models: int
    chat_models: list[ModelDictDTO]
    embedding_models: list[ModelDictDTO]
    host_status: dict[str, HostStatusDTO]
    discovery_errors: list[str]
    unique_model_names: list[str]


@dataclass
class OllamaModel:
    """Represents a discovered Ollama model with comprehensive capabilities and metadata."""

    name: str
    tag: str
    size: int
    digest: str
    capabilities: list[str]  # 'chat', 'embedding', or both
    embedding_dimensions: int | None = None
    parameters: dict[str, Any] | None = None
    instance_url: str = ""
    last_updated: str | None = None

    # Comprehensive API data from /api/show endpoint
    context_window: int | None = None  # Current/active context length
    max_context_length: int | None = None  # Maximum supported context length
    base_context_length: int | None = None  # Original/base context length
    custom_context_length: int | None = None  # Custom num_ctx if set
    architecture: str | None = None
    block_count: int | None = None
    attention_heads: int | None = None
    format: str | None = None
    parent_model: str | None = None

    # Extended model metadata
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    parameter_count: int | None = None
    file_type: int | None = None
    quantization_version: int | None = None
    basename: str | None = None
    size_label: str | None = None
    license: str | None = None
    finetune: str | None = None
    embedding_dimension: int | None = None


@dataclass
class ModelCapabilities:
    """Model capability analysis results."""

    supports_chat: bool = False
    supports_embedding: bool = False
    supports_function_calling: bool = False
    supports_structured_output: bool = False
    embedding_dimensions: int | None = None
    parameter_count: str | None = None
    model_family: str | None = None
    quantization: str | None = None


@dataclass
class InstanceHealthStatus:
    """Health status for an Ollama instance."""

    is_healthy: bool
    response_time_ms: float | None = None
    models_available: int = 0
    error_message: str | None = None
    last_checked: str | None = None


class OllamaManifestParser:
    """Parses and aggregates Ollama model discovery results."""

    @staticmethod
    def parse_tags_response(data: dict[str, Any], instance_url: str) -> list[OllamaModel]:
        """Parses the raw JSON response from /api/tags into a list of OllamaModel."""
        models: list[OllamaModel] = []
        if "models" in data:
            for model_data in data["models"]:
                model = OllamaModel(
                    name=model_data.get("name", "unknown"),
                    tag=model_data.get("name", "unknown"),  # Ollama uses name as tag
                    size=model_data.get("size", 0),
                    digest=model_data.get("digest", ""),
                    capabilities=[],  # Will be filled by capability detection
                    instance_url=instance_url,
                )

                details = model_data.get("details", {})
                if details:
                    model.parameters = {
                        "family": details.get("family", ""),
                        "parameter_size": details.get("parameter_size", ""),
                        "quantization": details.get("quantization_level", ""),
                    }

                models.append(model)
        return models

    @staticmethod
    def aggregate_discovery_results(instance_urls: list[str], results: list[Any]) -> DiscoveryResultDTO:
        """Aggregates results from multiple instances into a single discovery dictionary."""
        all_models: list[OllamaModel] = []
        chat_models: list[ModelDictDTO] = []
        embedding_models: list[ModelDictDTO] = []
        host_status: dict[str, HostStatusDTO] = {}
        discovery_errors: list[str] = []

        for url, result in zip(instance_urls, results, strict=False):
            if isinstance(result, Exception):
                error_msg = f"Failed to discover models from {url}: {str(result)}"
                discovery_errors.append(error_msg)
                host_status[url] = {"status": "error", "error": str(result)}
            else:
                models: list[OllamaModel] = result
                all_models.extend(models)
                host_status[url] = {"status": "online", "models_count": str(len(models)), "instance_url": url}

                for model in models:
                    if "chat" in model.capabilities:
                        chat_models.append(
                            {
                                "name": model.name,
                                "instance_url": model.instance_url,
                                "size": model.size,
                                "parameters": model.parameters,
                                "context_window": model.context_window,
                                "max_context_length": model.max_context_length,
                                "base_context_length": model.base_context_length,
                                "custom_context_length": model.custom_context_length,
                                "architecture": model.architecture,
                                "format": model.format,
                                "parent_model": model.parent_model,
                                "capabilities": model.capabilities,
                            }
                        )

                    if "embedding" in model.capabilities:
                        embedding_models.append(
                            {
                                "name": model.name,
                                "instance_url": model.instance_url,
                                "dimensions": model.embedding_dimensions,
                                "size": model.size,
                                "parameters": model.parameters,
                                "context_window": model.context_window,
                                "max_context_length": model.max_context_length,
                                "base_context_length": model.base_context_length,
                                "custom_context_length": model.custom_context_length,
                                "architecture": model.architecture,
                                "format": model.format,
                                "parent_model": model.parent_model,
                                "capabilities": model.capabilities,
                            }
                        )

        # Remove duplicates (same model on multiple instances)
        unique_models: dict[str, OllamaModel] = {}
        for model in all_models:
            key = f"{model.name}@{model.instance_url}"
            unique_models[key] = model

        return {
            "total_models": len(unique_models),
            "chat_models": chat_models,
            "embedding_models": embedding_models,
            "host_status": host_status,
            "discovery_errors": discovery_errors,
            "unique_model_names": list({model.name for model in unique_models.values()}),
        }


class OllamaNetworkScanner:
    """Handles network communication with Ollama instances."""

    def __init__(self, timeout: int = 30) -> None:
        self.timeout = timeout

    async def fetch_tags(self, instance_url: str) -> dict[str, Any]:
        """Fetches the raw JSON response from the /api/tags endpoint."""
        async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout)) as client:
            base_url = instance_url.rstrip("/").replace("/v1", "")
            tags_url = f"{base_url}/api/tags"
            response = await client.get(tags_url)
            response.raise_for_status()
            return cast(dict[str, Any], response.json())

    async def ping_health(self, instance_url: str) -> tuple[bool, float, int, str]:
        """Pings the instance to check health. Returns (is_healthy, response_time_ms, models_count, error_message)"""
        start_time = time.time()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10)) as client:
                ping_url = f"{instance_url.rstrip('/')}/api/tags"
                response = await client.get(ping_url)
                response.raise_for_status()
                data = response.json()
                models_count = len(data.get("models", []))
                response_time_ms = (time.time() - start_time) * 1000
                return True, response_time_ms, models_count, ""
        except httpx.TimeoutException:
            return False, 0.0, 0, "Connection timeout"
        except httpx.HTTPStatusError as e:
            return False, 0.0, 0, f"HTTP {e.response.status_code}"
        except Exception as e:
            return False, 0.0, 0, str(e)
