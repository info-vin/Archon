"""Consolidated RAG configuration, remote reranking, and result formatting helpers."""

from typing import Any, TypedDict, cast

import httpx

from ...config.logfire_config import get_logger


def get_setting(key: str, default: str = "false") -> str:
    """Get a setting from credential service (SSOT)."""
    try:
        from src.server.services.settings_service import SettingsService
        from src.server.utils import get_supabase_client

        settings_service = SettingsService(get_supabase_client())
        all_settings = settings_service.get_all_settings()
        if key in all_settings:
            return str(all_settings[key])
        return default
    except Exception:
        return default


def get_bool_setting(key: str, default: bool = False) -> bool:
    """Get a boolean setting from credential service."""
    value = get_setting(key, "false" if not default else "true")
    return value.lower() in ("true", "1", "yes", "on")


logger = get_logger(__name__)


async def execute_remote_rerank(
    agents_url: str, query: str, results: list[dict], content_key: str, top_k: int, fallback_strategy: Any = None
) -> list[dict]:
    """Performs reranking via remote agents service (Phase 4.6.28)."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{agents_url}/ml/rerank",
                json={
                    "query": query,
                    "results": results,
                    "content_key": content_key,
                    "top_k": top_k,
                },
            )
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    logger.info("Remote reranking successful via Agents service.")
                    return cast(list[dict[str, Any]], data.get("results", []))

            logger.warning(f"Remote rerank failed (Status {response.status_code}). Falling back...")
    except Exception as e:
        logger.warning(f"Remote rerank connection error: {e}. Falling back...")

    # Fallback to local if available, else return original
    if fallback_strategy:
        fallback_results = await fallback_strategy.rerank_results(query, results, top_k=top_k, content_key=content_key)
        return cast(list[dict], fallback_results)
    return results[:top_k]



class CodeContext(TypedDict, total=False):
    """DTO for code extraction context."""
    language: str
    framework: str
    file_path: str
    line_range: str
    content_length: int
    line_count: int


def extract_code_context(result: dict[str, Any]) -> CodeContext:
    """
    Extract additional context information from a code example result.

    Args:
        result: Raw search result from database

    Returns:
        CodeContext with contextual information
    """
    context: CodeContext = {}

    metadata = result.get("metadata", {})
    if isinstance(metadata, dict):
        if "language" in metadata:
            context["language"] = metadata["language"]
        if "framework" in metadata:
            context["framework"] = metadata["framework"]
        if "file_path" in metadata:
            context["file_path"] = metadata["file_path"]
        if "line_start" in metadata and "line_end" in metadata:
            context["line_range"] = f"{metadata['line_start']}-{metadata['line_end']}"

    content = result.get("content", "")
    if content:
        context["content_length"] = len(content)
        context["line_count"] = content.count("\n") + 1

    return context

