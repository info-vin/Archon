"""Permanent Phase 6.11 anti-regression contract tests (4-role RBAC, Blog SSOT, Daily Report truth)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.auth_api import router as auth_router
from src.server.api_routes.projects.ops import router as projects_ops_router
from src.server.auth.dependencies import get_current_user
from src.server.models.auth_models import UserProfileDTO
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.scheduler_settings import SchedulerConfig
from src.server.schemas.wbr_settings import WBRBenchmarkConfig
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.marketing.content_handler import ApprovalManager
from src.server.services.report_context import fetch_leads_context
from src.server.services.scheduler.jobs.sentinel_patrol import run_business_sentinel


def _make_user(user_id: str, email: str, role: str) -> UserProfileDTO:
    return UserProfileDTO(id=user_id, email=email, name=email.split("@")[0], role=role)


def test_auth_permissions_allows_manager_and_admin_blocks_sales() -> None:
    app = FastAPI()
    app.include_router(auth_router, prefix="/api")

    for role, expected_status in [("manager", 200), ("system_admin", 200), ("sales", 403), ("marketing", 403)]:
        app.dependency_overrides[get_current_user] = lambda r=role: _make_user("u-1", f"{r}@archon.com", r)
        client = TestClient(app)
        resp = client.get("/api/auth/permissions")
        assert resp.status_code == expected_status, f"role={role} got {resp.status_code}"
        if expected_status == 200:
            assert isinstance(resp.json().get("permissions"), list)


def test_list_tasks_respects_rbac_task_read_team_for_alice_and_bob() -> None:
    app = FastAPI()
    app.include_router(projects_ops_router, prefix="/api")

    for role, has_team_perm, expected_assignee_filter in [
        ("sales", True, None),
        ("marketing", True, None),
        ("viewer", False, "u-viewer"),
    ]:
        user = _make_user(f"u-{role}", f"{role}@archon.com", role)
        app.dependency_overrides[get_current_user] = lambda u=user: u
        mock_task_svc = MagicMock()
        mock_task_svc.list_tasks = AsyncMock(return_value=(True, {"tasks": []}))
        mock_rbac_svc = MagicMock()
        mock_rbac_svc.has_permission = AsyncMock(return_value=has_team_perm)
        try:
            with (
                patch("src.server.api_routes.projects.ops.RBACService", return_value=mock_rbac_svc),
                patch("src.server.api_routes.projects.ops.TaskService", return_value=mock_task_svc),
            ):
                client = TestClient(app)
                resp = client.get("/api/tasks?include_closed=true&include_unassigned=true")
                assert resp.status_code == 200
                kwargs = mock_task_svc.list_tasks.call_args.kwargs
                assert kwargs["assignee_id"] == expected_assignee_filter
                assert kwargs["include_unassigned"] is has_team_perm
        finally:
            app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sentinel_auto_publish_enforces_dynamic_ssot_threshold_cover_and_publish_date() -> None:
    """Verify sentinel_patrol uses BlogQualityConfig.blog_min_send_score dynamically, requires cover, writes publish_date."""
    high_quality_body = (
        "企業導入 API 閘道與中介層時，不應直接汰換既有 ERP，否則維運代價過高。"
        "根據實測數據與上線案例，透過事件驅動與冪等佇列隔離異常，批次回補時間縮短至 2 小時內，並保留人工覆核與稽核軌跡。" * 8
    )
    old_ts = (datetime.now(UTC) - timedelta(hours=30)).isoformat()

    # Case 1: Dynamic threshold raised to 95 -> blocks post scoring below 95 (no hardcoded 80/85)
    fake_sb_block = MagicMock()
    fake_sb_block.table.return_value.select.return_value.lt.return_value.not_.in_.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
    fake_sb_block.table.return_value.select.return_value.eq.return_value.lt.return_value.execute.return_value = MagicMock(
        data=[{"id": "p-1", "title": "架構實戰", "content": high_quality_body, "image_url": "", "updated_at": old_ts, "ai_score": 90}]
    )
    fake_sb_block.table.return_value.select.return_value.eq.return_value.eq.return_value.gt.return_value.filter.return_value.execute.return_value = MagicMock(data=[])
    fake_sb_block.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])

    def _load_block(model_cls: type, *_args: object, **_kwargs: object) -> object:
        return BlogQualityConfig(BLOG_MIN_SEND_SCORE=95) if model_cls is BlogQualityConfig else SchedulerConfig()

    with (
        patch("src.server.services.scheduler.jobs.sentinel_patrol.get_supabase_client", return_value=fake_sb_block),
        patch("src.server.services.marketing.lead_lifecycle_service.load_settings_model", side_effect=_load_block),
        patch("src.server.services.marketing.blog_lifecycle_service.load_settings_model", side_effect=_load_block),
    ):
        assert await run_business_sentinel()
    assert not fake_sb_block.table.return_value.update.called, "Post missing image_url or below dynamic threshold must NOT auto-publish"

    # Case 2: Passing dynamic threshold + non-empty image_url -> writes SSOT publish_date (NOT publish_at)
    fake_sb_ok = MagicMock()
    fake_sb_ok.table.return_value.select.return_value.lt.return_value.not_.in_.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
    fake_sb_ok.table.return_value.select.return_value.eq.return_value.lt.return_value.execute.return_value = MagicMock(
        data=[
            {
                "id": "p-2",
                "title": "API 閘道整合實戰",
                "content": high_quality_body,
                "image_url": "https://picsum.photos/seed/archon-test/1024/640",
                "updated_at": old_ts,
                "ai_score": 88,
            }
        ]
    )
    fake_sb_ok.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    fake_sb_ok.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])

    def _load_ok(model_cls: type, *_args: object, **_kwargs: object) -> object:
        return BlogQualityConfig(BLOG_MIN_SEND_SCORE=70) if model_cls is BlogQualityConfig else SchedulerConfig()

    with (
        patch("src.server.services.scheduler.jobs.sentinel_patrol.get_supabase_client", return_value=fake_sb_ok),
        patch("src.server.services.marketing.lead_lifecycle_service.load_settings_model", side_effect=_load_ok),
        patch("src.server.services.marketing.blog_lifecycle_service.load_settings_model", side_effect=_load_ok),
    ):
        assert await run_business_sentinel()
    assert fake_sb_ok.table.return_value.update.called
    update_payload = fake_sb_ok.table.return_value.update.call_args[0][0]
    assert update_payload["status"] == "published"
    assert "publish_date" in update_payload and update_payload["publish_date"]
    assert "publish_at" not in update_payload


@pytest.mark.asyncio
async def test_approval_manager_sets_publish_date_and_cover_helper_is_non_empty() -> None:
    sb = MagicMock()
    table = MagicMock()
    sb.table.return_value = table
    table.update.return_value = table
    table.eq.return_value = table

    mgr = ApprovalManager(sb)
    mgr.execute_query = MagicMock(return_value=(True, {"data": [{"id": "p-1"}]}))  # type: ignore[method-assign]
    ok = await mgr.process_approval("blog", "p-1", "approve", "LGTM")
    assert ok is True
    payload = table.update.call_args[0][0]
    assert payload["status"] == "published"
    assert "publish_date" in payload and payload["publish_date"]
    assert BlogGenerator._build_cover_image_url("聲活數位").startswith("https://")


def test_report_context_marks_changes_requested_as_not_publishable() -> None:
    repo = MagicMock(spec=BaseRepository)
    repo.supabase_client = MagicMock()
    repo.execute_query.side_effect = [
        (True, {"data": []}),  # recent leads
        (True, {"data": []}),  # qualified pool
        (True, {"data": [{"title": "聲活數位文章", "status": "changes_requested", "ai_score": 100}]}),
    ]
    cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    with patch("src.server.services.report_context.load_settings_model") as mock_load:
        mock_load.side_effect = [WBRBenchmarkConfig(), BlogQualityConfig()]
        ctx = fetch_leads_context(repo, cutoff)

    assert "聲活數位文章" in ctx
    assert "已退回修改，不可排程發布" in ctx
    repo.supabase_client.table("blog_posts").select.return_value.neq.assert_called_with("status", "archived")


@pytest.mark.asyncio
async def test_list_tasks_normalizes_agent_uuid_and_rejection_executes_real_blog_rewrite() -> None:
    from src.server.services.marketing.blog_research_audit import revise_rejected_blog_post
    from src.server.services.projects.tasks.query_logic import list_tasks_logic
    from src.server.services.shared_constants import AgentNames, AgentUUIDs

    svc = MagicMock()
    svc.supabase_client = MagicMock()
    svc.execute_query.return_value = (
        True,
        {
            "data": [
                {
                    "id": "t-1",
                    "project_id": "proj-1",
                    "title": "[Sales Follow-up] Qualified Leads",
                    "description": "desc",
                    "status": "done",
                    "assignee": AgentUUIDs.MARKET_BOT,
                    "assignee_id": AgentUUIDs.MARKET_BOT,
                    "feature": "sales_followup",
                    "created_at": "2026-12-17T00:00:00Z",
                    "updated_at": "2026-12-17T00:00:00Z",
                }
            ]
        },
    )
    ok, res = await list_tasks_logic(svc, include_closed=True, exclude_large_fields=True)
    assert ok is True
    assert res["tasks"][0]["assignee"] == AgentNames.MARKET_BOT
    assert res["tasks"][0]["feature"] == "sales_followup"

    # Real rejection rewrite loop updates blog_posts back to 'review' and notifies Telegram when passing gate
    revised_body = (
        "企業導入 API 閘道與中介層時，不應直接汰換既有系統，否則維運代價過高。"
        "根據實測數據與上線案例，透過事件驅動、冪等佇列與人工覆核稽核軌跡，批次回補時間縮短至 2 小時內。" * 8
    )
    fake_sb = MagicMock()
    fake_sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": "post-100", "title": "聲活數位舊稿", "content": "舊內容", "excerpt": "舊摘要", "image_url": ""}]
    )
    fake_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[{"id": "post-100"}])

    with (
        patch("src.server.services.settings_service.load_settings_model", return_value=BlogQualityConfig(BLOG_MIN_SEND_SCORE=70, BLOG_ENABLE_EEAT_JUDGE=False)),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch(
            "src.server.services.marketing.blog_generator.BlogGenerator._generate_json_with_prompt",
            AsyncMock(return_value=('{"title":"聲活數位修訂稿"}', {"title": "聲活數位修訂稿", "content": revised_body, "excerpt": "新摘要"})),
        ),
        patch("src.server.services.marketing.blog_generator.BlogGenerator._notify_approval_card", AsyncMock()) as mock_notify,
    ):
        passed = await revise_rejected_blog_post(fake_sb, "post-100", "樣板套話過多")

    assert passed is True
    upd_payload = fake_sb.table.return_value.update.call_args[0][0]
    assert upd_payload["status"] == "review"
    assert upd_payload["title"] == "聲活數位修訂稿"
    assert upd_payload["image_url"].startswith("https://")
    assert mock_notify.awaited


def test_patch_admin_user_works_for_admin_and_blocks_manager() -> None:
    from src.server.api_routes.admin_api import router as admin_router

    app = FastAPI()
    app.include_router(admin_router)

    # Manager must get 403
    app.dependency_overrides[get_current_user] = lambda: _make_user("u-mgr", "charlie@archon.com", "manager")
    client = TestClient(app)
    assert client.patch("/api/admin/users/u-target", json={"status": "active"}).status_code == 403

    # Admin succeeds via PATCH /api/admin/users/{id}
    app.dependency_overrides[get_current_user] = lambda: _make_user("u-adm", "admin@archon.com", "system_admin")
    updated = _make_user("u-target", "alice@archon.com", "sales")
    with (
        patch("src.server.api_routes.admin_api.admin_service.update_user_role", AsyncMock(return_value=updated)),
        patch("src.server.services.profile_service.ProfileService.update_profile", return_value=(True, updated)),
    ):
        resp = client.patch("/api/admin/users/u-target", json={"role": "sales", "status": "active"})
    app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert resp.json()["profile"]["email"] == "alice@archon.com"


def test_create_task_contract_rejects_invalid_method_schema_and_cross_dept_with_zero_db_write() -> None:
    """Verify wrong HTTP verb, missing required title, and cross-dept RBAC reject before TaskService.create_task."""
    app = FastAPI()
    app.include_router(projects_ops_router, prefix="/api")
    mock_task_svc = MagicMock()
    mock_task_svc.create_task = AsyncMock(
        return_value=(
            True,
            {
                "task": {
                    "id": "t-created-1",
                    "project_id": "00000000-0000-0000-0000-000000000000",
                    "title": "Cross-layer contract task",
                    "description": "Full body content preserved.",
                    "status": "todo",
                    "assignee": "Alice",
                }
            },
        )
    )
    sales_user = UserProfileDTO(
        id="u-sales", email="alice@archon.com", name="Alice", role="sales", department="Sales"
    )
    app.dependency_overrides[get_current_user] = lambda: sales_user
    client = TestClient(app)
    try:
        with (
            patch("src.server.api_routes.projects.ops.TaskService", return_value=mock_task_svc),
            patch(
                "src.server.api_routes.projects.ops.ProfileService.get_profile",
                return_value=(True, {"id": "u-eng", "name": "Dev", "department": "Engineering"}),
            ),
        ):
            # 1) Wrong HTTP method -> 405, zero DB write
            assert client.put("/api/tasks", json={"title": "Bad method"}).status_code == 405
            mock_task_svc.create_task.assert_not_awaited()

            # 2) Missing required field `title` -> 422, zero DB write
            assert client.post("/api/tasks", json={"description": "No title"}).status_code == 422
            mock_task_svc.create_task.assert_not_awaited()

            # 3) Cross-department assignment by non-admin -> 403, zero DB write
            resp_403 = client.post(
                "/api/tasks",
                json={
                    "project_id": "00000000-0000-0000-0000-000000000000",
                    "title": "Cross dept",
                    "description": "Blocked",
                    "assignee_id": "11111111-1111-1111-1111-111111111111",
                },
            )
            assert resp_403.status_code == 403, resp_403.text
            mock_task_svc.create_task.assert_not_awaited()

            # 4) Valid payload -> 200 with CreateTaskResponse envelope containing task.id & description
            resp_ok = client.post(
                "/api/tasks",
                json={
                    "project_id": "00000000-0000-0000-0000-000000000000",
                    "title": "Cross-layer contract task",
                    "description": "Full body content preserved.",
                },
            )
            assert resp_ok.status_code == 200, resp_ok.text
            body = resp_ok.json()
            assert body["message"] == "Task created successfully"
            assert body["task"]["id"] == "t-created-1"
            assert body["task"]["description"] == "Full body content preserved."
            mock_task_svc.create_task.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_get_task_preserves_description_and_maps_attachments_to_agent_output() -> None:
    """Verify GET task conversion never returns title-only without description or attachments->agent_output."""
    from src.server.services.projects.tasks.query_logic import get_task_logic

    svc = MagicMock()
    svc.supabase_client = MagicMock()
    svc.execute_query.side_effect = [
        (
            True,
            {
                "data": [
                    {
                        "id": "t-read-1",
                        "project_id": "00000000-0000-0000-0000-000000000000",
                        "title": "Readback check",
                        "description": "Detailed body must survive DB readback.",
                        "status": "done",
                        "attachments": [
                            {
                                "agent_id": "f0f00000-0000-0000-0000-000000000000",
                                "timestamp": "2026-12-23T00:00:00Z",
                                "output": {"messages": [{"role": "supervisor", "content": "ok"}]},
                            }
                        ],
                    }
                ]
            },
        ),
        (True, {"data": []}),  # token_usage
    ]
    ok, res = await get_task_logic(svc, "t-read-1")
    assert ok is True
    task = res["task"]
    assert task["title"] == "Readback check"
    assert task["description"] == "Detailed body must survive DB readback."
    assert task["agent_output"]["messages"][0]["role"] == "supervisor"

