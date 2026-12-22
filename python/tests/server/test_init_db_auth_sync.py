"""Dedicated regression tests for scripts/init_db.py Auth sync contract."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "python"))

from scripts import init_db  # noqa: E402


def _make_cursor(rows: list[tuple[str, str, str, str]]) -> MagicMock:
    cur = MagicMock()
    cur.fetchall.return_value = rows
    return cur


def test_create_user_by_admin_dict_id_skips_find_auth_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "test-only-pw")
    cur = _make_cursor([("new-id", "alice@example.com", "Alice", "sales")])
    mock_sb = MagicMock()
    mock_auth_svc = MagicMock()
    mock_auth_svc.create_user_by_admin.return_value = {"id": "new-id", "email": "alice@example.com", "role": "sales"}

    with (
        patch.object(init_db, "HAS_SERVER_DEPS", True),
        patch.object(init_db, "get_supabase_client", return_value=mock_sb),
        patch.object(init_db, "AuthService", return_value=mock_auth_svc),
        patch.object(init_db, "_find_auth_id") as find_spy,
    ):
        init_db.sync_auth_users(cur)

    find_spy.assert_not_called()
    mock_sb.auth.admin.update_user_by_id.assert_called_once_with("new-id", {"password": "test-only-pw"})


def test_create_user_by_admin_missing_id_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "test-only-pw")
    cur = _make_cursor([("p-1", "alice@example.com", "Alice", "sales")])
    mock_sb = MagicMock()
    mock_auth_svc = MagicMock()
    mock_auth_svc.create_user_by_admin.return_value = {"email": "alice@example.com"}

    with (
        patch.object(init_db, "HAS_SERVER_DEPS", True),
        patch.object(init_db, "get_supabase_client", return_value=mock_sb),
        patch.object(init_db, "AuthService", return_value=mock_auth_svc),
        patch.object(init_db, "_find_auth_id") as find_spy,
        pytest.raises(RuntimeError, match="Auth sync failed"),
    ):
        init_db.sync_auth_users(cur)

    find_spy.assert_not_called()


def test_existing_user_syncs_via_find_auth_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "test-only-pw")
    cur = _make_cursor([("auth-1", "bob@example.com", "Bob", "marketing")])
    mock_sb = MagicMock()
    mock_auth_svc = MagicMock()
    mock_auth_svc.create_user_by_admin.side_effect = RuntimeError("User already registered")

    with (
        patch.object(init_db, "HAS_SERVER_DEPS", True),
        patch.object(init_db, "get_supabase_client", return_value=mock_sb),
        patch.object(init_db, "AuthService", return_value=mock_auth_svc),
        patch.object(init_db, "_find_auth_id", return_value="auth-1") as find_spy,
    ):
        init_db.sync_auth_users(cur)

    find_spy.assert_called_once_with(mock_sb, "bob@example.com")
    mock_sb.auth.admin.update_user_by_id.assert_called_once_with("auth-1", {"password": "test-only-pw"})


def test_find_auth_id_propagates_api_error_and_rejects_duplicate_email() -> None:
    err_sb = MagicMock()
    err_sb.auth.admin.list_users.side_effect = RuntimeError("GoTrue 500")
    with pytest.raises(RuntimeError, match="GoTrue 500"):
        init_db._find_auth_id(err_sb, "a@example.com")

    dup_sb = MagicMock()
    dup_sb.auth.admin.list_users.return_value = [
        SimpleNamespace(id="u1", email="dup@example.com"),
        SimpleNamespace(id="u2", email="DUP@example.com"),
    ]
    with pytest.raises(RuntimeError, match="Duplicate Auth users"):
        init_db._find_auth_id(dup_sb, "dup@example.com")


def test_missing_server_deps_fails_loudly() -> None:
    cur = _make_cursor([])
    with patch.object(init_db, "HAS_SERVER_DEPS", False), pytest.raises(RuntimeError, match="Server dependencies missing"):
        init_db.sync_auth_users(cur)
