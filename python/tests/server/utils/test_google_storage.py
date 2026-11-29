"""Google file polling. The client and the sleep are mocked."""

import asyncio
from unittest.mock import MagicMock

import pytest

from src.server.utils.google_storage import GoogleStorageHandler


class _State:
    def __init__(self, name: str) -> None:
        self.name = name


class _File:
    def __init__(self, name: str, state: str) -> None:
        self.name = name
        self.state = _State(state)


def _client(states: list[str]) -> MagicMock:
    client = MagicMock()
    client.files.upload.return_value = _File("files/1", "PROCESSING")
    client.files.get.side_effect = [_File("files/1", state) for state in states]
    return client


async def test_upload_returns_when_the_file_becomes_active(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _noop)
    client = _client(["PROCESSING", "ACTIVE"])
    active = await GoogleStorageHandler.upload_and_wait(client, "/tmp/audio.wav", "Field note")
    assert active.state.name == "ACTIVE"
    assert client.files.get.call_count == 2


async def test_upload_returns_on_the_first_active_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _noop)
    client = _client(["ACTIVE"])
    active = await GoogleStorageHandler.upload_and_wait(client, "/tmp/audio.wav")
    assert active.state.name == "ACTIVE"


async def test_upload_raises_when_processing_fails_or_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _noop)
    failed = _client(["FAILED"])
    with pytest.raises(Exception, match="FAILURE"):
        await GoogleStorageHandler.upload_and_wait(failed, "/tmp/audio.wav")

    stuck = _client(["PROCESSING"] * 45)
    with pytest.raises(TimeoutError, match="Timeout"):
        await GoogleStorageHandler.upload_and_wait(stuck, "/tmp/audio.wav", "Long take")


async def test_upload_reraises_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _noop)
    client = MagicMock()
    client.files.upload.side_effect = RuntimeError("upload rejected")
    with pytest.raises(RuntimeError, match="upload rejected"):
        await GoogleStorageHandler.upload_and_wait(client, "/tmp/audio.wav")


async def _noop(_seconds: float) -> None:
    return None
