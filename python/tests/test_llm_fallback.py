from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import openai
import pytest

from src.server.services.credential_service import credential_service
from src.server.services.credentials import provider_configs
from src.server.services.llm.base import DEFAULT_LLM_CONTEXT_TYPE, LLMContextType
from src.server.services.llm.clients import get_llm_client


# Pass-through retry decorator to eliminate exponential backoff delays in tests
def dummy_retry_decorator(*args, **kwargs):
    def decorator(func):
        return func
    return decorator

@pytest.fixture(autouse=True)
def mock_retry():
    with patch("src.server.utils.retry_utils.retry_with_backoff", dummy_retry_decorator):
        yield

@pytest.fixture(autouse=True)
def reset_active_tier():
    credential_service.set_active_tier(1)
    yield
    credential_service.set_active_tier(1)

@pytest.fixture
def mock_provider_config():
    return {
        "provider": "google",
        "api_key": "test-key",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "chat_model": "gemini-3.1-flash",
        "embedding_model": "text-embedding-004",
    }

@pytest.mark.asyncio
@patch("openai.AsyncOpenAI")
async def test_fallback_self_healing_on_success(mock_openai, mock_provider_config):
    """Test that active tier is set to 1 and self-healed when Tier 1 call succeeds."""
    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    mock_client.aclose = AsyncMock()
    mock_openai.return_value = mock_client

    mock_response = MagicMock()
    mock_response.choices = [MagicMock(message=MagicMock(content="Hello World"))]
    mock_client.chat.completions.create = AsyncMock(return_value=mock_response)

    with patch.object(provider_configs, "get_active_provider", AsyncMock(return_value=mock_provider_config)), \
         patch.object(credential_service, "get_credential", AsyncMock(return_value="0")), \
         patch.object(credential_service, "set_active_tier") as mock_set_tier:

        async with get_llm_client() as client:
            res = await client.chat.completions.create(messages=[{"role": "user", "content": "test"}])
            assert res.choices[0].message.content == "Hello World"
            mock_set_tier.assert_called_with(1)

@pytest.mark.asyncio
@patch("openai.AsyncOpenAI")
async def test_fallback_to_tier2_huggingface_on_rate_limit(mock_openai, mock_provider_config):
    """Test that a 429 RateLimitError triggers Tier 2 fallback to Hugging Face."""
    # Mock Tier 1 Client (raises 429)
    mock_tier1_client = MagicMock()
    mock_tier1_client.close = AsyncMock()
    mock_tier1_client.aclose = AsyncMock()
    response = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com/v1"))
    mock_tier1_client.chat.completions.create = AsyncMock(side_effect=openai.RateLimitError("Rate Limit Exceeded", response=response, body=None))

    # Mock Tier 2 Client (succeeds)
    mock_hf_client = MagicMock()
    mock_hf_client.close = AsyncMock()
    mock_hf_client.aclose = AsyncMock()
    mock_hf_response = MagicMock()
    mock_hf_response.choices = [MagicMock(message=MagicMock(content="HF Response"))]
    mock_hf_client.chat.completions.create = AsyncMock(return_value=mock_hf_response)

    # Configure sequence of instantiations
    mock_openai.side_effect = [mock_tier1_client, mock_hf_client]

    mock_creds_dict = {
        "forced_fallback_tier": "0",
        "HF_TOKEN": "test-hf-token"
    }

    with patch.object(provider_configs, "get_active_provider", AsyncMock(return_value=mock_provider_config)), \
         patch.object(credential_service, "get_credential", AsyncMock(side_effect=lambda key, default=None: mock_creds_dict.get(key, ""))), \
         patch.object(credential_service, "set_active_tier") as mock_set_tier:

        async with get_llm_client() as client:
            res = await client.chat.completions.create(messages=[{"role": "user", "content": "test"}])
            assert res.choices[0].message.content == "HF Response"
            mock_set_tier.assert_any_call(2)

@pytest.mark.asyncio
@patch("openai.AsyncOpenAI")
async def test_fallback_to_tier3_ollama_on_connection_error(mock_openai, mock_provider_config):
    """Test that a connection error bypasses Tier 2 and falls back directly to Ollama (Tier 3)."""
    # Mock Tier 1 Client (raises ConnectionError)
    mock_tier1_client = MagicMock()
    mock_tier1_client.close = AsyncMock()
    mock_tier1_client.aclose = AsyncMock()
    mock_tier1_client.chat.completions.create = AsyncMock(side_effect=openai.APIConnectionError(request=httpx.Request("POST", "https://api.openai.com/v1")))

    # Mock Tier 3 Client (succeeds)
    mock_ollama_client = MagicMock()
    mock_ollama_client.close = AsyncMock()
    mock_ollama_client.aclose = AsyncMock()
    mock_ollama_response = MagicMock()
    mock_ollama_response.choices = [MagicMock(message=MagicMock(content="Ollama Response"))]
    mock_ollama_client.chat.completions.create = AsyncMock(return_value=mock_ollama_response)

    # Configure sequence of instantiations
    mock_openai.side_effect = [mock_tier1_client, mock_ollama_client]

    mock_creds_dict = {
        "forced_fallback_tier": "0",
        "HF_TOKEN": "test-hf-token"
    }

    with patch.object(provider_configs, "get_active_provider", AsyncMock(return_value=mock_provider_config)), \
         patch.object(credential_service, "get_credential", AsyncMock(side_effect=lambda key, default=None: mock_creds_dict.get(key, ""))), \
         patch.object(credential_service, "set_active_tier") as mock_set_tier:

        async with get_llm_client() as client:
            res = await client.chat.completions.create(messages=[{"role": "user", "content": "test"}])
            assert res.choices[0].message.content == "Ollama Response"
            mock_set_tier.assert_any_call(3)

@pytest.mark.asyncio
@patch("openai.AsyncOpenAI")
async def test_human_override_forces_fallback_tier(mock_openai, mock_provider_config):
    """Test that forced_fallback_tier manually redirects routing."""
    # Mock Tier 1 Client (should not be called for completion)
    mock_tier1_client = MagicMock()
    mock_tier1_client.close = AsyncMock()
    mock_tier1_client.aclose = AsyncMock()

    # Mock Tier 3 Client (succeeds)
    mock_ollama_client = MagicMock()
    mock_ollama_client.close = AsyncMock()
    mock_ollama_client.aclose = AsyncMock()
    mock_ollama_response = MagicMock()
    mock_ollama_response.choices = [MagicMock(message=MagicMock(content="Forced Ollama Response"))]
    mock_ollama_client.chat.completions.create = AsyncMock(return_value=mock_ollama_response)

    # Configure sequence of instantiations
    mock_openai.side_effect = [mock_tier1_client, mock_ollama_client]

    mock_creds_dict = {
        "forced_fallback_tier": "3",
    }

    with patch.object(provider_configs, "get_active_provider", AsyncMock(return_value=mock_provider_config)), \
         patch.object(credential_service, "get_credential", AsyncMock(side_effect=lambda key, default=None: mock_creds_dict.get(key, ""))), \
         patch.object(credential_service, "set_active_tier") as mock_set_tier:

        async with get_llm_client() as client:
            res = await client.chat.completions.create(messages=[{"role": "user", "content": "test"}])
            assert res.choices[0].message.content == "Forced Ollama Response"
            mock_set_tier.assert_called_with(3)
            # Ensure Tier 1 was never called for completion
            mock_tier1_client.chat.completions.create.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("custom_context_type", "expected_context_type"),
    [
        (LLMContextType.EXTRACTION_DATA_PARSE, LLMContextType.EXTRACTION_DATA_PARSE),
        (None, DEFAULT_LLM_CONTEXT_TYPE),
    ],
)
@patch("openai.AsyncOpenAI")
async def test_get_llm_client_propagates_context_type_to_usage_logging(
    mock_openai, mock_provider_config, custom_context_type, expected_context_type
):
    """Verify get_llm_client propagates explicit context_type and falls back to SSOT default."""
    import asyncio

    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    mock_client.aclose = AsyncMock()
    mock_openai.return_value = mock_client

    mock_usage = MagicMock(prompt_tokens=12, completion_tokens=8)
    mock_response = MagicMock(usage=mock_usage, choices=[MagicMock(message=MagicMock(content="ok"))])
    mock_client.chat.completions.create = AsyncMock(return_value=mock_response)

    mock_log_usage = AsyncMock()
    kwargs = {"context_type": custom_context_type} if custom_context_type is not None else {}

    with patch.object(provider_configs, "get_active_provider", AsyncMock(return_value=mock_provider_config)), \
         patch.object(credential_service, "get_credential", AsyncMock(return_value="0")), \
         patch("src.server.services.token_usage_service.TokenUsageService.log_usage", mock_log_usage):

        async with get_llm_client(**kwargs) as client:
            await client.chat.completions.create(model="gemini-3.1-flash", messages=[{"role": "user", "content": "hi"}])
            await asyncio.sleep(0)

    mock_log_usage.assert_awaited_once()
    assert mock_log_usage.await_args.kwargs["context_type"] == expected_context_type


@pytest.mark.asyncio
@patch("openai.AsyncOpenAI")
async def test_gemini_client_falls_back_to_hf_on_429_exhaustion(mock_openai):
    """Verify generate_content_with_fallback falls back to HF_FALLBACK_MODEL when all Gemini keys hit 429."""
    from src.server.services.llm.gemini_client import generate_content_with_fallback

    class _QuotaClient:
        def __init__(self, api_key: str):
            self.aio = MagicMock()
            self.aio.models.generate_content = AsyncMock(side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"))

    hf_client = MagicMock()
    hf_client.close = AsyncMock()
    hf_client.chat.completions.create = AsyncMock(
        return_value=MagicMock(
            choices=[MagicMock(message=MagicMock(content="HF 429 Fallback Output"))],
            usage=MagicMock(prompt_tokens=15, completion_tokens=9),
        )
    )
    mock_openai.return_value = hf_client

    with patch.object(credential_service, "get_credential", AsyncMock(side_effect=lambda k, default=None: "hf-tok" if k == "HF_TOKEN" else "")):
        res = await generate_content_with_fallback(
            model="models/gemini-3.5-flash-lite",
            contents="分析士盟集團",
            candidate_keys=["k1", "k2"],
            max_retries=0,
            client_cls=_QuotaClient,
        )

    assert res.text == "HF 429 Fallback Output"
    assert res.usage_metadata.prompt_token_count == 15
