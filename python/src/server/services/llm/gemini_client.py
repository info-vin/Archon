"""Shared Gemini API client helper with ordered GEMINI_API_KEY -> GOOGLE_API_KEY fallback."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import openai
from google import genai

from ...config.logfire_config import get_logger
from ...utils.retry_utils import retry_with_backoff
from .clients import resolve_open_fallback_target

logger = get_logger(__name__)


async def get_gemini_api_keys() -> list[str]:
    """Return deduplicated candidate Gemini keys in priority order."""
    from ..credential_service import credential_service

    primary_key = await credential_service.get_credential("GEMINI_API_KEY")
    backup_key = await credential_service.get_credential("GOOGLE_API_KEY")
    return list(dict.fromkeys(k for k in (primary_key, backup_key) if k))


def _is_quota_429_error(err: Exception) -> bool:
    txt = str(err).lower()
    return "429" in txt or "resource_exhausted" in txt or "quota" in txt


def _build_fallback_messages(contents: Any, config: Any) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    sys_inst = str(getattr(config, "system_instruction", "") or "").strip()
    if getattr(config, "response_mime_type", None) == "application/json" and "json" not in sys_inst.lower():
        sys_inst = f"{sys_inst}\nReturn valid JSON only.".strip()
    if sys_inst:
        messages.append({"role": "system", "content": sys_inst})
    user_text = contents if isinstance(contents, str) else "\n".join(str(p) for p in contents) if isinstance(contents, (list, tuple)) else str(contents)
    messages.append({"role": "user", "content": user_text})
    return messages


async def _fallback_to_open_model_on_429(contents: Any, config: Any, context_label: str) -> Any | None:
    """Reuse HF_FALLBACK_MODEL / OLLAMA_FALLBACK_MODEL when all Gemini keys hit 429."""
    modalities = [str(m).upper() for m in (getattr(config, "response_modalities", None) or [])]
    if "AUDIO" in modalities or "IMAGE" in modalities:
        return None

    messages = _build_fallback_messages(contents, config)
    targets: list[tuple[str, str, str, str]] = []
    for tier, lbl in (("hf", "HF"), ("ollama", "Ollama")):
        try:
            model_name, base_url, api_key = await resolve_open_fallback_target(tier)
            targets.append((lbl, model_name, base_url, api_key))
        except Exception:
            pass

    for provider_lbl, model_name, base_url, api_key in targets:
        client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
        try:
            resp = await client.chat.completions.create(model=model_name, messages=messages)  # type: ignore[arg-type]
            txt = (resp.choices[0].message.content or "") if resp.choices else ""
            usage = getattr(resp, "usage", None)
            logger.warning(f"{context_label}: Gemini 429 exhausted; served via {provider_lbl} fallback ({model_name}).")
            return SimpleNamespace(
                text=txt,
                usage_metadata=SimpleNamespace(
                    prompt_token_count=getattr(usage, "prompt_tokens", 0) or 0,
                    candidates_token_count=getattr(usage, "completion_tokens", 0) or 0,
                ),
            )
        except Exception as fb_err:
            logger.warning(f"{context_label}: {provider_lbl} 429 fallback failed: {fb_err}")
        finally:
            await client.close()
    return None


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
) -> Any:
    """Generate content trying each Gemini key, then HF/Ollama fallback on 429 exhaustion."""
    keys = candidate_keys if candidate_keys is not None else await get_gemini_api_keys()
    if not keys:
        raise ValueError("GEMINI_API_KEY and GOOGLE_API_KEY missing.")

    last_error: Exception | None = None
    for idx, api_key in enumerate(keys):
        client = client_cls(api_key=api_key)

        @retry_with_backoff(max_retries=max_retries, initial_delay=initial_delay)
        async def _call_gemini(active_client: Any = client) -> Any:
            kwargs: dict[str, Any] = {"model": model, "contents": contents}
            if config is not None:
                kwargs["config"] = config
            return await active_client.aio.models.generate_content(**kwargs)

        try:
            return await _call_gemini()
        except Exception as err:
            last_error = err
            if idx < len(keys) - 1:
                logger.warning(f"{context_label}: Key #{idx + 1} failed ({err}); trying fallback key.")
            elif _is_quota_429_error(err):
                fallback_resp = await _fallback_to_open_model_on_429(contents, config, context_label)
                if fallback_resp is not None:
                    return fallback_resp
                raise
            else:
                raise

    if last_error is not None:
        raise last_error
    raise RuntimeError(f"{context_label}: Exhausted Gemini keys without response.")
