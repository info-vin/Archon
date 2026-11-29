"""Sanitization rules for provider error text. No live provider calls."""

import pytest

from src.server.services.embeddings.provider_error_adapters import (
    AnthropicErrorAdapter,
    GoogleAIErrorAdapter,
    OpenAIErrorAdapter,
    ProviderErrorFactory,
)

OPENAI_KEY = "sk-" + ("a" * 48)
GOOGLE_KEY = "AIza" + ("b" * 35)
ANTHROPIC_KEY = "sk-ant-" + ("c" * 12)


def test_adapters_reject_empty_and_oversized_messages() -> None:
    samples = [
        (OpenAIErrorAdapter(), "OpenAI API encountered an error"),
        (GoogleAIErrorAdapter(), "Google AI API encountered an error"),
        (AnthropicErrorAdapter(), "Anthropic API encountered an error"),
    ]
    for adapter, marker in samples:
        assert marker in adapter.sanitize_error_message("")
        assert marker in adapter.sanitize_error_message("   ")
        assert marker in adapter.sanitize_error_message(None)  # type: ignore[arg-type]
        assert marker in adapter.sanitize_error_message("x" * 2001)


def test_openai_redacts_identifiers_and_hides_sensitive_words() -> None:
    adapter = OpenAIErrorAdapter()
    message = (
        f"failed {OPENAI_KEY} org-{'d' * 20} proj_{'e' * 10} req_{'f' * 10} "
        "Bearer abc.def-ghi https://api.openai.com/v1/chat"
    )
    sanitized = adapter.sanitize_error_message(message)
    assert OPENAI_KEY not in sanitized
    assert "[REDACTED_KEY]" in sanitized
    assert "[REDACTED_ORG]" in sanitized
    assert "[REDACTED_PROJECT]" in sanitized
    assert "[REDACTED_REQUEST]" in sanitized
    assert "Bearer [REDACTED_TOKEN]" in sanitized
    assert "[REDACTED_URL]" in sanitized
    assert "internal" not in sanitized
    assert "quota" in adapter.sanitize_error_message("quota exceeded")
    assert "OpenAI API encountered" in adapter.sanitize_error_message("the internal endpoint failed")
    assert adapter.get_provider_name() == "openai"


def test_google_and_anthropic_redact_their_own_tokens() -> None:
    google = GoogleAIErrorAdapter()
    google_message = (
        f"{GOOGLE_KEY} https://storage.googleapis.com/bucket https://lh3.googleusercontent.com/a "
        f"projects/demo ya29.fake-token Bearer abc.def"
    )
    hidden = google.sanitize_error_message(google_message)
    assert GOOGLE_KEY not in hidden
    assert "Google AI API encountered" in hidden
    assert "retry later" == google.sanitize_error_message("retry later")
    assert google.get_provider_name() == "google"

    anthropic = AnthropicErrorAdapter()
    anthropic_message = f"{ANTHROPIC_KEY} https://api.anthropic.com/v1 Bearer abc.def"
    cleaned = anthropic.sanitize_error_message(anthropic_message)
    assert ANTHROPIC_KEY not in cleaned
    assert "[REDACTED_KEY]" in cleaned
    assert "[REDACTED_URL]" in cleaned
    assert "Anthropic API encountered" in anthropic.sanitize_error_message("internal server")
    assert anthropic.sanitize_error_message("rate limited") == "rate limited"
    assert anthropic.get_provider_name() == "anthropic"


@pytest.mark.parametrize(
    ("message", "provider"),
    [
        ("", "openai"),
        ("claude said no", "anthropic"),
        (ANTHROPIC_KEY, "anthropic"),
        ("vertex ai rejected it", "google"),
        (GOOGLE_KEY, "google"),
        ("googleapis timeout", "google"),
        ("gpt quota", "openai"),
        (OPENAI_KEY, "openai"),
        ("unknown vendor", "openai"),
    ],
)
def test_factory_detects_and_sanitizes(message: str, provider: str) -> None:
    assert ProviderErrorFactory.detect_provider_from_error(message) == provider
    adapter = ProviderErrorFactory.get_adapter(provider)
    assert adapter.get_provider_name() == provider
    assert ProviderErrorFactory.get_adapter("NO-SUCH") is ProviderErrorFactory._adapters["openai"]
    sanitized = ProviderErrorFactory.sanitize_provider_error(message or "quota exceeded", provider)
    assert OPENAI_KEY not in sanitized
    assert GOOGLE_KEY not in sanitized
    assert ANTHROPIC_KEY not in sanitized
