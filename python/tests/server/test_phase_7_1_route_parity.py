"""Phase 7.1 Wave 2: Automated FE <-> BE route parity & manager health RBAC contract tests."""

import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from src.server.main import app


def _normalize_fe_path(raw: str) -> str:
    """Strip query params and normalize ${...} template placeholders to {param}."""
    path = raw.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]+\}", "{param}", path)
    if path.endswith("/") and len(path) > 1:
        path = path[:-1]
    return path


def _normalize_be_path(raw: str) -> str:
    path = re.sub(r"\{[^}]+\}", "{param}", raw)
    if path.endswith("/") and len(path) > 1:
        path = path[:-1]
    return path


def _assert_enduser_routes() -> None:
    """Check literal callAPI paths and HTTP methods against registered FastAPI routes."""
    repo_root = Path(__file__).resolve().parents[3]
    fe_api_dir = repo_root / "enduser-ui-fe" / "src" / "services" / "api"
    assert fe_api_dir.is_dir()

    be_paths: set[tuple[str, str]] = set()
    for route in app.routes:
        if isinstance(route, APIRoute):
            be_paths.update((method, _normalize_be_path(route.path)) for method in route.methods)

    call_pattern = re.compile(r"callAPI(?:<[^>]+>)?\(\s*[`'\"](/api/[^`'\"]+)[`'\"]")
    missing: list[str] = []
    checked = 0
    for ts_file in sorted(fe_api_dir.glob("*.ts")):
        if ts_file.name.endswith(".test.ts"):
            continue
        text = ts_file.read_text(encoding="utf-8")
        for match in call_pattern.finditer(text):
            raw_ep = match.group(1)
            # Strip trailing ${query} suffix cleanly
            cleaned = re.sub(r"\$\{query\}$", "", raw_ep)
            norm = _normalize_fe_path(cleaned)
            checked += 1
            options = text[match.end():].lstrip()
            method = "GET"
            if options.startswith(",") and not re.match(r",\s*\{\s*headers:\s*\{[^{}]*\}\s*,?\s*\}\s*\)", options):
                verb = re.match(r""",\s*\{\s*method:\s*['"]([A-Z]+)['"]""", options)
                assert verb, f"Unresolved HTTP method in {ts_file.name}: {raw_ep}"
                method = verb[1]
            if (method, norm) not in be_paths:
                missing.append(f"{ts_file.name}: {method} {raw_ep} -> {norm}")

    assert checked >= 30, f"Expected >= 30 FE API endpoints, found {checked}"
    assert not missing, f"Frontend method/path missing on backend: {missing}"


def test_system_health_and_connectivity_allow_manager_team_read_permission() -> None:
    """Charlie (manager) must not receive 403 on /api/system/health/ai or /api/system/logs/connectivity."""
    target_paths = {"/api/system/health/ai", "/api/system/logs/connectivity"}
    found: set[str] = set()
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path in target_paths:
            found.add(route.path)
            dep_str = " ".join(repr(d.dependency) for d in route.dependencies)
            # Verify route uses requires_permission dependency rather than admin-only verify_admin_role
            assert "verify_admin_role" not in dep_str
    assert found == target_paths


def test_agent_approval_review_accepts_json_body_and_auto_resumes_checkpoint() -> None:
    """Verify POST /api/agents/approvals/{id}/review accepts ops.ts JSON body (no 422) and resumes checkpoint."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from fastapi.testclient import TestClient

    from src.server.auth.dependencies import get_current_user, verify_manager_role
    from src.server.models.auth_models import UserProfileDTO

    fake_user = UserProfileDTO(id="u-mgr", email="charlie@archon.com", role="manager", full_name="Charlie")
    fake_dto = SimpleNamespace(approval_id="apr-42", status="APPROVED", conversation_id="conv-42")

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[verify_manager_role] = lambda: True
    try:
        with (
            patch("src.agents.approval_manager.AgentApprovalManager.review_approval", new=AsyncMock(return_value=fake_dto)) as mock_rev,
            patch("src.agents.workflow.engine.WorkflowEngine.resume_from_checkpoint", new=AsyncMock(return_value={"success": True})) as mock_resume,
        ):
            client = TestClient(app)
            resp = client.post("/api/agents/approvals/apr-42/review", json={"approved": True, "reason": "LGTM"})
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["success"] is True
            assert "workflow resumed" in body["message"]
            mock_rev.assert_awaited_once_with(approval_id="apr-42", approved=True, reviewer_id="u-mgr", reason="LGTM")
            mock_resume.assert_awaited_once_with(conversation_id="conv-42")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(verify_manager_role, None)

    # Verify non-manager (Alice / sales) is blocked with 403 Forbidden
    alice_user = UserProfileDTO(id="u-sales", email="alice@archon.com", role="sales", full_name="Alice")
    app.dependency_overrides[get_current_user] = lambda: alice_user
    try:
        client = TestClient(app)
        resp_forbidden = client.post("/api/agents/approvals/apr-42/review", json={"approved": True})
        assert resp_forbidden.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_visit_logs_rbac_scoping_and_summary_form_field() -> None:
    """Verify sales reads own visit logs (scoped user_id), manager reads all, and POST accepts summary Form."""
    from unittest.mock import AsyncMock, patch

    from fastapi.testclient import TestClient

    from src.server.auth.dependencies import get_current_user
    from src.server.models.auth_models import UserProfileDTO

    alice = UserProfileDTO(id="u-sales", email="alice@archon.com", role="sales", full_name="Alice")
    charlie = UserProfileDTO(id="u-mgr", email="charlie@archon.com", role="manager", full_name="Charlie")
    client = TestClient(app)

    app.dependency_overrides[get_current_user] = lambda: alice
    try:
        with patch("src.server.api_routes.visit_log_api.visit_log_service.list_logs", new=AsyncMock(return_value=(True, []))) as mock_list:
            resp = client.get("/api/visit-logs?lead_id=l1")
            assert resp.status_code == 200
            mock_list.assert_awaited_once_with(lead_id="l1", user_id="u-sales")

        with patch("src.server.api_routes.visit_log_api.visit_log_service.create_log", new=AsyncMock(return_value=(True, {"id": "v1"}))) as mock_create:
            resp_post = client.post("/api/visit-logs", data={"lead_id": "l1", "company_name": "Acme", "summary": "Intro meeting"})
            assert resp_post.status_code == 201
            sent_data = mock_create.call_args.kwargs["data"]
            assert sent_data["summary"] == "Intro meeting"
            assert sent_data["user_id"] == "u-sales"
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    app.dependency_overrides[get_current_user] = lambda: charlie
    try:
        with patch("src.server.api_routes.visit_log_api.visit_log_service.list_logs", new=AsyncMock(return_value=(True, []))) as mock_list:
            resp_mgr = client.get("/api/visit-logs")
            assert resp_mgr.status_code == 200
            mock_list.assert_awaited_once_with(lead_id=None, user_id=None)
    finally:
        app.dependency_overrides.pop(get_current_user, None)

def test_every_frontend_api_path_exists_on_backend_app() -> None:
    _assert_enduser_routes()


def test_missing_write_verb_fails_even_when_get_exists(monkeypatch):
    endpoint = "/api/marketing/leads"
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.rstrip("/") == endpoint]
    assert any("GET" in r.methods for r in routes)
    assert any("POST" in r.methods for r in routes)
    with monkeypatch.context() as patch:
        for route in routes:
            patch.setattr(route, "methods", route.methods - {"POST"})
        with pytest.raises(AssertionError, match=f"POST {endpoint}"):
            _assert_enduser_routes()
    _assert_enduser_routes()


_KNOWN_ARCHON_UI_MAIN_MISMATCHES: frozenset[tuple[str, str]] = frozenset()


def test_archon_ui_main_route_parity_and_no_new_mismatches() -> None:
    """Scan archon-ui-main callAPIWithETag calls against FastAPI OpenAPI routes."""
    repo_root = Path(__file__).resolve().parents[3]
    ui_root = repo_root / "archon-ui-main" / "src"
    assert ui_root.is_dir()

    be_paths: set[tuple[str, str]] = set()
    for route in app.routes:
        if isinstance(route, APIRoute):
            be_paths.update((method, _normalize_be_path(route.path)) for method in route.methods)

    pat = re.compile(r"callAPIWithETag(?:<[^>]+>)?\(\s*[`'\"](/api/[^`'\"]+)[`'\"]")
    checked = 0
    missing: set[tuple[str, str]] = set()
    for ts_file in sorted(ui_root.rglob("*.ts*")):
        if ".test." in ts_file.name or "__tests__" in str(ts_file):
            continue
        text = ts_file.read_text(encoding="utf-8", errors="ignore")
        for match in pat.finditer(text):
            raw_ep = match.group(1)
            norm = _normalize_fe_path(raw_ep)
            tail = text[match.end() : match.end() + 120].lstrip()
            verb_m = re.match(r",\s*\{\s*method:\s*['\"]([A-Z]+)['\"]", tail)
            method = verb_m.group(1) if verb_m else "GET"
            checked += 1
            if (method, norm) not in be_paths:
                missing.add((method, norm))

    assert checked >= 35, f"Expected >= 35 archon-ui-main API calls, found {checked}"
    assert missing == _KNOWN_ARCHON_UI_MAIN_MISMATCHES, (
        f"archon-ui-main route parity drifted: "
        f"new={sorted(missing - _KNOWN_ARCHON_UI_MAIN_MISMATCHES)} "
        f"resolved={sorted(_KNOWN_ARCHON_UI_MAIN_MISMATCHES - missing)}"
    )


def test_openapi_declares_create_task_required_title_and_response_envelope() -> None:
    """Verify OpenAPI contract for POST /api/tasks matches FE CreateTaskResponse."""
    schema = app.openapi()
    post_op = schema["paths"]["/api/tasks"]["post"]
    req_ref = post_op["requestBody"]["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
    req_schema = schema["components"]["schemas"][req_ref]
    assert "title" in req_schema.get("required", [])
    resp_ref = post_op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
    resp_schema = schema["components"]["schemas"][resp_ref]
    assert {"message", "task"}.issubset(set(resp_schema.get("properties", {}).keys()))


def test_g12_no_double_prefixed_knowledge_item_routes() -> None:
    """Verify duplicate /api/knowledge-items/knowledge-items/* routes are removed, unique, and static precedes dynamic."""
    knowledge_routes = [
        r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/knowledge-items")
    ]
    bad_routes = [r.path for r in knowledge_routes if "/knowledge-items/knowledge-items" in r.path]
    assert not bad_routes, f"Double-prefixed routes still registered: {bad_routes}"

    seen: set[tuple[str, str]] = set()
    dups: list[tuple[str, str]] = []
    for r in knowledge_routes:
        for method in r.methods:
            key = (method, r.path)
            if key in seen:
                dups.append(key)
            seen.add(key)
    assert not dups, f"Duplicate knowledge-items method/path registrations: {dups}"

    get_paths = [r.path for r in knowledge_routes if "GET" in r.methods]
    assert "/api/knowledge-items/sources" in get_paths
    assert "/api/knowledge-items/{source_id}" in get_paths
    assert get_paths.index("/api/knowledge-items/sources") < get_paths.index("/api/knowledge-items/{source_id}")

    openapi_paths = set(app.openapi()["paths"].keys())
    assert not any("/knowledge-items/knowledge-items" in p for p in openapi_paths)
    assert "/api/knowledge-items/sources" in openapi_paths
    assert "/api/knowledge-items/{source_id}" in openapi_paths
    assert "/api/knowledge-items/{source_id}/chunks" in openapi_paths


def test_g11_update_document_rejects_unknown_and_empty_fields() -> None:
    """Verify PUT /api/projects/{id}/docs/{doc_id} rejects id/project_id/unknown fields and empty body with 422."""
    from unittest.mock import MagicMock, patch

    from fastapi.testclient import TestClient

    from src.server.auth.dependencies import get_current_user
    from src.server.models.auth_models import UserProfileDTO

    admin = UserProfileDTO(id="u-adm", email="admin@archon.com", name="Admin", role="system_admin", department="IT")
    mock_doc_svc = MagicMock()
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        with patch("src.server.api_routes.projects.core.DocumentService", return_value=mock_doc_svc):
            client = TestClient(app)
            for payload in ({}, {"id": "hijack"}, {"project_id": "other"}, {"unknown_field": 1}):
                resp = client.put("/api/projects/p-1/docs/d-1", json=payload)
                assert resp.status_code == 422, f"{payload} got {resp.status_code}: {resp.text}"
            mock_doc_svc.update_document.assert_not_called()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize(
    "reload_result",
    [
        (False, {"error": "reload failed"}),
        (True, {"document": {}}),
        (True, {"document": {"id": "other-doc"}}),
    ],
)
def test_g11_update_document_never_returns_success_with_null_document(
    reload_result: tuple[bool, dict[str, object]],
) -> None:
    """Verify PUT /api/projects/{id}/docs/{doc_id} returns 500 on reload error, empty dict, or ID mismatch."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from fastapi.testclient import TestClient

    from src.server.auth.dependencies import get_current_user
    from src.server.models.auth_models import UserProfileDTO

    admin = UserProfileDTO(id="u-adm", email="admin@archon.com", name="Admin", role="system_admin", department="IT")
    mock_doc_svc = MagicMock()
    mock_doc_svc.update_document.return_value = (True, {"data": []})
    mock_doc_svc.get_document.return_value = reload_result

    mock_proj_svc = MagicMock()
    mock_proj_svc.get_project = AsyncMock(return_value=(True, {"project": {"id": "p-1", "department": "IT"}}))

    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        with (
            patch("src.server.api_routes.projects.core.DocumentService", return_value=mock_doc_svc),
            patch("src.server.api_routes.projects.core.ProjectService", return_value=mock_proj_svc),
        ):
            resp = TestClient(app).put("/api/projects/p-1/docs/d-1", json={"title": "Updated"})
        assert resp.status_code == 500
        assert "reconcile" in resp.text.lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)
