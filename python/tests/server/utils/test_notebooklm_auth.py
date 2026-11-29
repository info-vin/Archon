"""NotebookLM session files are synced with a mocked settings service."""

import json
import os

import pytest

from src.server.utils.notebooklm_auth import sync_notebooklm_session


class _Settings:
    def __init__(self, stored: str | None) -> None:
        self.stored = stored
        self.saved: list[tuple[str, str]] = []
        self.fail_read = False
        self.fail_write = False

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        if self.fail_read:
            raise RuntimeError("settings read down")
        assert key == "notebooklm_auth_json"
        return self.stored

    def set_setting(self, key: str, value: str) -> None:
        if self.fail_write:
            raise RuntimeError("settings write down")
        self.saved.append((key, value))


async def test_sync_writes_the_database_copy_and_stores_a_refresh(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTEBOOKLM_DATA_DIR", str(tmp_path))
    original = json.dumps({"cookies": []})
    refreshed = json.dumps({"cookies": [{"name": "sid"}]})
    settings = _Settings(original)
    async with sync_notebooklm_session(settings, "default") as base_dir:  # type: ignore[arg-type]
        assert base_dir == str(tmp_path)
        path = tmp_path / "profiles" / "default" / "storage_state.json"
        assert path.read_text(encoding="utf-8") == original
        path.write_text(refreshed, encoding="utf-8")
    assert settings.saved[0][0] == "notebooklm_auth_json"
    assert json.loads(settings.saved[0][1]) == {"cookies": [{"name": "sid"}]}


async def test_sync_keeps_an_existing_file_when_the_database_is_empty(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTEBOOKLM_DATA_DIR", str(tmp_path))
    path = tmp_path / "profiles" / "default" / "storage_state.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"cookies": [{"name": "local"}]}), encoding="utf-8")
    settings = _Settings(None)
    async with sync_notebooklm_session(settings) as _base:  # type: ignore[arg-type]
        assert path.exists()
    assert settings.saved


async def test_sync_skips_invalid_or_unchanged_or_non_object_payloads(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTEBOOKLM_DATA_DIR", str(tmp_path))
    path = tmp_path / "profiles" / "alt" / "storage_state.json"
    path.parent.mkdir(parents=True)
    path.write_text("not-json", encoding="utf-8")
    settings = _Settings(None)
    async with sync_notebooklm_session(settings, "alt") as _base:  # type: ignore[arg-type]
        pass
    assert settings.saved == []

    path.write_text("[]", encoding="utf-8")
    async with sync_notebooklm_session(settings, "alt") as _base:  # type: ignore[arg-type]
        pass
    assert settings.saved == []

    same = json.dumps({"cookies": []})
    settings.stored = same
    path.write_text(same, encoding="utf-8")
    async with sync_notebooklm_session(settings, "alt") as _base:  # type: ignore[arg-type]
        pass
    assert settings.saved == []


async def test_sync_warns_when_nothing_exists_and_survives_io_errors(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTEBOOKLM_DATA_DIR", str(tmp_path))
    settings = _Settings(None)
    async with sync_notebooklm_session(settings, "missing") as base_dir:  # type: ignore[arg-type]
        assert base_dir == str(tmp_path)
    assert settings.saved == []

    settings.fail_read = True
    async with sync_notebooklm_session(settings, "missing") as _base:  # type: ignore[arg-type]
        pass

    settings.fail_read = False
    settings.stored = json.dumps({"cookies": []})
    blocked = tmp_path / "profiles" / "blocked"
    blocked.parent.mkdir(parents=True, exist_ok=True)
    blocked.write_text("not-a-directory", encoding="utf-8")
    async with sync_notebooklm_session(settings, "blocked") as _base:  # type: ignore[arg-type]
        pass

    settings.fail_write = True
    refreshed = tmp_path / "profiles" / "fresh" / "storage_state.json"
    async with sync_notebooklm_session(settings, "fresh") as _base:  # type: ignore[arg-type]
        refreshed.write_text(json.dumps({"cookies": [{"name": "new"}]}), encoding="utf-8")
    assert settings.saved == []


async def test_default_directory_uses_the_home_folder(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("NOTEBOOKLM_DATA_DIR", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda _path: str(tmp_path))
    settings = _Settings(None)
    async with sync_notebooklm_session(settings, "default") as base_dir:  # type: ignore[arg-type]
        assert base_dir == os.path.join(str(tmp_path), ".notebooklm")
