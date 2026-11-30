"""Web research stays on mocked credentials, the Gemini client, and the librarian."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.search.web_research_strategy import WebResearcher


def _patch_client(monkeypatch: pytest.MonkeyPatch, response: MagicMock) -> MagicMock:
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=response)
    monkeypatch.setattr("src.server.services.search.web_research_strategy.genai.Client", lambda api_key: client)
    return client


async def test_research_returns_empty_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    credential_service = MagicMock()
    credential_service.get_credential = AsyncMock(return_value=None)
    monkeypatch.setattr("src.server.services.credential_service.credential_service", credential_service)
    content, source_id = await WebResearcher.perform_web_research("archon")
    assert content == ""
    assert source_id == ""


async def test_research_archives_text_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    credential_service = MagicMock()
    credential_service.get_credential = AsyncMock(return_value="test-gemini-key")
    monkeypatch.setattr("src.server.services.credential_service.credential_service", credential_service)
    text = MagicMock(text="hello")
    blank = MagicMock(text=None)
    more = MagicMock(text=" world")
    content_obj = MagicMock(parts=[text, blank, more])
    candidate = MagicMock(content=content_obj)
    response = MagicMock(candidates=[candidate])
    _patch_client(monkeypatch, response)
    librarian = MagicMock()
    librarian.archive_web_research = AsyncMock(return_value="source-1")
    monkeypatch.setattr("src.server.services.librarian_service.LibrarianService", lambda: librarian)

    content, source_id = await WebResearcher.perform_web_research("archon")
    assert content == "hello world"
    assert source_id == "source-1"
    librarian.archive_web_research.assert_awaited()


async def test_research_returns_empty_when_the_model_has_no_text(monkeypatch: pytest.MonkeyPatch) -> None:
    credential_service = MagicMock()
    credential_service.get_credential = AsyncMock(return_value="test-gemini-key")
    monkeypatch.setattr("src.server.services.credential_service.credential_service", credential_service)
    empty_parts = MagicMock(candidates=[MagicMock(content=MagicMock(parts=[]))])
    no_candidates = MagicMock(candidates=[])
    missing_content = MagicMock(candidates=[MagicMock(content=None)])
    librarian = MagicMock()
    librarian.archive_web_research = AsyncMock()
    monkeypatch.setattr("src.server.services.librarian_service.LibrarianService", lambda: librarian)

    for response in (empty_parts, no_candidates, missing_content):
        _patch_client(monkeypatch, response)
        content, source_id = await WebResearcher.perform_web_research("archon")
        assert content == ""
        assert source_id == ""
    librarian.archive_web_research.assert_not_awaited()


async def test_research_swallows_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    credential_service = MagicMock()
    credential_service.get_credential = AsyncMock(return_value="test-gemini-key")
    monkeypatch.setattr("src.server.services.credential_service.credential_service", credential_service)
    monkeypatch.setattr(
        "src.server.services.search.web_research_strategy.genai.Client",
        MagicMock(side_effect=RuntimeError("offline")),
    )
    content, source_id = await WebResearcher.perform_web_research("archon")
    assert content == ""
    assert source_id == ""
