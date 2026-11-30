"""Credential presence checks. Values stay in the process environment and are not logged."""

import pytest

from src.server.services.credentials.provider_configs import check_credentials_exist


class _Manager:
    def __init__(self, cache: dict[str, object], initialized: bool = True) -> None:
        self._cache = cache
        self._cache_initialized = initialized
        self.loaded = False

    async def load_all_credentials(self) -> None:
        self.loaded = True
        self._cache_initialized = True


async def test_check_credentials_loads_the_cache_and_reads_each_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PLAIN_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("FROM_ENV", "test-env-value")
    monkeypatch.setenv("BLANK_ENV", "   ")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    manager = _Manager(
        {
            "encrypted-full": {"is_encrypted": True, "encrypted_value": "cipher"},
            "encrypted-empty": {"is_encrypted": True},
            "plain": "stored",
            "empty": "",
            "number": 1,
        },
        initialized=False,
    )
    statuses = await check_credentials_exist(
        manager,  # type: ignore[arg-type]
        ["encrypted-full", "encrypted-empty", "plain", "empty", "number", "FROM_ENV", "BLANK_ENV", "GOOGLE_API_KEY", "missing"],
    )
    assert manager.loaded is True
    assert statuses["encrypted-full"] == {"key": "encrypted-full", "has_value": True}
    assert statuses["encrypted-empty"]["has_value"] is False
    assert statuses["plain"]["has_value"] is True
    assert statuses["empty"]["has_value"] is False
    assert statuses["number"]["has_value"] is False
    assert statuses["FROM_ENV"]["has_value"] is True
    assert statuses["BLANK_ENV"]["has_value"] is False
    assert statuses["GOOGLE_API_KEY"]["has_value"] is True
    assert statuses["missing"]["has_value"] is False
    rendered = repr(statuses)
    assert "test-env-value" not in rendered
    assert "test-gemini-key" not in rendered
