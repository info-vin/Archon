"""Real-SDK isolation tests (T01-T06) for Supabase client_manager and auth_api."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from supabase._sync.client import SyncClient
from supabase._sync.client import create_client as real_supabase_create_client

from src.server.api_routes.auth_api import router as auth_router
from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.repositories.base_repository import BaseRepository
from src.server.services import client_manager

sys.path.insert(0, str(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../.."))))
from scripts.harvester_client import verify_receipt_protocol  # noqa: E402

_FAKE_URL = "http://supabase.test.local"
_INTERNAL_TOKEN = "internal-test-token"
_ADMIN_SECRET = "admin-test-secret"


def _make_jwt(role: str, *, sub: str = "u-admin", exp_offset: int = 3600) -> str:
    return jwt.encode(
        {"iss": "supabase-demo", "role": role, "sub": sub, "exp": int(time.time()) + exp_offset},
        "test-signing-secret",
        algorithm="HS256",
    )


def _extract_role(request: httpx.Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    token = auth.split(" ", 1)[1].strip()
    try:
        return str(jwt.get_unverified_claims(token).get("role"))
    except Exception:
        return None


def _user_payload() -> dict[str, Any]:
    return {
        "id": "u-admin",
        "aud": "authenticated",
        "role": "authenticated",
        "email": "admin@archon.com",
        "app_metadata": {},
        "user_metadata": {"role": "system_admin"},
        "created_at": "2026-01-01T00:00:00Z",
    }


def _session_payload(access_token: str, *, exp_offset: int = 3600, refresh_token: str = "ref-tok-1") -> dict[str, Any]:
    now = int(time.time())
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": exp_offset,
        "expires_at": now + exp_offset,
        "refresh_token": refresh_token,
        "user": _user_payload(),
    }


@contextmanager
def _real_sdk_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_token_attempts: int = 0,
    token_fail_status: int = 400,
    admin_create_status: int = 200,
    token_exp_offset: int = 3600,
) -> Any:
    """Wire real supabase._sync.client.create_client against a hermetic respx Supabase server."""
    service_jwt = _make_jwt("service_role", sub="service")
    user_jwt = _make_jwt("authenticated", sub="u-admin", exp_offset=token_exp_offset)
    refreshed_jwt = _make_jwt("authenticated", sub="u-admin-refreshed", exp_offset=3600)

    lock = threading.Lock()
    state: dict[str, Any] = {
        "service_jwt": service_jwt,
        "user_jwt": user_jwt,
        "refreshed_jwt": refreshed_jwt,
        "rest_roles": [],
        "admin_roles": [],
        "token_attempts": 0,
        "created_clients": [],
    }

    def _tracked_real_create(url: str, key: str, options: Any = None) -> SyncClient:
        cli = real_supabase_create_client(url, key, options=options)
        with lock:
            state["created_clients"].append(cli)
        return cli

    def _token_handler(request: httpx.Request) -> httpx.Response:
        grant_type = request.url.params.get("grant_type")
        if grant_type == "refresh_token":
            return httpx.Response(200, json=_session_payload(refreshed_jwt, refresh_token="ref-tok-2"))
        with lock:
            state["token_attempts"] += 1
            attempt = state["token_attempts"]
        if attempt <= fail_token_attempts:
            if token_fail_status == 400:
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "Invalid login credentials"}
                )
            return httpx.Response(token_fail_status, json={"msg": "upstream-secret-token-err"})
        return httpx.Response(200, json=_session_payload(user_jwt, exp_offset=token_exp_offset))

    def _admin_users_handler(request: httpx.Request) -> httpx.Response:
        role = _extract_role(request)
        with lock:
            state["admin_roles"].append(role)
        if role != "service_role":
            return httpx.Response(403, json={"message": "User not allowed"})
        if admin_create_status != 200:
            return httpx.Response(admin_create_status, json={"msg": "admin-create-secret-err"})
        return httpx.Response(200, json=_user_payload())

    def _rest_handler(request: httpx.Request) -> httpx.Response:
        role = _extract_role(request)
        with lock:
            state["rest_roles"].append(role)
        if role != "service_role":
            return httpx.Response(
                403,
                json={"code": "42501", "message": "permission denied for table lead_receipts"},
            )
        return httpx.Response(200, json=[])

    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", _INTERNAL_TOKEN)
    fake_cfg = SimpleNamespace(supabase_url=_FAKE_URL, supabase_service_key=service_jwt)
    settings_inst = MagicMock()
    settings_inst.get_setting.side_effect = (
        lambda key, default=None: _ADMIN_SECRET if key == "ADMIN_SECRET" else "false"
    )

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(internal_router)
    state["app"] = app

    client_manager.invalidate_supabase_clients()
    with ExitStack() as stack:
        mock = stack.enter_context(respx.mock(assert_all_called=False))
        mock.post(url__startswith=f"{_FAKE_URL}/auth/v1/token").mock(side_effect=_token_handler)
        mock.post(f"{_FAKE_URL}/auth/v1/admin/users").mock(side_effect=_admin_users_handler)
        mock.route(url__startswith=f"{_FAKE_URL}/rest/v1/").mock(side_effect=_rest_handler)
        stack.enter_context(patch("src.server.config.config.get_config", return_value=fake_cfg))
        stack.enter_context(patch.object(client_manager, "create_client", side_effect=_tracked_real_create))
        stack.enter_context(patch("src.server.services.settings_service.SettingsService", return_value=settings_inst))
        try:
            yield SimpleNamespace(**state), state
        finally:
            client_manager.invalidate_supabase_clients()


@pytest.mark.asyncio
async def test_t01_probe_not_found_with_real_sdk_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """T01: Real SDK service-role client passes protocol probe with not_found."""
    with _real_sdk_env(monkeypatch) as (env, state):
        transport = httpx.ASGITransport(app=env.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            resp = await ac.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
                json={"action": "trigger-downstream", "run_id": "protocol-probe"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["protocol_version"] == "lead-receipts-v1"
            assert body["status"] == "not_found"
            assert body["response"] is None
            await verify_receipt_protocol("http://testserver", _INTERNAL_TOKEN, http_client=ac)

        assert state["rest_roles"]
        assert set(state["rest_roles"]) == {"service_role"}
        assert all(isinstance(c, SyncClient) for c in state["created_clients"])


def test_t02_dev_token_login_and_user_context_preserve_service_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """T02: Before/after dev-token login and BaseRepository.set_user_context keep service_role intact."""
    with _real_sdk_env(monkeypatch) as (env, state), TestClient(env.app) as client:
        probe_payload = {"action": "trigger-downstream", "run_id": "protocol-probe"}

        before_status = client.post(
            "/internal/leads/receipt-status",
            headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
            json=probe_payload,
        )
        before_audit = client.get("/internal/leads/run-audit/run-t02", headers={INTERNAL_HEADER: _INTERNAL_TOKEN})
        assert before_status.status_code == 200
        assert before_audit.status_code == 200

        login_resp = client.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
        assert login_resp.status_code == 200
        assert login_resp.json()["access_token"] == env.user_jwt

        after_status = client.post(
            "/internal/leads/receipt-status",
            headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
            json=probe_payload,
        )
        after_audit = client.get("/internal/leads/run-audit/run-t02", headers={INTERNAL_HEADER: _INTERNAL_TOKEN})
        assert after_status.status_code == 200
        assert after_status.json()["status"] == "not_found"
        assert after_audit.status_code == 200
        assert after_audit.json()["run_status"] == "not_found"

        shared_svc = client_manager.get_supabase_client()
        repo = BaseRepository()
        repo.set_user_context(env.user_jwt)
        assert repo.supabase_client is not shared_svc

        explicit_repo = BaseRepository(shared_svc)
        explicit_repo.set_user_context(env.user_jwt)
        assert explicit_repo.supabase_client is not shared_svc
        assert shared_svc.postgrest.session.headers["Authorization"] == f"Bearer {env.service_jwt}"
        assert explicit_repo.supabase_client.postgrest.session.headers["Authorization"] == f"Bearer {env.user_jwt}"
        isolated_client = explicit_repo.supabase_client
        explicit_repo.set_user_context(env.refreshed_jwt)
        assert explicit_repo.supabase_client is isolated_client

        post_ctx_status = client.post(
            "/internal/leads/receipt-status",
            headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
            json=probe_payload,
        )
        assert post_ctx_status.status_code == 200
        assert set(state["rest_roles"]) == {"service_role"}


def test_t03_auth_client_uncached_no_auto_refresh_and_refresh_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """T03: Auth client is uncached, disables auto-refresh/persistence, and refresh never mutates shared client."""
    with _real_sdk_env(monkeypatch, token_exp_offset=1) as (env, state):
        svc = client_manager.get_supabase_client()
        auth1 = client_manager.create_supabase_auth_client()
        auth2 = client_manager.create_supabase_auth_client()

        assert isinstance(svc, SyncClient)
        assert isinstance(auth1, SyncClient)
        assert isinstance(auth2, SyncClient)
        assert auth1 is not svc
        assert auth2 is not svc
        assert auth1 is not auth2
        assert auth1.auth._auto_refresh_token is False
        assert auth1.auth._persist_session is False
        assert svc.auth._auto_refresh_token is False
        assert svc.auth._persist_session is False

        auth1.auth.sign_in_with_password({"email": "admin@archon.com", "password": "pw"})
        assert auth1.auth._refresh_token_timer is None

        auth1.auth.refresh_session("ref-tok-1")
        assert auth1.options.headers["Authorization"] == f"Bearer {env.refreshed_jwt}"
        assert svc.options.headers["Authorization"] == f"Bearer {env.service_jwt}"

        res = svc.table("lead_receipts").select("*").execute()
        assert res.data == []
        assert set(state["rest_roles"]) == {"service_role"}


def test_t04_concurrent_dev_token_and_receipt_queries_stay_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """T04: Concurrent dev-token logins and receipt-status/run-audit queries never leak authenticated role."""
    with _real_sdk_env(monkeypatch) as (env, state), TestClient(env.app) as client:
        barrier = threading.Barrier(6)
        errors: list[str] = []

        def _login_worker() -> None:
            barrier.wait()
            for _ in range(3):
                r = client.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
                if r.status_code != 200 or r.json().get("access_token") != env.user_jwt:
                    errors.append(f"login failed: {r.status_code} {r.text}")

        def _receipt_worker(idx: int) -> None:
            barrier.wait()
            for j in range(3):
                r1 = client.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
                    json={"action": "trigger-downstream", "run_id": f"probe-{idx}-{j}"},
                )
                r2 = client.get(
                    f"/internal/leads/run-audit/run-{idx}-{j}",
                    headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
                )
                if r1.status_code != 200 or r2.status_code != 200:
                    errors.append(f"receipt failed: status={r1.status_code} audit={r2.status_code}")

        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_login_worker) for _ in range(3)] + [
                pool.submit(_receipt_worker, i) for i in range(3)
            ]
            for fut in futs:
                fut.result()

        assert errors == []
        assert state["rest_roles"]
        assert set(state["rest_roles"]) == {"service_role"}


def test_t05_dev_token_failed_first_login_retry_and_both_fail_stay_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """T05: Failed first sign-in -> admin create -> second sign-in isolates both logins; total failure also isolates."""
    with _real_sdk_env(monkeypatch, fail_token_attempts=1) as (env, state), TestClient(env.app) as client:
        resp = client.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
        assert resp.status_code == 200
        assert resp.json()["access_token"] == env.user_jwt
        assert state["token_attempts"] == 2
        assert state["admin_roles"] == ["service_role"]
        # 1 cached service_role client + 2 distinct ephemeral auth clients
        assert len(state["created_clients"]) == 3
        assert len({id(c) for c in state["created_clients"]}) == 3

        after = client.post(
            "/internal/leads/receipt-status",
            headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
            json={"action": "trigger-downstream", "run_id": "protocol-probe"},
        )
        assert after.status_code == 200
        assert after.json()["status"] == "not_found"
        assert set(state["rest_roles"]) == {"service_role"}

    with _real_sdk_env(monkeypatch, fail_token_attempts=2) as (env2, state2), TestClient(env2.app) as client2:
        fail_resp = client2.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
        assert fail_resp.status_code == 500 and "traceback" not in fail_resp.text.lower()
        after2 = client2.post(
            "/internal/leads/receipt-status",
            headers={INTERNAL_HEADER: _INTERNAL_TOKEN},
            json={"action": "trigger-downstream", "run_id": "protocol-probe"},
        )
        assert after2.status_code == 200 and set(state2["rest_roles"]) == {"service_role"}

    # CR01+CR02 real SDK: HTTP 503 on first login must NOT bootstrap admin; admin 500 must NOT be swallowed
    with _real_sdk_env(monkeypatch, fail_token_attempts=1, token_fail_status=503) as (env3, state3), TestClient(env3.app) as cli3:
        r503 = cli3.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
        assert r503.status_code == 500 and "upstream-secret-token-err" not in r503.text and "traceback" not in r503.text.lower()
        assert state3["token_attempts"] == 1 and state3["admin_roles"] == []
        assert cli3.post("/internal/leads/receipt-status", headers={INTERNAL_HEADER: _INTERNAL_TOKEN}, json={"action": "trigger-downstream", "run_id": "protocol-probe"}).status_code == 200
        assert set(state3["rest_roles"]) == {"service_role"}

    with _real_sdk_env(monkeypatch, fail_token_attempts=1, admin_create_status=500) as (env4, state4), TestClient(env4.app) as cli4:
        r_adm = cli4.post("/auth/dev-token", headers={"X-Admin-Secret": _ADMIN_SECRET})
        assert r_adm.status_code == 500 and "admin-create-secret-err" not in r_adm.text and "traceback" not in r_adm.text.lower()
        assert state4["token_attempts"] == 1 and state4["admin_roles"] == ["service_role"]
        assert cli4.post("/internal/leads/receipt-status", headers={INTERNAL_HEADER: _INTERNAL_TOKEN}, json={"action": "trigger-downstream", "run_id": "protocol-probe"}).status_code == 200
        assert set(state4["rest_roles"]) == {"service_role"}


def test_storage_access_preserves_postgrest_base_url() -> None:
    """T06: Accessing .storage on real SDK client preserves postgrest.session.base_url."""
    code = (
        "from unittest.mock import MagicMock, patch; "
        "from src.server.services import client_manager; "
        "cfg = MagicMock("
        "supabase_url='http://127.0.0.1:54321', "
        "supabase_service_key='eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0."
        "EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU'); "
        "client_manager.invalidate_supabase_clients(); "
        "p = patch('src.server.config.config.get_config', return_value=cfg); "
        "p.start(); c = client_manager.get_supabase_client(); "
        "before = str(c.postgrest.session.base_url); _ = c.storage; "
        "after = str(c.postgrest.session.base_url); p.stop(); "
        "assert '/rest/v1/' in before, before; "
        "assert after == before, f'{before} != {after}'"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = "python"
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
