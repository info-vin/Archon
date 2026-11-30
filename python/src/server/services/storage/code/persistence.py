import asyncio
import json
import re
from difflib import SequenceMatcher
from typing import Any, cast

from src.server.config.logfire_config import search_logger


def score_block(block: dict[str, Any]) -> float:
    """Calculates a heuristic score for the quality and RAG-value of a code block."""
    score = 0.0
    if block.get("language") and block["language"] not in ["", "text", "plaintext"]:
        score += 10

    code_content = block.get("code", "")
    score += len(code_content) * 0.01

    context_before_len = len(block.get("context_before", ""))
    context_after_len = len(block.get("context_after", ""))
    score += (context_before_len + context_after_len) * 0.005

    full_context_lower = block.get("full_context", "").lower()
    if "python 3.10" in full_context_lower:
        score += 5
    elif "annotated" in code_content.lower():
        score += 3

    return score

# Pre-compiled regular expressions for code normalization
_WHITESPACE_RE = re.compile(r"\s+")
_TYPING_EXT_RE = re.compile(r"from typing_extensions import")
_TYPING_ANN_RE = re.compile(r"from typing import Annotated[^,\n]*,?")
_TYPING_EXT_ANN_RE = re.compile(r"from typing_extensions import Annotated[^,\n]*,?")
_ANN_WRAP_RE = re.compile(r"Annotated\[\s*([^,\]]+)[^]]*\]")
_FASTAPI_PARAM_RE = re.compile(r":\s*Annotated\[[^\]]+\]\s*=")
_TRAILING_COMMA_PAREN_RE = re.compile(r",\s*\)")
_TRAILING_COMMA_BRACKET_RE = re.compile(r",\s*]")


def normalize_code_for_comparison(code: str) -> str:
    """Normalizes code string to improve similarity matching."""
    normalized = _WHITESPACE_RE.sub(" ", code.strip())
    normalized = _TYPING_EXT_RE.sub("from typing import", normalized)
    normalized = _TYPING_ANN_RE.sub("", normalized)
    normalized = _TYPING_EXT_ANN_RE.sub("", normalized)
    normalized = _ANN_WRAP_RE.sub(r"\1", normalized)
    normalized = _FASTAPI_PARAM_RE.sub("=", normalized)
    normalized = _TRAILING_COMMA_PAREN_RE.sub(")", normalized)
    normalized = _TRAILING_COMMA_BRACKET_RE.sub("]", normalized)
    return normalized


def select_best_code_variant(similar_blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """Selects the highest quality code block from a group of similar variants."""
    if len(similar_blocks) == 1:
        return similar_blocks[0]

    best_block = max(similar_blocks, key=score_block)
    variant_count = len(similar_blocks)

    if variant_count > 1:
        languages = [block.get("language", "") for block in similar_blocks if block.get("language")]
        unique_languages = list(set(filter(None, languages)))
        best_block["consolidated_variants"] = variant_count
        if unique_languages:
            best_block["variant_languages"] = unique_languages

    return best_block


def deduplicate_code_blocks(
    code_blocks: list[dict[str, Any]], similarity_threshold: float = 0.85
) -> list[dict[str, Any]]:
    """Deduplicates a list of code blocks based on semantic similarity."""
    if not code_blocks:
        return []

    grouped_blocks = []
    processed_indices = set()

    # Pre-calculate normalized code strings to avoid O(N^2) repeated normalizations
    normalized_codes = [normalize_code_for_comparison(b["code"]) for b in code_blocks]

    # Pre-calculate lengths to allow O(1) upper-bound ratio checks before expensive SequenceMatcher logic
    norm_lengths = [len(norm) for norm in normalized_codes]

    for idx, block1 in enumerate(code_blocks):
        if idx in processed_indices:
            continue
        similar_group = [block1]
        processed_indices.add(idx)

        norm1 = normalized_codes[idx]
        len1 = norm_lengths[idx]

        for jdx, block2 in enumerate(code_blocks):
            if jdx <= idx or jdx in processed_indices:
                continue

            len2 = norm_lengths[jdx]

            # PERFORMANCE: O(1) fast upper-bound length ratio check
            if len1 + len2 > 0 and (2.0 * min(len1, len2) / (len1 + len2)) < similarity_threshold:
                continue

            norm2 = normalized_codes[jdx]

            # PERFORMANCE: Utilize SequenceMatcher heuristic guards
            matcher = SequenceMatcher(None, norm1, norm2)
            if (
                matcher.real_quick_ratio() >= similarity_threshold
                and matcher.quick_ratio() >= similarity_threshold
                and matcher.ratio() >= similarity_threshold
            ):
                similar_group.append(block2)
                processed_indices.add(jdx)

        grouped_blocks.append(select_best_code_variant(similar_group))

    return grouped_blocks




def _get_model_choice_logic() -> str:
    """Get MODEL_CHOICE with direct fallback from credentials or environment."""
    try:
        from src.server.services.credential_service import credential_service

        if credential_service._cache_initialized and "MODEL_CHOICE" in credential_service._cache:
            model = credential_service._cache["MODEL_CHOICE"]
        else:
            from src.server.services.settings_service import SettingsService
            model = SettingsService().get_setting("MODEL_CHOICE")
            if not model:
                raise ValueError("MODEL_CHOICE is not configured in environment or credentials")
        return cast(str, model)
    except Exception as e:
        search_logger.error(f"Error getting model choice logic: {e}")
        raise


def generate_code_example_summary_logic(
    code: str,
    context_before: str,
    context_after: str,
    language: str = "",
    provider: str | None = None,
) -> dict[str, str]:
    """
    Generate a summary and name for a code example using its surrounding context.
    """
    model_choice = _get_model_choice_logic()

    prompt = f"""<context_before>
{context_before[-500:] if len(context_before) > 500 else context_before}
</context_before>

<code_example language="{language}">
{code[:1500] if len(code) > 1500 else code}
</code_example>

<context_after>
{context_after[:500] if len(context_after) > 500 else context_after}
</context_after>

Based on the code example and its surrounding context, provide:
1. A concise, action-oriented name (1-4 words) that describes what this code DOES.
2. A summary (2-3 sentences) that describes what this code example demonstrates.

Format your response as JSON:
{{
  "example_name": "Action-oriented name",
  "summary": "Description"
}}
"""

    try:
        import openai

        from src.server.config.config import get_config
        api_key = get_config().openai_api_key
        if not api_key:
            from src.server.services.credential_service import credential_service

            if credential_service._cache_initialized and "OPENAI_API_KEY" in credential_service._cache:
                cached_key = credential_service._cache["OPENAI_API_KEY"]
                if isinstance(cached_key, dict) and cached_key.get("is_encrypted"):
                    from src.server.services.credentials.crypto_utils import CryptoUtils

                    api_key = CryptoUtils.decrypt_value(cached_key["encrypted_value"])
                else:
                    api_key = cached_key
            else:
                from src.server.config.config import get_config
                api_key = get_config().openai_api_key or ""

        if not api_key:
            raise ValueError("No OpenAI API key available for code summarization")

        client = openai.OpenAI(api_key=api_key)

        from src.server.services.prompt_service import prompt_service
        system_prompt = prompt_service.get_prompt("CODE_EXAMPES_AUDITOR")

        response = client.chat.completions.create(
            model=model_choice,
            messages=[
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )

        raw_content = response.choices[0].message.content
        response_content = raw_content.strip() if raw_content is not None else ""
        if not response_content:
            raise ValueError("LLM returned empty summary")

        result = json.loads(response_content)
        return {
            "example_name": result.get(
                "example_name",
                f"Code Example ({language})" if language else "Code Example",
            ),
            "summary": result.get("summary", "Code example for demonstration purposes."),
        }

    except Exception as e:
        search_logger.error(f"Summarization AI Error: {e}")
        return {
            "example_name": (f"Code Example ({language})" if language else "Code Example"),
            "summary": "Code example for demonstration purposes.",
        }


async def generate_code_summaries_batch_logic(
    service_instance: Any,
    code_blocks: list[dict[str, Any]],
    max_workers: int | None = None,
    progress_callback: Any = None,
    provider: str | None = None,
) -> list[dict[str, str]]:
    """
    Generate summaries for a batch of code blocks concurrently.
    """
    if not code_blocks:
        return []

    # Get max_workers from settings if not provided
    if max_workers is None:
        try:
            from src.server.services.credential_service import credential_service

            if credential_service._cache_initialized and "CODE_SUMMARY_MAX_WORKERS" in credential_service._cache:
                max_workers = int(credential_service._cache["CODE_SUMMARY_MAX_WORKERS"])
            else:
                from src.server.services.settings_service import SettingsService
                max_workers = int(SettingsService().get_setting("CODE_SUMMARY_MAX_WORKERS") or "3")
        except Exception:
            max_workers = 3

    search_logger.info(f"Generating summaries for {len(code_blocks)} code blocks with max_workers={max_workers}")

    # Semaphore to limit concurrent requests
    semaphore = asyncio.Semaphore(max_workers)
    completed_count = 0
    lock = asyncio.Lock()

    async def _sum_single(block: dict[str, Any]) -> dict[str, str]:
        nonlocal completed_count
        async with semaphore:
            # CPU/IO intensive LLM call to thread
            result = await asyncio.to_thread(
                generate_code_example_summary_logic,
                code=block["code"],
                context_before=block.get("context_before", ""),
                context_after=block.get("context_after", ""),
                language=block.get("language", ""),
                provider=provider,
            )
            async with lock:
                completed_count += 1
                if progress_callback:
                    await progress_callback(
                        {
                            "status": "code_summarization",
                            "log": f"Generated {completed_count}/{len(code_blocks)} code summaries",
                        }
                    )
            return result

    tasks = [_sum_single(block) for block in code_blocks]
    results = await asyncio.gather(*tasks)
    return list(results)
