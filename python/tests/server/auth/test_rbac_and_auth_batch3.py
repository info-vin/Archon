from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.server.api_routes.auth_api import router as auth_router
from src.server.auth.dependencies import (
    get_current_admin,
    get_current_user,
    get_current_user_id,
    get_current_user_optional,
    get_token,
    get_token_optional,
    requires_permission,
    verify_admin_role,
    verify_manager_role,
)
from src.server.auth.internal_auth import INTERNAL_ACTOR_ID, INTERNAL_EXTRA_PERMISSIONS, INTERNAL_HEADER
from src.server.auth.permissions import TASK_CREATE, TASK_READ_ALL, get_role_permissions, has_permission
from src.server.auth.utils import get_user_from_token
from src.server.models.auth_models import UserProfileDTO
from src.server.services.crawling.helpers.site_config import get_role_based_max_depth
from src.server.services.rbac_service import RBACService


def _make_request(headers: dict[str, str] | None = None, method: str = "GET", path: str = "/api/tasks") -> MagicMock:
    req = MagicMock()
    req.headers = headers or {}
    req.method = method
    req.url = SimpleNamespace(path=path)
    return req


class TestPermissions:
    def test_get_role_permissions_case_insensitive_and_unknown(self) -> None:
        assert TASK_CREATE in get_role_permissions("Admin")
        assert get_role_permissions("nonexistent_role") == set()

    def test_has_permission_overrides_and_fallback(self) -> None:
        assert has_permission({}, TASK_CREATE) is False
        user = {
            "role": "employee",
            "permission_overrides": {TASK_CREATE: False, TASK_READ_ALL: True},
        }
        assert has_permission(user, TASK_CREATE) is False
        assert has_permission(user, TASK_READ_ALL) is True
        assert has_permission({"role": "employee"}, TASK_CREATE) is True
        assert has_permission({"role": "unknown"}, TASK_CREATE) is False


class TestAuthUtils:
    async def test_get_user_from_token_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.server.auth.utils.get_supabase_client", MagicMock(side_effect=RuntimeError("no db")))
        with pytest.raises(HTTPException) as exc:
            await get_user_from_token("tok")
        assert exc.value.status_code == 401

        client = MagicMock()
        client.auth.get_user.side_effect = RuntimeError("bad jwt")
        monkeypatch.setattr("src.server.auth.utils.get_supabase_client", lambda: client)
        with pytest.raises(HTTPException) as exc2:
            await get_user_from_token("tok")
        assert exc2.value.status_code == 401

        client.auth.get_user.side_effect = None
        client.auth.get_user.return_value = SimpleNamespace(user=None)
        with pytest.raises(HTTPException) as exc3:
            await get_user_from_token("tok")
        assert exc3.value.status_code == 401

        fake_user = SimpleNamespace(id="u-1", email="a@b.com")
        client.auth.get_user.return_value = SimpleNamespace(user=fake_user)
        assert await get_user_from_token("tok") is fake_user


class TestCrawlerRbacRules:
    async def test_get_role_based_max_depth(self) -> None:
        cred_svc = MagicMock()
        assert await get_role_based_max_depth(None, cred_svc) == 1
        assert await get_role_based_max_depth("unknown", cred_svc) == 1

        cred_svc.get_credentials_by_category = AsyncMock(return_value={"CRAWL_MAX_DEPTH_MANAGER": "4"})
        assert await get_role_based_max_depth("Manager", cred_svc) == 4

        cred_svc.get_credentials_by_category = AsyncMock(side_effect=RuntimeError("db down"))
        assert await get_role_based_max_depth("admin", cred_svc) == 1


class TestRBACService:
    @pytest.fixture(autouse=True)
    def _reset_cache(self) -> None:
        RBACService._matrix_cache = None

    def _service_with_results(self, responses: list[tuple[bool, dict[str, object]]]) -> RBACService:
        svc = RBACService(supabase_client=MagicMock())
        svc.execute_query = MagicMock(side_effect=responses)  # type: ignore[method-assign]
        return svc

    async def test_matrix_dynamic_cached_and_static_fallback(self) -> None:
        svc = self._service_with_results(
            [
                (True, {"data": [{"role": "Manager", "permissions": ["task:create", "assign:sales"]}]}),
                (False, {}),
            ]
        )
        perms = await svc.get_role_permissions("manager")
        assert "task:create" in perms
        # Cache hit does not trigger another DB query
        assert await svc.get_role_permissions("manager") == perms
        assert svc.execute_query.call_count == 1  # type: ignore[attr-defined]

        # Force refresh falls back to static ROLE_PERMISSIONS when DB returns empty/failure
        matrix = await svc.get_matrix(force_refresh=True)
        assert "system_admin" in matrix

    def test_get_crawler_constraints_dynamic_and_fallback(self) -> None:
        svc = self._service_with_results(
            [
                (
                    True,
                    {
                        "data": [
                            {"key": "CRAWL_MAX_DEPTH_MANAGER", "value": "6"},
                            {"key": "CRAWL_CONCURRENT_MAX_MANAGER", "value": "5"},
                            {"key": "CRAWL_ALLOWED_DOMAINS_RESTRICTED", "value": "example.com, foo.org"},
                        ]
                    },
                ),
                (
                    True,
                    {
                        "data": [
                            {"target_url": "https://jobs.example.org/list", "whitelist": ["sub.example.org"]},
                        ]
                    },
                ),
            ]
        )
        dto = svc.get_crawler_constraints("manager")
        assert dto["max_depth"] == 6
        assert dto["max_concurrent"] == 5
        assert "example.com" in dto["allowed_domains"]
        assert "jobs.example.org" in dto["allowed_domains"]
        assert "sub.example.org" in dto["allowed_domains"]

        # Exception fallback
        svc_err = RBACService(supabase_client=MagicMock())
        svc_err.execute_query = MagicMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
        fallback = svc_err.get_crawler_constraints("admin")
        assert fallback["max_depth"] == 5

    async def test_permissions_assignment_and_content(self) -> None:
        svc = self._service_with_results(
            [
                (
                    True,
                    {
                        "data": [
                            {"role": "manager", "permissions": ["assign:sales", "task:create"]},
                            {"role": "admin", "permissions": ["assign:all"]},
                        ]
                    },
                )
            ]
        )
        assert await svc.has_permission(None, "task:create") is False
        user = UserProfileDTO(id="1", email="m@x.com", role="manager", permission_overrides={"task:create": False})
        assert await svc.has_permission(user, "task:create") is False
        assert await svc.has_permission(UserProfileDTO(id="2", email="a@x.com", role="admin"), "anything") is True

        assert await svc.has_permission_to_assign("", "sales") is False
        assert await svc.has_permission_to_assign("manager", "sales") is True
        assert await svc.has_permission_to_assign("admin", "employee") is True
        assert await svc.has_permission_to_assign("employee", "ai_agent") is True
        assert await svc.has_permission_to_assign("employee", "admin") is False

        assert await svc.get_assignable_roles("") == []
        assert await svc.get_assignable_roles("manager") == ["sales"]
        assert set(await svc.get_assignable_roles("admin")) >= {"manager", "admin"}
        assert "ai_agent" in await svc.get_assignable_roles("employee")

        assert svc.can_manage_content("") is False
        assert svc.can_manage_content("Marketing") is True
        assert svc.can_manage_content("employee") is False

    def test_scope_projects_and_validate_access(self) -> None:
        svc = RBACService(supabase_client=MagicMock())
        projects = [
            {"id": "1", "department": "sales"},
            {"id": "2", "department": "eng"},
            {"id": "3", "department": None},
        ]
        admin = UserProfileDTO(id="a", email="a@x.com", role="system_admin", department="eng")
        sales = UserProfileDTO(id="s", email="s@x.com", role="sales", department="sales")

        assert len(svc.scope_projects(projects, admin)) == 3  # type: ignore[arg-type]
        scoped = svc.scope_projects(projects, sales)  # type: ignore[arg-type]
        assert [p["id"] for p in scoped] == ["1", "3"]  # type: ignore[typeddict-item]

        assert svc.validate_project_access(projects[1], admin) is True  # type: ignore[arg-type]
        assert svc.validate_project_access(projects[2], sales) is True  # type: ignore[arg-type]
        assert svc.validate_project_access(projects[1], sales) is False  # type: ignore[arg-type]
        assert svc.validate_project_access(SimpleNamespace(department="sales"), sales) is True  # type: ignore[arg-type]

    async def test_get_restricted_mcp_tools(self) -> None:
        svc = self._service_with_results(
            [
                (
                    True,
                    {
                        "data": [
                            {"key": "MCP_RESTRICTED_BASE", "value": "delete_task, execute_sql"},
                            {"key": "MCP_RESTRICTED_SALES", "value": "manage_project"},
                        ]
                    },
                ),
                (False, {}),
                (False, {}),
            ]
        )
        assert await svc.get_restricted_mcp_tools("admin") == set()
        assert await svc.get_restricted_mcp_tools("sales") == {"delete_task", "execute_sql", "manage_project"}
        assert "manage_project" in await svc.get_restricted_mcp_tools("marketbot")
        assert "manage_task" in await svc.get_restricted_mcp_tools("librarian")


class TestAuthDependencies:
    async def test_get_token_and_optional(self) -> None:
        creds = SimpleNamespace(credentials="jwt-123")
        assert await get_token(_make_request(), creds) == "jwt-123"  # type: ignore[arg-type]
        assert await get_token(_make_request({INTERNAL_HEADER: "secret"}), None) == ""
        with pytest.raises(HTTPException) as exc:
            await get_token(_make_request(), None)
        assert exc.value.status_code == 401

        assert await get_token_optional(None) is None
        assert await get_token_optional(creds) == "jwt-123"  # type: ignore[arg-type]

    async def test_get_current_user_optional_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert await get_current_user_optional(_make_request(), None) is None

        monkeypatch.setattr(
            "src.server.auth.dependencies.get_current_user",
            AsyncMock(side_effect=HTTPException(status_code=401, detail="unauth")),
        )
        assert await get_current_user_optional(_make_request(), "bad") is None

        monkeypatch.setattr(
            "src.server.auth.dependencies.get_current_user",
            AsyncMock(side_effect=HTTPException(status_code=403, detail="forbidden")),
        )
        with pytest.raises(HTTPException) as exc:
            await get_current_user_optional(_make_request(), "tok")
        assert exc.value.status_code == 403

    async def test_role_and_permission_dependencies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        admin = UserProfileDTO(id="1", email="a@x.com", role="admin")
        manager = UserProfileDTO(id="2", email="m@x.com", role="manager")
        employee = UserProfileDTO(id="3", email="e@x.com", role="employee")

        assert await get_current_admin(admin) is admin
        assert await verify_admin_role(admin) is True
        assert await verify_manager_role(manager) is True
        assert await get_current_user_id(employee) == "3"

        for fn, user in [
            (get_current_admin, manager),
            (verify_admin_role, manager),
            (verify_manager_role, employee),
        ]:
            with pytest.raises(HTTPException) as exc:
                await fn(user)  # type: ignore[operator]
            assert exc.value.status_code == 403

        checker = requires_permission(TASK_CREATE)
        with patch("src.server.services.rbac_service.RBACService.get_role_permissions", AsyncMock(return_value={TASK_CREATE})):
            assert await checker(manager) is manager
        with patch("src.server.services.rbac_service.RBACService.get_role_permissions", AsyncMock(return_value=set())):
            with pytest.raises(HTTPException) as exc2:
                await checker(employee)
            assert exc2.value.status_code == 403

        extra_perm = next(iter(INTERNAL_EXTRA_PERMISSIONS))
        internal_user = UserProfileDTO(id=INTERNAL_ACTOR_ID, email="internal@archon.local", role="ai_agent")
        assert await requires_permission(extra_perm)(internal_user) is internal_user


class TestAuthApiRoutes:
    def _app_client(self, monkeypatch: pytest.MonkeyPatch, role: str = "admin") -> TestClient:
        app = FastAPI()
        app.include_router(auth_router)
        app.dependency_overrides[get_current_user] = lambda: UserProfileDTO(id="u1", email="u@x.com", role=role)
        monkeypatch.setattr("src.server.auth.dependencies.get_current_user", lambda: UserProfileDTO(id="u1", email="u@x.com", role=role))
        return TestClient(app)

    def test_dev_token_forbidden_and_success_and_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        from gotrue.errors import AuthApiError

        client = self._app_client(monkeypatch)
        settings_inst = MagicMock()
        settings_inst.get_setting.side_effect = lambda key, default=None: "top-secret" if key == "ADMIN_SECRET" else "false"
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)

        assert client.post("/auth/dev-token", headers={"X-Admin-Secret": "wrong"}).status_code == 403

        # CR02: PROD enabled with missing/blank ADMIN_SECRET must fail closed (403), even when header omitted
        settings_inst.get_setting.side_effect = lambda key, default=None: None if key == "ADMIN_SECRET" else "true"
        assert client.post("/auth/dev-token").status_code == 403
        assert client.post("/auth/dev-token", headers={"X-Admin-Secret": ""}).status_code == 403
        settings_inst.get_setting.side_effect = lambda key, default=None: "top-secret" if key == "ADMIN_SECRET" else "false"

        supa = MagicMock()
        supa.auth.sign_in_with_password.return_value = SimpleNamespace(
            session=SimpleNamespace(access_token="tok-1"), user=SimpleNamespace(id="u-admin", email="admin@archon.com")
        )
        monkeypatch.setattr("src.server.api_routes.auth_api.create_supabase_auth_client", lambda: supa)
        res_ok = client.post("/auth/dev-token", headers={"X-Admin-Secret": "top-secret"})
        assert res_ok.status_code == 200 and res_ok.json()["access_token"] == "tok-1"

        # CR01: explicit GoTrue invalid credentials enters bootstrap -> create_user_by_admin -> second sign_in
        auth_svc_inst = MagicMock()
        monkeypatch.setattr("src.server.api_routes.auth_api.AuthService", lambda: auth_svc_inst)
        supa.auth.sign_in_with_password.side_effect = [
            AuthApiError("Invalid login credentials", 400, "invalid_credentials"),
            SimpleNamespace(session=SimpleNamespace(access_token="tok-2"), user=SimpleNamespace(id="u-admin", email="admin@archon.com")),
        ]
        res_created = client.post("/auth/dev-token", headers={"X-Admin-Secret": "top-secret"})
        assert res_created.status_code == 200 and res_created.json()["access_token"] == "tok-2"
        auth_svc_inst.create_user_by_admin.assert_called_once()

        # CR01 + CR02: non-credential/network error must NOT bootstrap; 500/log leak no raw error or traceback
        auth_svc_inst.reset_mock()
        supa.auth.sign_in_with_password.side_effect = RuntimeError("network-secret-xyz")
        with caplog.at_level(logging.ERROR):
            res_net = client.post("/auth/dev-token", headers={"X-Admin-Secret": "top-secret"})
        assert res_net.status_code == 500 and "network-secret-xyz" not in res_net.text and "traceback" not in res_net.text.lower()
        assert "network-secret-xyz" not in caplog.text and auth_svc_inst.create_user_by_admin.call_count == 0
        assert any(r.exc_info is not None and r.exc_info[1].__cause__ is None and r.exc_info[2] is not None for r in caplog.records if "Dev token failure" in r.getMessage())

        # CR01: factory error must NOT bootstrap; bootstrap creation error must NOT be swallowed
        monkeypatch.setattr("src.server.api_routes.auth_api.create_supabase_auth_client", MagicMock(side_effect=ValueError("factory-secret-999")))
        res_fac = client.post("/auth/dev-token", headers={"X-Admin-Secret": "top-secret"})
        assert res_fac.status_code == 500 and "factory-secret-999" not in res_fac.text and auth_svc_inst.create_user_by_admin.call_count == 0
        monkeypatch.setattr("src.server.api_routes.auth_api.create_supabase_auth_client", lambda: supa)
        supa.auth.sign_in_with_password.reset_mock()
        supa.auth.sign_in_with_password.side_effect = [AuthApiError("Invalid login credentials", 400, "invalid_credentials"), SimpleNamespace(session=None, user=None)]
        auth_svc_inst.create_user_by_admin.side_effect = RuntimeError("create-fail-secret")
        res_create_err = client.post("/auth/dev-token", headers={"X-Admin-Secret": "top-secret"})
        assert res_create_err.status_code == 500 and "create-fail-secret" not in res_create_err.text and supa.auth.sign_in_with_password.call_count == 1

    def test_list_permissions_and_admin_create_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        admin_client = self._app_client(monkeypatch, role="admin")
        res = admin_client.get("/auth/permissions")
        assert res.status_code == 200
        assert TASK_CREATE in res.json()["permissions"]

        res_create = admin_client.post("/admin/users", json={})
        assert res_create.status_code == 200
        assert res_create.json() == {"status": "ok"}

        emp_client = self._app_client(monkeypatch, role="employee")
        assert emp_client.get("/auth/permissions").status_code == 403


@pytest.mark.asyncio
async def test_auth_lookup_runs_off_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import get_ident

    loop_thread = get_ident()
    user = object()
    calls = []

    def lookup(token):
        calls.append((get_ident(), token))
        return SimpleNamespace(user=user)

    client = SimpleNamespace(auth=SimpleNamespace(get_user=lookup))
    monkeypatch.setattr("src.server.auth.utils.get_supabase_client", lambda: client)
    assert await get_user_from_token("test-input") is user
    assert len(calls) == 1
    assert calls[0][1] == "test-input"
    assert calls[0][0] != loop_thread
