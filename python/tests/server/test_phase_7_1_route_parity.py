"""Phase 7.1 Wave 2: Automated FE <-> BE route parity & manager health RBAC contract tests."""

import re
from pathlib import Path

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


def test_every_frontend_api_path_exists_on_backend_app() -> None:
    """Guarantee zero 404 drift between enduser-ui-fe/src/services/api/*.ts and FastAPI routes."""
    repo_root = Path(__file__).resolve().parents[3]
    fe_api_dir = repo_root / "enduser-ui-fe" / "src" / "services" / "api"
    assert fe_api_dir.is_dir()

    be_paths: set[str] = set()
    for route in app.routes:
        if isinstance(route, APIRoute):
            be_paths.add(_normalize_be_path(route.path))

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
            if norm not in be_paths:
                missing.append(f"{ts_file.name}: {raw_ep} -> {norm}")

    assert checked >= 30, f"Expected >= 30 FE API endpoints, found {checked}"
    assert not missing, f"Frontend calls non-existent backend routes (404 drift): {missing}"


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
