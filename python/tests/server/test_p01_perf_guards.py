"""Focused regression guards for P0.1 client invalidation and parallel auth prefetch."""

import asyncio
import base64
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from src.server.auth import dependencies as auth_deps
from src.server.services import client_manager


def _make_fake_jwt(sub: str) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


def test_invalidate_supabase_clients_evicts_other_threads() -> None:
    created: list[object] = []

    def fake_create_client(url: str, key: str, options: object = None) -> object:
        obj = object()
        created.append(obj)
        return obj

    fake_cfg = SimpleNamespace(supabase_url="https://example.supabase.co", supabase_service_key="k")
    with (
        patch("src.server.config.config.get_config", return_value=fake_cfg),
        patch.object(client_manager, "create_client", side_effect=fake_create_client),
    ):
        first = client_manager.get_supabase_client()
        second = client_manager.get_supabase_client()
        assert first is second

        def bump_on_worker() -> None:
            client_manager.invalidate_supabase_clients()

        t = threading.Thread(target=bump_on_worker)
        t.start()
        t.join()

        after = client_manager.get_supabase_client()
        assert after is not first
        assert len(created) == 2


@pytest.mark.asyncio
async def test_resolve_user_profile_prefetches_in_parallel_and_discards_on_auth_failure() -> None:
    token = _make_fake_jwt("user-123")
    calls: list[str] = []

    async def slow_auth(_tok: str) -> object:
        calls.append("auth_start")
        await asyncio.sleep(0.05)
        calls.append("auth_end")
        return SimpleNamespace(id="user-123", email="u@example.com")

    def slow_profile(uid: str) -> tuple[bool, dict[str, str]]:
        calls.append(f"profile_start:{uid}")
        time.sleep(0.05)
        calls.append(f"profile_end:{uid}")
        return True, {"id": uid, "email": "u@example.com", "role": "sales"}

    with (
        patch.object(auth_deps, "get_user_from_token", side_effect=slow_auth),
        patch.object(auth_deps, "_fetch_profile_sync", side_effect=slow_profile),
    ):
        t0 = time.monotonic()
        user = await auth_deps._resolve_user_profile(token, "")
        elapsed = time.monotonic() - t0
        assert user.id == "user-123"
        assert user.role == "sales"
        assert elapsed < 0.09, f"Expected parallel auth+profile (<0.09s), got {elapsed:.3f}s"

    # If auth rejects the token, prefetched profile MUST be discarded and 401 raised
    async def reject_auth(_tok: str) -> object:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

    with (
        patch.object(auth_deps, "get_user_from_token", side_effect=reject_auth),
        patch.object(auth_deps, "_fetch_profile_sync", return_value=(True, {"id": "user-123", "email": "u@example.com", "role": "admin"})),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await auth_deps._resolve_user_profile(token, "")
        assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_resolve_user_profile_refetches_when_verified_id_differs_from_hint() -> None:
    token = _make_fake_jwt("spoofed-sub")
    fetched: list[str] = []

    async def verified_auth(_tok: str) -> object:
        return SimpleNamespace(id="real-user", email="real@example.com")

    def fetch_profile(uid: str) -> tuple[bool, dict[str, str]]:
        fetched.append(uid)
        return True, {"id": uid, "email": f"{uid}@example.com", "role": "marketing" if uid == "real-user" else "admin"}

    with (
        patch.object(auth_deps, "get_user_from_token", side_effect=verified_auth),
        patch.object(auth_deps, "_fetch_profile_sync", side_effect=fetch_profile),
    ):
        user = await auth_deps._resolve_user_profile(token, "")
        assert user.id == "real-user"
        assert user.role == "marketing"
        assert "real-user" in fetched
