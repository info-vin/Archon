"""Regression guards for Task description across list, detail, update, and MCP."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from src.server.services.projects.task_service import TaskService
from src.server.services.projects.tasks.query_logic import list_tasks_logic


def _build_mock_task_client(rows: list[dict[str, Any]]) -> tuple[Mock, list[str]]:
    captured_selects: list[str] = []
    mock_client = Mock()
    mock_table = Mock()
    mock_select = Mock()
    mock_or = Mock()
    mock_order1 = Mock()
    mock_order2 = Mock()
    mock_response = Mock(data=rows)

    def record_select(cols: str) -> Mock:
        captured_selects.append(cols)
        return mock_select

    mock_order2.execute = Mock(return_value=mock_response)
    mock_order1.order.return_value = mock_order2
    mock_or.order.return_value = mock_order1
    mock_select.or_.return_value = mock_or
    mock_table.select.side_effect = record_select
    mock_client.table.return_value = mock_table
    return mock_client, captured_selects


@pytest.mark.asyncio
async def test_list_tasks_exclude_large_fields_preserves_description_in_select_and_output() -> None:
    rows = [
        {
            "id": "t1",
            "project_id": "p1",
            "title": "Task With Desc",
            "description": "Important multi-line business context",
            "status": "todo",
            "assignee": "Alice",
            "created_at": "2026-12-01",
            "updated_at": "2026-12-01",
            "sources": [],
            "code_examples": [],
        },
        {
            "id": "t2",
            "project_id": "p1",
            "title": "Task Empty Desc",
            "description": "",
            "status": "todo",
            "assignee": "Alice",
            "created_at": "2026-12-01",
            "updated_at": "2026-12-01",
            "sources": [],
            "code_examples": [],
        },
        {
            "id": "t3",
            "project_id": "p1",
            "title": "Task Unloaded Desc",
            "description": None,
            "status": "todo",
            "assignee": "Alice",
            "created_at": "2026-12-01",
            "updated_at": "2026-12-01",
            "sources": [],
            "code_examples": [],
        },
    ]
    mock_client, selects = _build_mock_task_client(rows)
    svc = TaskService(mock_client)

    ok, res = await list_tasks_logic(svc, include_closed=True, exclude_large_fields=True)
    assert ok is True
    assert len(selects) == 1
    assert "description" in selects[0], f"SELECT must keep description for ListView/MCP: {selects[0]}"

    by_id = {t["id"]: t for t in res["tasks"]}
    assert by_id["t1"]["description"] == "Important multi-line business context"
    assert by_id["t2"]["description"] == ""
    assert by_id["t3"]["description"] is None


@pytest.mark.asyncio
async def test_update_task_title_only_does_not_overwrite_description() -> None:
    from src.server.api_routes.projects.ops import update_task
    from src.server.models.auth_models import UserProfileDTO
    from src.server.schemas.projects import UpdateTaskRequest

    req = UpdateTaskRequest(title="Only Title Changed")
    user = UserProfileDTO(id="u1", email="admin@example.com", role="admin")
    mock_svc = MagicMock()
    mock_svc.update_task = AsyncMock(
        return_value=(
            True,
            {
                "task": {
                    "id": "t1",
                    "project_id": "p1",
                    "title": "Only Title Changed",
                    "description": "Original DB description",
                    "status": "todo",
                    "priority": "medium",
                    "created_at": "2026-12-01",
                    "updated_at": "2026-12-02",
                }
            },
        )
    )

    with patch("src.server.api_routes.projects.ops.TaskService", return_value=mock_svc):
        resp = await update_task("t1", req, current_user=user)

    assert resp.task is not None
    assert resp.task.description == "Original DB description"
    sent_fields = mock_svc.update_task.await_args.args[1]
    assert sent_fields == {"title": "Only Title Changed"}
    assert "description" not in sent_fields
