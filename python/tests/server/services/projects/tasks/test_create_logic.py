"""Unit tests for task creation. Supabase calls stay on the scripted query double."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.projects.tasks.create_logic import create_info_request_task_logic, create_task_logic
from src.server.services.shared_constants import AgentUUIDs
from tests.fake_query import FakeSupabase, ScriptedQuery


def _service(responses: dict[str, list[tuple[bool, object]]] | None = None) -> MagicMock:
    service = MagicMock()
    service.supabase_client = FakeSupabase()
    service.validate_assignee = MagicMock(return_value=(True, ""))
    service.execute_query = ScriptedQuery(responses or {})
    service._notify_ai_agent_of_assignment = MagicMock()
    return service


def _created_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": "task-1",
        "project_id": "proj-1",
        "title": "Write tests",
        "description": "cover the branches",
        "status": "todo",
        "assignee": "Charlie",
        "assignee_id": None,
        "task_order": 0,
        "priority": "medium",
        "created_at": "2026-11-29T00:00:00",
        "due_date": None,
        "is_recurring": False,
        "crawler_target_id": None,
        "schedule_config": {},
    }
    row.update(overrides)
    return row


async def test_create_task_rejects_blank_title_and_project() -> None:
    service = _service()
    ok, result = await create_task_logic(service, "proj-1", "   ")
    assert ok is False
    assert "title" in result["error"]
    ok, result = await create_task_logic(service, "proj-1", 12)  # type: ignore[arg-type]
    assert ok is False
    ok, result = await create_task_logic(service, "", "Title")
    assert "Project ID" in result["error"]
    ok, result = await create_task_logic(service, None, "Title")  # type: ignore[arg-type]
    assert ok is False


async def test_create_task_resolves_agent_human_and_default_assignees() -> None:
    agent = _service({"archon_tasks": [(True, {"data": [_created_row(assignee="DevBot (Engineering)", assignee_id=AgentUUIDs.DEV_BOT)]})]})
    ok, result = await create_task_logic(
        agent,
        "proj-1",
        "Write tests",
        assignee="User",
        assignee_id=AgentUUIDs.DEV_BOT,
        collaborator_agent_ids=[AgentUUIDs.LIBRARIAN],
    )
    assert ok is True
    assert result["task"]["id"] == "task-1"
    assert result["task"]["collaborator_agent_ids"] == []
    agent._notify_ai_agent_of_assignment.assert_called_once()
    insert = agent.execute_query.calls[0].ops[0]
    assert insert[0] == "insert"
    assert isinstance(insert[1], dict)
    assert insert[1]["assignee"] == "DevBot (Engineering)"

    human = _service(
        {
            "profiles": [(True, {"data": [{"name": "Ada Lovelace"}]})],
            "archon_tasks": [(True, {"data": [_created_row(assignee="Ada Lovelace", assignee_id="human-1")]})],
        }
    )
    ok, result = await create_task_logic(human, "proj-1", "Write tests", assignee="User", assignee_id="human-1")
    assert ok is True
    assert human.execute_query.calls[0].table_name == "profiles"
    human._notify_ai_agent_of_assignment.assert_not_called()

    fallback = _service(
        {
            "profiles": [(False, {"data": []})],
            "archon_tasks": [(True, {"data": [_created_row()]})],
        }
    )
    ok, _result = await create_task_logic(fallback, "proj-1", "Write tests", assignee="", assignee_id="human-2")
    assert ok is True
    inserted = fallback.execute_query.calls[-1].ops[0][1]
    assert inserted["assignee"] == "Charlie"

    script = ScriptedQuery({"archon_tasks": [(True, {"data": [_created_row()]})]})
    original = script.__call__

    def explode_profiles(query=None, error_context="", require_data=False, max_retries=1, query_func=None):
        target = query if query is not None else query_func
        if target is not None and target.table_name == "profiles":
            raise RuntimeError("profile down")
        return original(query, error_context, require_data, max_retries, query_func)

    script.__call__ = explode_profiles  # type: ignore[method-assign]
    broken = _service()
    broken.execute_query = script
    ok, _result = await create_task_logic(broken, "proj-1", "Write tests", assignee="User", assignee_id="human-3")
    assert ok is True


async def test_create_task_matches_agent_by_name_and_keeps_explicit_assignee() -> None:
    service = _service(
        {
            "archon_tasks": [
                (
                    True,
                    {
                        "data": [
                            _created_row(
                                assignee="Librarian (Knowledge)",
                                assignee_id=None,
                                collaborator_agent_ids=["already"],
                            )
                        ]
                    },
                )
            ]
        }
    )
    ok, result = await create_task_logic(service, "proj-1", "Index", assignee="Librarian (Knowledge)")
    assert ok is True
    assert result["task"]["collaborator_agent_ids"] == ["already"]
    service._notify_ai_agent_of_assignment.assert_called_once_with(task_id="task-1", agent_id=AgentUUIDs.LIBRARIAN)


async def test_create_task_reorders_appends_sources_and_serializes_due_date() -> None:
    due = datetime(2026, 12, 1, 12, 0, 0)
    service = _service(
        {
            "rpc:increment_task_orders": [(True, {"data": []})],
            "archon_tasks": [(True, {"data": [_created_row(task_order=2, due_date=due.isoformat())]})],
        }
    )
    ok, result = await create_task_logic(
        service,
        "proj-1",
        "Write tests",
        assignee="Ada",
        task_order=2,
        feature="general",
        sources=[{"source_id": "s0"}],
        code_examples=[{"id": "c1"}],
        due_date=due,
        knowledge_source_ids=["s1"],
        priority="high",
        is_recurring=True,
        crawler_target_id="crawl-1",
        schedule_config={"minute": 15},
    )
    assert ok is True
    assert result["task"]["due_date"] == due.isoformat()
    insert = service.execute_query.calls[-1].ops[0][1]
    assert insert["feature"] == "general"
    assert insert["sources"][-1] == {"source_id": "s1", "type": "knowledge_item"}
    assert insert["due_date"] == due.isoformat()
    assert service.execute_query.calls[0].table_name == "rpc:increment_task_orders"


async def test_create_task_continues_when_reordering_fails_and_returns_insert_errors() -> None:
    warned = _service(
        {
            "rpc:increment_task_orders": [(False, {"error": "rpc missing"})],
            "archon_tasks": [(True, {"data": [_created_row(task_order=1)]})],
        }
    )
    ok, _result = await create_task_logic(warned, "proj-1", "Write tests", assignee="Ada", task_order=1)
    assert ok is True

    raising = _service({"archon_tasks": [(True, {"data": [_created_row()]})]})
    original = raising.execute_query

    def explode_rpc(query=None, error_context="", require_data=False, max_retries=1, query_func=None):
        target = query if query is not None else query_func
        if target is not None and target.table_name.startswith("rpc:"):
            raise RuntimeError("rpc down")
        return original(query, error_context, require_data, max_retries, query_func)

    raising.execute_query = explode_rpc
    ok, _result = await create_task_logic(raising, "proj-1", "Write tests", assignee="Ada", task_order=3)
    assert ok is True

    rejected = _service({"archon_tasks": [(False, {"error": "duplicate"})]})
    ok, result = await create_task_logic(rejected, "proj-1", "Write tests", assignee="Ada")
    assert ok is False
    assert result["error"] == "duplicate"

    invalid = _service()
    invalid.validate_assignee.return_value = (False, "no such assignee")
    ok, result = await create_task_logic(invalid, "proj-1", "Write tests", assignee="Ghost")
    assert result["error"] == "no such assignee"


async def test_create_task_returns_a_wrapped_error_when_the_client_raises() -> None:
    service = _service()
    service.supabase_client.table = MagicMock(side_effect=RuntimeError("socket closed"))
    ok, result = await create_task_logic(service, "proj-1", "Write tests", assignee="Ada")
    assert ok is False
    assert "socket closed" in result["error"]


async def test_create_task_ignores_a_blank_profile_name() -> None:
    service = _service(
        {
            "profiles": [(True, {"data": [{"name": ""}]})],
            "archon_tasks": [(True, {"data": [_created_row()]})],
        }
    )
    ok, _result = await create_task_logic(service, "proj-1", "Write tests", assignee="Charlie", assignee_id="human-4")
    assert ok is True
    inserted = service.execute_query.calls[-1].ops[0][1]
    assert inserted["assignee"] == "Charlie"


async def test_info_request_uses_the_configured_project_and_lead(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = MagicMock()
    settings.get_all_settings.return_value = {"default_business_project": "biz-9"}
    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _client: settings)
    service = _service()
    service.create_task = AsyncMock(return_value=(True, {"task": {"id": "info-1"}}))
    ok, result = await create_info_request_task_logic(service, "bob", "Pricing", "Need the sheet", lead_id="lead-9")
    assert ok is True
    assert result["task"]["id"] == "info-1"
    kwargs = service.create_task.await_args.kwargs
    assert kwargs["project_id"] == "biz-9"
    assert kwargs["assignee"] == "Charlie"
    assert "lead-9" in kwargs["description"]
    assert kwargs["feature"] == "information_request"


async def test_info_request_falls_back_when_settings_or_the_project_query_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = MagicMock()
    settings.get_all_settings.return_value = {}
    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _client: settings)
    monkeypatch.setattr(
        "src.server.schemas.settings.ProjectConfig.model_validate",
        MagicMock(side_effect=ValueError("bad config")),
    )
    found = _service({"archon_projects": [(True, {"data": [{"id": "proj-first"}]})]})
    found.create_task = AsyncMock(return_value=(True, {"task": {"id": "info-2"}}))
    ok, _result = await create_info_request_task_logic(found, "bob", "Pricing", "context")
    assert ok is True
    assert found.create_task.await_args.kwargs["project_id"] == "proj-first"

    missing = _service({"archon_projects": [(False, {"data": []})]})
    missing.create_task = AsyncMock(return_value=(True, {"task": {"id": "info-3"}}))
    ok, _result = await create_info_request_task_logic(missing, "bob", "Pricing", "context")
    assert missing.create_task.await_args.kwargs["project_id"] == "field_ops_001"


async def test_info_request_returns_false_when_setup_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.server.services.settings_service.SettingsService",
        MagicMock(side_effect=RuntimeError("settings down")),
    )
    service = _service()
    ok, result = await create_info_request_task_logic(service, "bob", "Pricing", "context")
    assert ok is False
    assert "settings down" in result["error"]
