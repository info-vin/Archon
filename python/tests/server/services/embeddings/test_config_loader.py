"""config_loader delegates to the process configuration. The key is a fake."""

from types import SimpleNamespace

from src.server.services.embeddings.config_loader import get_openai_api_key


async def test_get_openai_api_key_reads_the_loaded_config(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.server.config.config.get_config",
        lambda: SimpleNamespace(openai_api_key="test-openai-key"),
    )
    assert await get_openai_api_key() == "test-openai-key"
