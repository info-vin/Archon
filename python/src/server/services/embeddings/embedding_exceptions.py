"""
Custom exceptions for embedding service failures.

These exceptions follow the principle: "fail fast and loud" for data integrity issues,
while allowing batch processes to continue by skipping failed items.
"""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class EmbeddingError(Exception):
    """Base exception for all embedding-related errors."""

    def __init__(
        self,
        message: str,
        text_preview: str | None = None,
        batch_index: int | None = None,
        **kwargs: Any,
    ) -> None:
        """
        Initialize embedding error with context.

        Args:
            message: Error description
            text_preview: Preview of text that failed (max 200 chars)
            batch_index: Index in batch if applicable
            **kwargs: Additional metadata (e.g., error_type, retry_count)
        """
        self.text_preview = text_preview[:200] if text_preview else None
        self.batch_index = batch_index
        self.metadata = kwargs
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        """Convert exception to dictionary for JSON serialization."""
        return {
            "error_type": self.__class__.__name__,
            "message": str(self),
            "text_preview": self.text_preview,
            "batch_index": self.batch_index,
            "metadata": self.metadata,
        }


class EmbeddingQuotaExhaustedError(EmbeddingError):
    """
    Raised when API quota is exhausted.

    This is a CRITICAL error that should stop the entire process
    as continuing would be pointless without ability to create embeddings.
    """

    def __init__(self, message: str, tokens_used: int | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.tokens_used = tokens_used
        if tokens_used:
            self.metadata["tokens_used"] = tokens_used


class EmbeddingRateLimitError(EmbeddingError):
    """
    Raised when rate limit is hit after max retries.

    This error should skip the current batch but allow the process to continue
    with other batches after appropriate delay.
    """

    def __init__(self, message: str, retry_count: int = 0, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_count = retry_count
        self.metadata["retry_count"] = retry_count


class EmbeddingAsyncContextError(EmbeddingError):
    """
    Raised when sync embedding function is called from async context.

    This indicates a code design issue that needs to be fixed by using
    the async version of the function.
    """

    pass


class EmbeddingAPIError(EmbeddingError):
    """
    Raised for general API failures (network, invalid response, etc).

    These errors should skip the affected item but allow the process
    to continue with other items.
    """

    def __init__(self, message: str, original_error: Exception | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.original_error = original_error
        if original_error:
            self.metadata["original_error_type"] = type(original_error).__name__
            self.metadata["original_error_message"] = str(original_error)


class EmbeddingValidationError(EmbeddingError):
    """
    Raised when embedding validation fails (e.g., zero vector detected).

    This should never happen in normal operation but indicates
    a serious issue if it does.
    """

    def __init__(self, message: str, embedding_sample: list[float] | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        if embedding_sample:
            # Store first 10 values as sample
            self.metadata["embedding_sample"] = embedding_sample[:10]


@dataclass
class EmbeddingBatchResult:
    """Result of batch embedding creation with success/failure tracking."""

    embeddings: list[list[float]] = field(default_factory=list)
    failed_items: list[dict[str, Any]] = field(default_factory=list)
    success_count: int = 0
    failure_count: int = 0
    texts_processed: list[str] = field(default_factory=list)

    def add_success(self, embedding: list[float], text: str) -> None:
        self.embeddings.append(embedding)
        self.texts_processed.append(text)
        self.success_count += 1

    def add_failure(self, text: str, error: Exception, batch_index: int | None = None) -> None:
        error_dict = {
            "text": text[:200] if text else None,
            "error": str(error),
            "error_type": type(error).__name__,
            "batch_index": batch_index,
        }
        if isinstance(error, EmbeddingError):
            error_dict.update(error.to_dict())
        self.failed_items.append(error_dict)
        self.failure_count += 1

    @property
    def has_failures(self) -> bool:
        return self.failure_count > 0

    @property
    def total_requested(self) -> int:
        return self.success_count + self.failure_count


class ProviderErrorAdapter(ABC):
    """Abstract base class for provider-specific error handling."""

    @abstractmethod
    def get_provider_name(self) -> str:
        pass

    @abstractmethod
    def sanitize_error_message(self, message: str) -> str:
        pass


class OpenAIErrorAdapter(ProviderErrorAdapter):
    def get_provider_name(self) -> str:
        return "openai"

    def sanitize_error_message(self, message: str) -> str:
        if not isinstance(message, str) or not message.strip() or len(message) > 2000:
            return "OpenAI API encountered an error. Please verify your API key and quota."

        sanitized = message
        patterns = [
            (r"sk-[a-zA-Z0-9]{48}", "[REDACTED_KEY]"),
            (r"https?://[^\s]*openai\.com[^\s]*", "[REDACTED_URL]"),
            (r"org-[a-zA-Z0-9]{20,}", "[REDACTED_ORG]"),
            (r"proj_[a-zA-Z0-9]{10,}", "[REDACTED_PROJECT]"),
            (r"req_[a-zA-Z0-9]{10,}", "[REDACTED_REQUEST]"),
            (r"Bearer\s+[a-zA-Z0-9._-]+", "Bearer [REDACTED_TOKEN]"),
        ]
        for pattern, replacement in patterns:
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)

        sensitive_words = ["internal", "server", "endpoint"]  # 合法
        if any(word in sanitized.lower() for word in sensitive_words):
            return "OpenAI API encountered an error. Please verify your API key and quota."
        return sanitized


class GoogleAIErrorAdapter(ProviderErrorAdapter):
    def get_provider_name(self) -> str:
        return "google"

    def sanitize_error_message(self, message: str) -> str:
        if not isinstance(message, str) or not message.strip() or len(message) > 2000:
            return "Google AI API encountered an error. Please verify your API key."

        sanitized = message
        patterns = [
            (r"AIza[a-zA-Z0-9_-]{35}", "[REDACTED_KEY]"),
            (r"https?://[^\s]*googleapis\.com[^\s]*", "[REDACTED_URL]"),
            (r"https?://[^\s]*googleusercontent\.com[^\s]*", "[REDACTED_URL]"),
            (r"projects/[a-zA-Z0-9_-]+", "projects/[REDACTED_PROJECT]"),
            (r"ya29\.[a-zA-Z0-9_-]+", "[REDACTED_TOKEN]"),
            (r"Bearer\s+[a-zA-Z0-9._-]+", "Bearer [REDACTED_TOKEN]"),
        ]
        for pattern, replacement in patterns:
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)

        sensitive_words = ["internal", "server", "endpoint", "project"]  # 合法
        if any(word in sanitized.lower() for word in sensitive_words):
            return "Google AI API encountered an error. Please verify your API key."
        return sanitized


class AnthropicErrorAdapter(ProviderErrorAdapter):
    def get_provider_name(self) -> str:
        return "anthropic"

    def sanitize_error_message(self, message: str) -> str:
        if not isinstance(message, str) or not message.strip() or len(message) > 2000:
            return "Anthropic API encountered an error. Please verify your API key."

        sanitized = message
        patterns = [
            (r"sk-ant-[a-zA-Z0-9_-]{10,}", "[REDACTED_KEY]"),
            (r"https?://[^\s]*anthropic\.com[^\s]*", "[REDACTED_URL]"),
            (r"Bearer\s+[a-zA-Z0-9._-]+", "Bearer [REDACTED_TOKEN]"),
        ]
        for pattern, replacement in patterns:
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)

        sensitive_words = ["internal", "server", "endpoint"]  # 合法
        if any(word in sanitized.lower() for word in sensitive_words):
            return "Anthropic API encountered an error. Please verify your API key."
        return sanitized


class ProviderErrorFactory:
    """Factory for provider-agnostic error handling."""

    _adapters = {
        "openai": OpenAIErrorAdapter(),
        "google": GoogleAIErrorAdapter(),
        "anthropic": AnthropicErrorAdapter(),
    }

    @classmethod
    def get_adapter(cls, provider: str) -> ProviderErrorAdapter:
        return cls._adapters.get(provider.lower(), cls._adapters["openai"])

    @classmethod
    def sanitize_provider_error(cls, message: str, provider: str) -> str:
        adapter = cls.get_adapter(provider)
        return adapter.sanitize_error_message(message)

    @classmethod
    def detect_provider_from_error(cls, error_str: str) -> str:
        """Detect provider from error message with comprehensive pattern matching."""
        if not error_str:
            return "openai"

        error_lower = error_str.lower()
        if (
            "anthropic" in error_lower
            or re.search(r"sk-ant-[a-zA-Z0-9_-]+", error_str, re.IGNORECASE)
            or "claude" in error_lower
        ):
            return "anthropic"
        elif (
            "google" in error_lower
            or re.search(r"AIza[a-zA-Z0-9_-]+", error_str, re.IGNORECASE)
            or "googleapis" in error_lower
            or "vertex" in error_lower
        ):
            return "google"
        elif (
            "openai" in error_lower
            or re.search(r"sk-[a-zA-Z0-9]{48}", error_str, re.IGNORECASE)
            or "gpt" in error_lower
        ):
            return "openai"
        return "openai"
