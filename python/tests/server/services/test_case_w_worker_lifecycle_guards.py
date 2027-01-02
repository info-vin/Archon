"""Case W lifecycle guards: real list_tasks -> Worker hydration, claim-failure refusal, and wait-stage cleanup."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from src.server.repositories.blog_daily_receipt_repository import build_candidate_key, claim_daily_candidate
from src.server.services.projects.task_service import TaskService
from src.server.services.shared_constants import AgentUUIDs, TaskFeatureEnum, TaskStatusEnum
from src.server.services.system.worker_service import WorkerService
from tests.helpers.daily_blog_fakes import InMemoryDailyReceiptStore, make_daily_blog_supabase


def _make_inmemory_task_service(rows: dict[str, dict], receipt_sb: object | None = None) -> TaskService:
    """Build a real TaskService whose execute_query reads/updates in-memory rows (real list/get/update logic)."""

    class _FakeTableQuery:
        def __init__(self, table_name: str) -> None:
            self.table_name = table_name
            self.op = "select"
            self.filters: list[tuple[str, object]] = []
            self.payload: dict | None = None

        def select(self, *_a: object, **_kw: object) -> _FakeTableQuery:
            self.op = "select"
            return self

        def update(self, data: dict) -> _FakeTableQuery:
            self.op = "update"
            self.payload = dict(data)
            return self

        def eq(self, col: str, val: object) -> _FakeTableQuery:
            self.filters.append((col, val))
            return self

        def ilike(self, *_a: object, **_kw: object) -> _FakeTableQuery:
            return self

        def neq(self, *_a: object, **_kw: object) -> _FakeTableQuery:
            return self

        def or_(self, *_a: object, **_kw: object) -> _FakeTableQuery:
            return self

        def order(self, *_a: object, **_kw: object) -> _FakeTableQuery:
            return self

    class _FakeSB:
        def table(self, name: str) -> _FakeTableQuery:
            if receipt_sb is not None and name not in ("archon_tasks", "token_usage"):
                return receipt_sb.table(name)  # type: ignore[attr-defined]
            return _FakeTableQuery(name)

    ts = TaskService(supabase_client=_FakeSB())

    def _exec(query_func: _FakeTableQuery, error_context: str = "") -> tuple[bool, dict]:
        if query_func.table_name == "token_usage":
            return True, {"data": []}
        matched = [r for r in rows.values() if all(r.get(col) == val for col, val in query_func.filters)]
        if query_func.op == "select":
            if not matched and any(c == "id" for c, _ in query_func.filters):
                return False, {"error": error_context}
            return True, {"data": [dict(r) for r in matched]}
        if query_func.op == "update" and query_func.payload is not None:
            if not matched:
                return False, {"error": error_context}
            updated = []
            for r in matched:
                rows[r["id"]] = {**rows[r["id"]], **query_func.payload}
                updated.append(dict(rows[r["id"]]))
            return True, {"data": updated}
        return False, {"error": "unsupported"}

    ts.execute_query = _exec  # type: ignore[method-assign]
    return ts


@pytest.mark.asyncio
async def test_case_w_real_list_tasks_omits_metadata_while_worker_hydrates_and_preserves_history() -> None:
    """Public list_tasks_logic stays metadata-free; Worker hydrates via get_task, keeps same attempt_id & preserves all history."""
    initial_meta = {
        "candidate_leads": [{"lead_id": "lead-r3", "company_name": "星辰雲", "description": "需求"}],
        "worker_recovery": {
            "first_interrupted_at": "2027-01-02T00:00:00+00:00",
            "first_action": "redispatched",
            "total_recovery_events": 1,
            "events": [{"action": "redispatched", "attempt": 1}],
        },
        "worker_execution": {
            "first_started_at": "2027-01-02T00:01:00+00:00",
            "last_attempt_id": "att-prev",
            "last_stage": "claimed_processing",
            "last_status": "processing",
            "events": [
                {
                    "stage": "claimed_processing",
                    "attempt_id": "att-prev",
                    "agent_id": "market-bot",
                    "status": "processing",
                    "timestamp": "2027-01-02T00:01:00+00:00",
                }
            ],
        },
    }
    rows = {
        "t-r3-exec": {
            "id": "t-r3-exec",
            "project_id": "proj-1",
            "title": "Daily Market Intelligence",
            "description": "desc",
            "status": TaskStatusEnum.DISPATCHED.value,
            "assignee": "MarketBot",
            "assignee_id": AgentUUIDs.MARKET_BOT,
            "task_order": 0,
            "feature": TaskFeatureEnum.CONTENT_MARKETING.value,
            "priority": "high",
            "created_at": "2027-01-02T00:00:00+00:00",
            "updated_at": "2027-01-02T00:05:00+00:00",
            "archived": False,
            "retry_count": 1,
            "metadata": initial_meta,
        },
    }
    real_ts = _make_inmemory_task_service(rows)
    ok_list, list_res = await real_ts.list_tasks(status=TaskStatusEnum.DISPATCHED.value)
    assert ok_list is True and len(list_res["tasks"]) == 1
    assert "metadata" not in list_res["tasks"][0]  # Public list DTO MUST NOT expose private metadata

    with (
        patch("src.server.services.system.worker_service.task_service", real_ts),
        patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", AsyncMock()),
        patch("src.server.services.system.worker_service.global_throttler.wait_for_capacity", AsyncMock()),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", AsyncMock(side_effect=RuntimeError("boom"))),
        patch(
            "src.server.services.settings_service.SettingsService.get_setting",
            side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0", "WORKER_RATE_LIMIT_TIER": "lite"}.get(k),
        ),
    ):
        ws = WorkerService(max_concurrent_tasks=1)
        await ws._process_queued_tasks()
        await asyncio.gather(*list(ws._active_tasks), return_exceptions=True)

    saved = rows["t-r3-exec"]
    assert saved["status"] == TaskStatusEnum.FAILED
    assert ws._active_task_ids == set()
    saved_meta = saved["metadata"]
    assert saved_meta["candidate_leads"] == initial_meta["candidate_leads"]
    assert saved_meta["worker_recovery"] == initial_meta["worker_recovery"]
    assert saved_meta["blocked_unknown_side_effect"] is True
    we = saved_meta["worker_execution"]
    assert we["first_started_at"] == "2027-01-02T00:01:00+00:00"
    assert len(we["events"]) == 3
    assert we["events"][0]["attempt_id"] == "att-prev"
    assert we["events"][1]["stage"] == "claimed_processing"
    assert we["events"][2]["stage"] == "executing_agent"
    assert we["events"][2]["status"] == "failed"
    assert we["events"][1]["attempt_id"] == we["events"][2]["attempt_id"] == we["last_attempt_id"]


@pytest.mark.asyncio
async def test_case_w_real_list_tasks_zombie_recovery_hydrates_candidate_leads_and_recovery_history() -> None:
    """Zombie recovery via real list_tasks (no metadata) hydrates candidate_leads & worker_recovery via get_task."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store)
    ck = build_candidate_key(0, "lead-z", "晨間科技")
    claim_daily_candidate(sb, task_id="t-z-real", candidate_key=ck, candidate_index=0, lead_id="lead-z", company_name="晨間科技")
    rows = {
        "t-z-real": {
            "id": "t-z-real",
            "project_id": "proj-1",
            "title": "Generic Title",
            "description": "desc",
            "status": TaskStatusEnum.PROCESSING.value,
            "assignee": "User",
            "assignee_id": None,
            "task_order": 0,
            "feature": None,
            "priority": "medium",
            "created_at": "2027-01-02T00:00:00+00:00",
            "updated_at": "2027-01-02T00:11:50+00:00",
            "archived": False,
            "retry_count": 1,
            "metadata": {
                "candidate_leads": [{"lead_id": "lead-z", "company_name": "晨間科技", "description": "需求"}],
                "worker_recovery": {
                    "first_interrupted_at": "2027-01-02T00:05:00+00:00",
                    "first_action": "redispatched",
                    "total_recovery_events": 1,
                    "events": [{"action": "redispatched", "attempt": 1}],
                },
            },
        }
    }
    real_ts = _make_inmemory_task_service(rows, receipt_sb=sb)
    with (
        patch("src.server.services.system.worker_service.task_service", real_ts),
        patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", AsyncMock()),
        patch(
            "src.server.services.settings_service.SettingsService.get_setting",
            side_effect=lambda k: {"WORKER_MAX_RETRIES": "3", "WORKER_POLL_INTERVAL": "5.0"}.get(k),
        ),
    ):
        await WorkerService()._recover_zombie_tasks()

    saved = rows["t-z-real"]
    assert saved["status"] == TaskStatusEnum.FAILED
    wr = saved["metadata"]["worker_recovery"]
    assert wr["first_interrupted_at"] == "2027-01-02T00:05:00+00:00"
    assert wr["total_recovery_events"] == 2 and len(wr["events"]) == 2
    assert wr["last_action"] == "blocked_unknown_side_effect"


@pytest.mark.asyncio
async def test_case_w_claim_update_denied_and_hydration_failure_refuse_agent_execution() -> None:
    """When update_task returns (False, {'error': 'denied'}) or get_task fails, Worker MUST NOT execute agent."""
    mock_run = AsyncMock()
    with (
        patch(
            "src.server.services.system.worker_service.task_service.list_tasks",
            AsyncMock(return_value=(True, {"tasks": [{"id": "t-deny", "assignee_id": "market-bot", "metadata": {}}]})),
        ),
        patch("src.server.services.system.worker_service.task_service.update_task", AsyncMock(return_value=(False, {"error": "denied"}))),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", mock_run),
        patch("src.server.services.settings_service.SettingsService.get_setting", side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0"}.get(k)),
    ):
        ws = WorkerService(max_concurrent_tasks=1)
        await ws._process_queued_tasks()
        await asyncio.sleep(0)

    mock_run.assert_not_awaited()
    assert ws._active_task_ids == set()
    assert ws._active_tasks == set()

    mock_update = AsyncMock()
    with (
        patch(
            "src.server.services.system.worker_service.task_service.list_tasks",
            AsyncMock(return_value=(True, {"tasks": [{"id": "t-hyd-fail", "assignee_id": "market-bot"}]})),
        ),
        patch("src.server.services.system.worker_service.task_service.get_task", AsyncMock(return_value=(False, {"error": "db_denied"}))),
        patch("src.server.services.system.worker_service.task_service.update_task", mock_update),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", mock_run),
        patch("src.server.services.settings_service.SettingsService.get_setting", side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0"}.get(k)),
    ):
        ws2 = WorkerService(max_concurrent_tasks=1)
        await ws2._process_queued_tasks()

    mock_update.assert_not_awaited()
    mock_run.assert_not_awaited()
    assert ws2._active_task_ids == set()


@pytest.mark.asyncio
async def test_case_w_semaphore_cancel_and_rate_limit_failure_release_active_id_and_mark_failed() -> None:
    """Cancellation during semaphore wait & failure during rate limiter persist diagnostics with same attempt_id and release active id."""
    updates_rl: list[dict] = []
    mock_run_rl = AsyncMock()
    with (
        patch(
            "src.server.services.system.worker_service.task_service.list_tasks",
            AsyncMock(return_value=(True, {"tasks": [{"id": "t-rl", "assignee_id": "market-bot", "metadata": {}}]})),
        ),
        patch("src.server.services.system.worker_service.task_service.update_task", AsyncMock(side_effect=lambda tid, d: updates_rl.append(d) or (True, {}))),
        patch("src.server.services.system.worker_service.global_throttler.wait_for_capacity", AsyncMock(side_effect=RuntimeError("throttle_down"))),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", mock_run_rl),
        patch(
            "src.server.services.settings_service.SettingsService.get_setting",
            side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0", "WORKER_RATE_LIMIT_TIER": "lite"}.get(k),
        ),
    ):
        ws = WorkerService(max_concurrent_tasks=1)
        await ws._process_queued_tasks()
        await asyncio.gather(*list(ws._active_tasks), return_exceptions=True)

    mock_run_rl.assert_not_awaited()
    assert ws._active_task_ids == set()
    assert len(updates_rl) == 2
    assert updates_rl[1]["status"] == TaskStatusEnum.FAILED
    we_rl = updates_rl[1]["metadata"]["worker_execution"]
    assert we_rl["last_stage"] == "rate_limit_wait" and we_rl["last_error_type"] == "RuntimeError"
    assert updates_rl[0]["metadata"]["worker_execution"]["last_attempt_id"] == we_rl["last_attempt_id"]
    assert len(we_rl["events"]) == 2

    updates_sem: list[dict] = []
    mock_run_sem = AsyncMock()
    with (
        patch(
            "src.server.services.system.worker_service.task_service.list_tasks",
            AsyncMock(return_value=(True, {"tasks": [{"id": "t-sem", "assignee_id": "market-bot", "metadata": {}}]})),
        ),
        patch("src.server.services.system.worker_service.task_service.update_task", AsyncMock(side_effect=lambda tid, d: updates_sem.append(d) or (True, {}))),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", mock_run_sem),
        patch(
            "src.server.services.settings_service.SettingsService.get_setting",
            side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0", "WORKER_RATE_LIMIT_TIER": "lite"}.get(k),
        ),
    ):
        ws_sem = WorkerService(max_concurrent_tasks=1)
        await ws_sem._semaphore.acquire()
        await ws_sem._process_queued_tasks()
        await asyncio.sleep(0)
        assert "t-sem" in ws_sem._active_task_ids
        await ws_sem.stop()
        ws_sem._semaphore.release()

    mock_run_sem.assert_not_awaited()
    assert ws_sem._active_task_ids == set()
    assert len(updates_sem) == 2
    assert updates_sem[1]["status"] == TaskStatusEnum.FAILED
    we_sem = updates_sem[1]["metadata"]["worker_execution"]
    assert we_sem["last_stage"] == "semaphore_wait" and we_sem["last_status"] == "cancelled"
    assert updates_sem[0]["metadata"]["worker_execution"]["last_attempt_id"] == we_sem["last_attempt_id"]
    assert len(we_sem["events"]) == 2
