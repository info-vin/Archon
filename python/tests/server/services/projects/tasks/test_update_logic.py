"""Unit tests for task update logic. The database and SSE bus are mocked."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.projects.tasks.update_logic import update_task_logic
from src.server.services.shared_constants import AgentUUIDs
from tests.fake_query import FakeSupabase, QueryChain, ScriptedQuery


def _service(
    task: dict[str, object] | None = None,
    update_row: dict[str, object] | None = None,
) -> MagicMock:
    current = task or {"id": "task-1", "status": "todo"}
    service = MagicMock()
    service.supabase_client = FakeSupabase()
    service.get_task = AsyncMock(return_value=(True, {"task": current}))
    service.validate_status = MagicMock(return_value=(True, ""))
    service.validate_assignee = MagicMock(return_value=(True, ""))
    service._notify_ai_agent_of_assignment = MagicMock()
    row = update_row or {"id": "task-1", "status": "todo"}
    service.execute_query = ScriptedQuery({"archon_tasks": [(True, {"data": [row]})]})
    return service


def _update_payload(service: MagicMock) -> dict[str, object]:
    query = service.execute_query.calls[-1]
    assert isinstance(query, QueryChain)
    for op, payload in query.ops:
        if op == "update" and isinstance(payload, dict):
            return payload
    raise AssertionError("update payload was not recorded")


@pytest.fixture
def broadcast(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sender = AsyncMock()
    monkeypatch.setattr("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", sender)
    return sender


async def test_update_rejects_a_missing_task_and_invalid_fields(broadcast: AsyncMock) -> None:
    missing = _service()
    missing.get_task.return_value = (False, {})
    ok, result = await update_task_logic(missing, "task-1", {"title": "X"})
    assert ok is False
    assert result["error"] == "Task not found"

    named = _service()
    named.get_task.return_value = (False, {"error": "gone"})
    ok, result = await update_task_logic(named, "task-1", {"title": "X"})
    assert result["error"] == "gone"

    invalid_status = _service()
    invalid_status.validate_status.return_value = (False, "bad status")
    ok, result = await update_task_logic(invalid_status, "task-1", {"status": "nope"})
    assert ok is False
    assert result["error"] == "bad status"

    invalid_assignee = _service()
    invalid_assignee.validate_assignee.return_value = (False, "bad assignee")
    ok, result = await update_task_logic(invalid_assignee, "task-1", {"assignee": "Ghost"})
    assert result["error"] == "bad assignee"
    broadcast.assert_not_awaited()


async def test_update_writes_every_field_and_notifies_an_agent(broadcast: AsyncMock) -> None:
    due = datetime(2026, 11, 29, 8, 0, 0)
    completed = datetime(2026, 11, 29, 9, 0, 0)
    service = _service(update_row={"id": "task-1", "status": "review"})
    fields = {
        "title": "Rewrite",
        "description": "details",
        "status": "review",
        "assignee": "DevBot",
        "assignee_id": AgentUUIDs.DEV_BOT,
        "collaborator_agent_ids": [AgentUUIDs.LIBRARIAN],
        "task_order": 4,
        "feature": "information_request",
        "attachments": [{"name": "note.txt"}],
        "due_date": due,
        "priority": "high",
        "is_recurring": True,
        "crawler_target_id": "crawl-1",
        "schedule_config": {"hour": 9},
        "completed_at": completed,
        "retry_count": 2,
    }
    ok, result = await update_task_logic(service, "task-1", fields)
    assert ok is True
    assert result["message"] == "Task updated successfully"
    payload = _update_payload(service)
    assert payload["title"] == "Rewrite"
    assert payload["due_date"] == due.isoformat()
    assert payload["completed_at"] == completed.isoformat()
    assert payload["retry_count"] == 2
    assert payload["collaborator_agent_ids"] == [AgentUUIDs.LIBRARIAN]
    service._notify_ai_agent_of_assignment.assert_called_once_with(task_id="task-1", agent_id=AgentUUIDs.DEV_BOT)
    broadcast.assert_awaited()


async def test_update_serializes_string_dates_and_skips_notify_during_lifecycle(broadcast: AsyncMock) -> None:
    service = _service()
    ok, _result = await update_task_logic(
        service,
        "task-1",
        {"due_date": "2026-12-01", "completed_at": "2026-12-02", "status": "doing", "assignee": "DevBot"},
    )
    assert ok is True
    payload = _update_payload(service)
    assert payload["due_date"] == "2026-12-01"
    assert payload["completed_at"] == "2026-12-02"
    service._notify_ai_agent_of_assignment.assert_not_called()
    broadcast.assert_awaited()


async def test_status_transitions_set_and_clear_completed_at(broadcast: AsyncMock) -> None:
    finishing = _service({"id": "task-1", "status": "doing"})
    finishing.execute_query = ScriptedQuery({"archon_tasks": [(True, {"data": [{"id": "task-1", "status": "done"}]})]})
    ok, _result = await update_task_logic(finishing, "task-1", {"status": "done"})
    assert ok is True
    assert "completed_at" in _update_payload(finishing)

    reopening = _service({"id": "task-1", "status": "done"})
    ok, _result = await update_task_logic(reopening, "task-1", {"status": "todo"})
    assert ok is True
    assert _update_payload(reopening)["completed_at"] is None

    staying = _service({"id": "task-1", "status": "done"})
    ok, _result = await update_task_logic(staying, "task-1", {"status": "done", "assignee": "Charlie"})
    assert ok is True
    assert "completed_at" not in _update_payload(staying)
    staying._notify_ai_agent_of_assignment.assert_not_called()


async def test_update_returns_the_repository_error_and_swallows_exceptions(broadcast: AsyncMock) -> None:
    failed = _service()
    failed.execute_query = ScriptedQuery({"archon_tasks": [(False, {"error": "row locked"})]})
    ok, result = await update_task_logic(failed, "task-1", {"title": "X"})
    assert ok is False
    assert result["error"] == "row locked"

    unnamed = _service()
    unnamed.execute_query = ScriptedQuery({"archon_tasks": [(False, {})]})
    ok, result = await update_task_logic(unnamed, "task-1", {"title": "X"})
    assert result["error"] == "Update failed"

    exploded = _service()
    exploded.get_task.side_effect = RuntimeError("db down")
    ok, result = await update_task_logic(exploded, "task-1", {"title": "X"})
    assert ok is False
    assert "db down" in result["error"]
    broadcast.assert_not_awaited()


async def test_update_persists_and_merges_metadata_without_exposing_external_api(broadcast: AsyncMock) -> None:
    from src.server.schemas.projects import UpdateTaskRequest

    service = _service(
        task={"id": "task-1", "status": "doing", "metadata": {"origin": "scheduler", "keep": 1}},
        update_row={"id": "task-1", "status": "done"},
    )
    audit = {"final_score": 92, "min_score": 85, "passed": True}
    ok, _ = await update_task_logic(
        service,
        "task-1",
        {"status": "done", "metadata": {"quality_audit": audit, "held_for_review": False}},
    )
    assert ok is True
    payload = _update_payload(service)
    assert payload["status"] == "done"
    assert payload["metadata"] == {
        "origin": "scheduler",
        "keep": 1,
        "quality_audit": audit,
        "held_for_review": False,
    }

    bad_meta = _service()
    ok_bad, res_bad = await update_task_logic(bad_meta, "task-1", {"metadata": "not-a-dict"})  # type: ignore[typeddict-item]
    assert ok_bad is False
    assert "metadata" in res_bad["error"].lower()

    # External API UpdateTaskRequest must NOT allow arbitrary metadata overwrite
    assert "metadata" not in UpdateTaskRequest.model_fields
    req = UpdateTaskRequest.model_validate({"title": "Safe", "metadata": {"evil": True}})
    assert "metadata" not in req.model_dump()
