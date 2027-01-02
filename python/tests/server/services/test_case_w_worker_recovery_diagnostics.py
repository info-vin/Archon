"""Case W isolated tests: Worker recovery tracking, stage diagnostics, and blocking unknown-interrupted redo."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from src.server.repositories.blog_daily_receipt_repository import build_candidate_key, claim_daily_candidate
from src.server.services.shared_constants import AgentUUIDs, TaskFeatureEnum, TaskStatusEnum
from src.server.services.system.worker_service import WorkerService
from tests.helpers.daily_blog_fakes import InMemoryDailyReceiptStore, make_daily_blog_supabase


@pytest.mark.asyncio
async def test_case_w_zombie_task_with_pending_receipt_blocked_from_redispatch_and_no_draft_leak() -> None:
    """HF restart zombie scan MUST block re-dispatch when pending/unknown receipt exists, preserve evidence, and never leak draft body."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store)
    ck = build_candidate_key(0, "lead-f8", "晨間科技")
    claim_daily_candidate(sb, task_id="f8c7b530", candidate_key=ck, candidate_index=0, lead_id="lead-f8", company_name="晨間科技")
    store.receipts[("f8c7b530", ck)]["draft_checkpoint"] = {"title": "機密標題", "content": "SECRET_WORKER_LEAK_BODY_555"}
    store.receipts[("f8c7b530", ck)]["checkpoint_stage"] = "llm_draft"

    zombie_task = {
        "id": "f8c7b530",
        "title": "Daily Market Intelligence (2027-01-02)",
        "feature": TaskFeatureEnum.CONTENT_MARKETING.value,
        "assignee_id": AgentUUIDs.MARKET_BOT,
        "status": TaskStatusEnum.PROCESSING.value,
        "retry_count": 0,
        "description": "Original prompt",
        "updated_at": "2027-01-02T00:11:50+00:00",
        "metadata": {"candidate_leads": [{"lead_id": "lead-f8", "company_name": "晨間科技", "description": "需求"}]},
    }
    mock_update = AsyncMock(return_value=(True, {}))
    with (
        patch("src.server.services.system.worker_service.task_service") as mock_ts,
        patch("src.server.services.settings_service.SettingsService") as mock_settings,
    ):
        mock_ts.supabase_client = sb
        mock_ts.list_tasks = AsyncMock(side_effect=[(True, {"tasks": [zombie_task]}), (True, {"tasks": []})])
        mock_ts.update_task = mock_update
        mock_settings.return_value.get_setting.side_effect = lambda k: {"WORKER_MAX_RETRIES": "3", "WORKER_POLL_INTERVAL": "5.0"}.get(k)

        worker = WorkerService()
        await worker._recover_zombie_tasks()

    mock_update.assert_awaited_once()
    tid, payload = mock_update.call_args.args
    assert tid == "f8c7b530"
    assert payload["status"] == TaskStatusEnum.FAILED  # MUST NOT re-dispatch!
    assert "retry_count" not in payload
    meta = payload["metadata"]
    assert meta["blocked_unknown_side_effect"] is True
    assert meta["outcome"] == "blocked_unknown_side_effect"
    wr = meta["worker_recovery"]
    assert wr["first_interrupted_at"] == "2027-01-02T00:11:50+00:00"
    assert wr["last_action"] == "blocked_unknown_side_effect"
    assert wr["events"][0]["receipt_summaries"][0]["checkpoint_stage"] == "llm_draft"
    assert wr["events"][0]["receipt_summaries"][0]["has_draft_checkpoint"] is True
    # Draft full text MUST NEVER leak into task payload!
    assert "SECRET_WORKER_LEAK_BODY_555" not in json.dumps(payload, ensure_ascii=False)


@pytest.mark.asyncio
async def test_case_w_zombie_guarded_task_fails_closed_when_receipt_store_unavailable() -> None:
    """If blog_daily_candidate_receipts cannot be read during zombie recovery, guarded task MUST block re-dispatch."""
    sb = make_daily_blog_supabase(store=InMemoryDailyReceiptStore(fail_on_read=RuntimeError("db down")))
    zombie_task = {
        "id": "t-store-down",
        "title": "Daily Market Intelligence (2027-01-02)",
        "feature": TaskFeatureEnum.CONTENT_MARKETING.value,
        "assignee_id": AgentUUIDs.MARKET_BOT,
        "status": TaskStatusEnum.PROCESSING.value,
        "retry_count": 0,
        "description": "Original",
        "metadata": {},
    }
    mock_update = AsyncMock(return_value=(True, {}))
    with (
        patch("src.server.services.system.worker_service.task_service") as mock_ts,
        patch("src.server.services.settings_service.SettingsService") as mock_settings,
    ):
        mock_ts.supabase_client = sb
        mock_ts.list_tasks = AsyncMock(side_effect=[(True, {"tasks": [zombie_task]}), (True, {"tasks": []})])
        mock_ts.update_task = mock_update
        mock_settings.return_value.get_setting.side_effect = lambda k: {"WORKER_MAX_RETRIES": "3", "WORKER_POLL_INTERVAL": "5.0"}.get(k)

        await WorkerService()._recover_zombie_tasks()

    _, payload = mock_update.call_args.args
    assert payload["status"] == TaskStatusEnum.FAILED
    assert "receipt_store_unavailable" in payload["metadata"]["worker_recovery"]["blocked_reason"]


@pytest.mark.asyncio
async def test_case_w_preserves_first_and_redispatch_recovery_history_and_tracks_execution_cancel() -> None:
    """Normal zombie recovery preserves first_interrupted_at across attempts; cancellation records redacted stage diagnostics."""
    existing_meta = {
        "worker_recovery": {
            "first_interrupted_at": "2027-01-02T00:00:00+00:00",
            "first_action": "redispatched",
            "total_recovery_events": 1,
            "events": [{"action": "redispatched", "attempt": 1}],
        }
    }
    task = {"id": "t-generic", "retry_count": 1, "status": "processing", "description": "desc", "metadata": existing_meta}
    mock_update = AsyncMock(return_value=(True, {}))
    with (
        patch("src.server.services.system.worker_service.task_service") as mock_ts,
        patch("src.server.services.settings_service.SettingsService") as mock_settings,
    ):
        mock_ts.list_tasks = AsyncMock(side_effect=[(True, {"tasks": [task]}), (True, {"tasks": []})])
        mock_ts.update_task = mock_update
        mock_settings.return_value.get_setting.side_effect = lambda k: {"WORKER_MAX_RETRIES": "3", "WORKER_POLL_INTERVAL": "5.0"}.get(k)

        await WorkerService()._recover_zombie_tasks()

    _, payload = mock_update.call_args.args
    assert payload["status"] == TaskStatusEnum.DISPATCHED and payload["retry_count"] == 2
    wr = payload["metadata"]["worker_recovery"]
    assert wr["first_interrupted_at"] == "2027-01-02T00:00:00+00:00"
    assert wr["total_recovery_events"] == 2 and len(wr["events"]) == 2

    # Execution cancellation stage tracking
    started = asyncio.Event()

    async def _hang(*_a: object, **_kw: object) -> None:
        started.set()
        await asyncio.Event().wait()

    updates: list[dict] = []
    with (
        patch("src.server.services.system.worker_service.task_service.list_tasks", AsyncMock(return_value=(True, {"tasks": [{"id": "t-exec", "assignee_id": "market-bot", "metadata": {}}]}))),
        patch("src.server.services.system.worker_service.task_service.update_task", AsyncMock(side_effect=lambda tid, d: updates.append(d) or (True, {}))),
        patch("src.server.services.system.worker_service.global_throttler.wait_for_capacity", AsyncMock()),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", side_effect=_hang),
        patch("src.server.services.settings_service.SettingsService.get_setting", side_effect=lambda k: {"WORKER_POLL_INTERVAL": "5.0", "WORKER_RATE_LIMIT_TIER": "lite"}.get(k)),
    ):
        ws = WorkerService(max_concurrent_tasks=1)
        await ws._process_queued_tasks()
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await ws.stop()

    assert len(updates) == 2
    assert updates[0]["metadata"]["worker_execution"]["last_stage"] == "claimed_processing"
    assert updates[1]["metadata"]["worker_execution"]["last_status"] == "cancelled"
    assert updates[1]["metadata"]["worker_execution"]["last_error_type"] == "CancelledError"
    assert updates[0]["metadata"]["worker_execution"]["last_attempt_id"] == updates[1]["metadata"]["worker_execution"]["last_attempt_id"]
    assert len(updates[1]["metadata"]["worker_execution"]["events"]) == 2
    assert ws._active_task_ids == set()
