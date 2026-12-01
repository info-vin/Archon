"""
Batch processing logic for embedding services.
"""

import asyncio
import inspect
from typing import Any, cast

import httpx
import openai

from ...config.logfire_config import safe_span, search_logger
from ..credential_service import credential_service
from ..credentials.provider_configs import get_embedding_provider_configs
from ..llm_provider_service import create_embedding_client
from ..threading_service import get_threading_service
from .embedding_exceptions import (
    EmbeddingAPIError,
    EmbeddingBatchResult,
)


def _is_rate_limit_error(e: Exception, error_message: str) -> bool:
    return (
        isinstance(e, openai.RateLimitError)
        or "429" in error_message
        or "rate limit" in error_message
        or "resource_exhausted" in error_message
        or "quota" in error_message
    )


async def _embed_offline(texts: list[str]) -> EmbeddingBatchResult:
    from ...config.model_ssot import get_model_path

    offline_model = get_model_path("OFFLINE_EMBEDDING")
    search_logger.info(f"OFFLINE_MODE is enabled. Generating embeddings locally using '{offline_model}'.")
    try:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(offline_model)
        loop = asyncio.get_event_loop()
        embeddings_np = await loop.run_in_executor(
            None, lambda: model.encode(texts, show_progress_bar=False)
        )
        result = EmbeddingBatchResult()
        for text_item, emb in zip(texts, embeddings_np, strict=False):
            result.add_success(emb.tolist(), text_item)
        return result
    except Exception as e:
        search_logger.error(f"Failed to generate local embeddings: {e}", exc_info=True)
        result = EmbeddingBatchResult()
        final_error = EmbeddingAPIError(f"Local embedding failure: {str(e)}", original_error=e)
        for text_item in texts:
            result.add_failure(text_item, final_error)
        return result


def _normalize_texts(texts: list[str]) -> list[str]:
    validated_texts: list[str] = []
    for i, text in enumerate(texts):
        if isinstance(text, str):
            validated_texts.append(text)
            continue
        search_logger.error(f"Invalid text type at index {i}: {type(text)}, value: {text}", exc_info=True)
        try:
            validated_texts.append(str(text))
        except Exception as e:
            search_logger.error(f"Failed to convert text at index {i} to string: {e}", exc_info=True)
            validated_texts.append("")
    return validated_texts


async def _close_embedding_client(client: openai.AsyncOpenAI | None) -> None:
    if not client:
        return
    try:
        close_method = getattr(client, "close", None)
        if callable(close_method):
            if inspect.iscoroutinefunction(close_method) or inspect.isawaitable(close_method):
                await close_method()
            else:
                close_method()
        elif hasattr(client, "aclose"):
            await client.aclose()
    except Exception as cleanup_err:
        search_logger.warning(f"Error closing client: {cleanup_err}")


async def _call_embedding_api(
    client: Any,
    config: dict[str, Any],
    provider_name: str,
    batch: list[str],
    embedding_dimensions: int,
    result: EmbeddingBatchResult,
) -> None:
    if provider_name == "google":
        from google import genai
        from google.genai import types

        from ...config.config import get_config

        stable_model = config.get("embedding_model")
        if not stable_model:
            raise ValueError("embedding_model is not configured in provider settings")
        api_key_to_use = (
            (config.get("api_key") or get_config().gemini_api_key or "")
            .strip()
            .strip('"')
            .strip("'")
        )
        client_g = genai.Client(api_key=api_key_to_use)
        embed_config = (
            types.EmbedContentConfig(output_dimensionality=embedding_dimensions)
            if "embedding-001" not in stable_model.lower()
            else None
        )
        resp = await client_g.aio.models.embed_content(
            model=stable_model,
            contents=cast(Any, batch),
            config=embed_config,
        )
        if not resp.embeddings or len(resp.embeddings) != len(batch):
            raise EmbeddingAPIError("Google API returned unexpected number of embeddings")
        for emb, text_item in zip(resp.embeddings, batch, strict=False):
            if emb.values is not None:
                result.add_success(emb.values[:embedding_dimensions], text_item)
        return

    embedding_model = config.get("embedding_model")
    response = await client.embeddings.create(
        model=embedding_model,
        input=batch,
        dimensions=embedding_dimensions,
    )
    for item, text_item in zip(response.data, batch, strict=False):
        result.add_success(item.embedding[:embedding_dimensions], text_item)


async def _run_batch_with_retries(
    client: Any,
    config: dict[str, Any],
    provider_name: str,
    batch: list[str],
    batch_index: int,
    embedding_dimensions: int,
    result: EmbeddingBatchResult,
) -> None:
    retry_count = 0
    max_retries = 6
    while retry_count < max_retries:
        try:
            await _call_embedding_api(
                client, config, provider_name, batch, embedding_dimensions, result
            )
            return
        except Exception as e:
            error_message = str(e).lower()
            if not _is_rate_limit_error(e, error_message):
                raise
            if "insufficient_quota" in error_message and "openai" in str(type(e)).lower():
                search_logger.error(f"Provider {provider_name} has insufficient quota.", exc_info=True)
                raise
            retry_count += 1
            if retry_count >= max_retries:
                search_logger.error(
                    f"Rate limit retries exceeded for provider {provider_name}. Batch {batch_index}.",
                    exc_info=True,
                )
                raise
            wait_time = min(2**retry_count, 30)
            search_logger.warning(
                f"Rate limit hit for {provider_name}. Batch {batch_index}. Waiting {wait_time}s before retry {retry_count}/{max_retries}"
            )
            await asyncio.sleep(wait_time)


async def _embed_with_provider(
    config: dict[str, Any],
    texts: list[str],
    threading_service: Any,
    progress_callback: Any | None,
    result: EmbeddingBatchResult,
) -> EmbeddingBatchResult:
    client: openai.AsyncOpenAI | None = None
    provider_name = str(config.get("provider", "unknown"))

    try:
        search_logger.info(f"Attempting embedding creation with provider: {provider_name}")
        client = await create_embedding_client(config)
        rag_settings = await credential_service.get_credentials_by_category("rag_strategy")
        batch_size = int(rag_settings.get("EMBEDDING_BATCH_SIZE", "100"))
        embedding_dimensions = int(rag_settings.get("EMBEDDING_DIMENSIONS", "768"))

        all_batches_succeeded = True
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            batch_index = i // batch_size
            batch_tokens = int(sum(text.count(" ") + 1 for text in batch) * 1.3)

            rate_limit_callback = None
            if progress_callback:
                async def rate_limit_callback(data: dict[str, Any], res: Any = result) -> None:
                    processed = res.success_count + res.failure_count
                    await progress_callback(
                        f"Rate limited: {data.get('message', 'Waiting...')}",
                        (processed / len(texts)) * 100,
                    )

            try:
                async with threading_service.rate_limited_operation(batch_tokens, rate_limit_callback):
                    await _run_batch_with_retries(
                        client, config, provider_name, batch, batch_index, embedding_dimensions, result
                    )
            except Exception as e:
                if isinstance(
                    e,
                    (openai.AuthenticationError, openai.PermissionDeniedError, openai.APIConnectionError, httpx.RequestError),
                ) or _is_rate_limit_error(e, str(e).lower()):
                    raise
                all_batches_succeeded = False
                search_logger.error(f"Batch {batch_index} failed for provider {provider_name}: {e}", exc_info=True)
                for text in batch:
                    result.add_failure(
                        text,
                        EmbeddingAPIError(f"Batch {batch_index} failed: {e}", original_error=e),
                        batch_index,
                    )

            if progress_callback:
                processed = result.success_count + result.failure_count
                msg = f"Processed {processed}/{len(texts)} texts"
                if result.has_failures:
                    msg += f" ({result.failure_count} failed)"
                await progress_callback(msg, (processed / len(texts)) * 100)
            await asyncio.sleep(0.01)

        if not all_batches_succeeded:
            raise EmbeddingAPIError(f"Provider {provider_name} failed on one or more batches.")
        return result
    finally:
        await _close_embedding_client(client)


async def create_embeddings_batch(
    texts: list[str],
    progress_callback: Any | None = None,
) -> EmbeddingBatchResult:
    """Create embeddings for multiple texts with graceful failure handling and provider failover."""
    if not texts:
        return EmbeddingBatchResult()

    from ...config.config import get_config

    if get_config().offline_mode:
        return await _embed_offline(texts)

    texts = _normalize_texts(texts)
    result = EmbeddingBatchResult()
    threading_service = get_threading_service()

    with safe_span("create_embeddings_batch", text_count=len(texts), total_chars=sum(len(t) for t in texts)) as span:
        try:
            configs = await get_embedding_provider_configs(credential_service)
            if not configs:
                raise ValueError("No valid embedding providers configured.")

            last_exception: Exception | None = None
            for idx, config in enumerate(configs):
                result = EmbeddingBatchResult()
                provider_name = config.get("provider", "unknown")
                is_last_provider = idx == len(configs) - 1
                try:
                    await _embed_with_provider(
                        cast(dict[str, Any], config), texts, threading_service, progress_callback, result
                    )
                    span.set_attribute("provider_used", provider_name)
                    return result
                except Exception as e:
                    last_exception = e
                    search_logger.warning(
                        f"Provider '{provider_name}' failed with {type(e).__name__}: {e}. Trying next if available."
                    )
                    if is_last_provider:
                        search_logger.error(
                            f"All embedding providers failed. Final source of failure '{provider_name}': {e}",
                            exc_info=True,
                        )
                        raise

            if last_exception:
                raise last_exception
            raise ValueError("No embedding providers were attempted. Please verify API Key configurations in Settings.")
        except Exception as e:
            span.set_attribute("catastrophic_failure", True)
            search_logger.error(f"Catastrophic failure in batch embedding: {e}", exc_info=True)
            processed_count = result.success_count + result.failure_count
            if processed_count < len(texts):
                final_error = EmbeddingAPIError(f"Catastrophic failure: {str(e)}", original_error=e)
                for text in texts[processed_count:]:
                    result.add_failure(text, final_error)
            return result
