"""Shared Gemini API client helper with ordered GEMINI_API_KEY -> GOOGLE_API_KEY fallback."""

from __future__ import annotations

import asyncio
from typing import Any

from google import genai

from ...config.logfire_config import get_logger
from ...utils.retry_utils import retry_with_backoff

logger = get_logger(__name__)

DEFAULT_GEMINI_CALL_TIMEOUT_SECS = 120.0


async def get_gemini_api_keys() -> list[str]:
    """Return deduplicated candidate Gemini keys in priority order."""
    from ..credential_service import credential_service

    primary_key = await credential_service.get_credential("GEMINI_API_KEY")
    backup_key = await credential_service.get_credential("GOOGLE_API_KEY")
    return list(dict.fromkeys(k for k in (primary_key, backup_key) if k))


async def generate_content_with_fallback(
    *,
    model: str,
    contents: Any,
    config: Any = None,
    candidate_keys: list[str] | None = None,
    max_retries: int = 2,
    initial_delay: float = 1.0,
    client_cls: Any = genai.Client,
    context_label: str = "GeminiClient",
    timeout_secs: float | None = DEFAULT_GEMINI_CALL_TIMEOUT_SECS,
) -> Any:
    """Generate content trying each Gemini key in order with per-attempt timeout."""
    keys = candidate_keys if candidate_keys is not None else await get_gemini_api_keys()
    if not keys:
        raise ValueError("GEMINI_API_KEY and GOOGLE_API_KEY missing.")
    if timeout_secs is not None and timeout_secs <= 0:
        raise ValueError(f"timeout_secs must be positive, got {timeout_secs!r}")

    last_error: Exception | None = None
    for idx, api_key in enumerate(keys):
        client = client_cls(api_key=api_key)

        @retry_with_backoff(max_retries=max_retries, initial_delay=initial_delay)
        async def _call_gemini(active_client: Any = client) -> Any:
            kwargs: dict[str, Any] = {"model": model, "contents": contents}
            if config is not None:
                kwargs["config"] = config
            coro = active_client.aio.models.generate_content(**kwargs)
            if timeout_secs is not None:
                return await asyncio.wait_for(coro, timeout=timeout_secs)
            return await coro

        try:
            return await _call_gemini()
        except TimeoutError:
            logger.error(f"{context_label}: Key #{idx + 1} timed out; aborting without retry or key fallback (unknown billing).")
            raise
        except Exception as err:
            last_error = err
            if idx < len(keys) - 1:
                logger.warning(f"{context_label}: Key #{idx + 1} failed ({err}); trying fallback key.")
            else:
                raise

    if last_error is not None:
        raise last_error
    raise RuntimeError(f"{context_label}: Exhausted Gemini keys without response.")
