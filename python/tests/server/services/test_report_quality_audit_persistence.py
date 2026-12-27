"""Tests for Item A: report quality_audit persistence, centralized metadata merge, and update-failure guards."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.agent_workflow_runner import handle_workflow_success, run_workflow_engine_task
from src.server.services.projects.task_service import TaskService
from src.server.services.report_service import report_service
from src.server.services.shared_constants import AgentUUIDs, TaskFeatureEnum
from tests.fake_query import FakeSupabase, QueryChain, ScriptedQuery


def _real_task_svc(current_task: dict, update_ok: bool = True) -> TaskService:
    svc = TaskService(supabase_client=FakeSupabase())
    svc.create_task = AsyncMock(return_value=(True, {"task": current_task}))
    svc.get_task = AsyncMock(return_value=(True, {"task": current_task}))
    svc.save_agent_output = AsyncMock(return_value=(True, {}))
    if update_ok:
        svc.execute_query = ScriptedQuery({"archon_tasks": [(True, {"data": [current_task]})]})
    else:
        svc.execute_query = ScriptedQuery({"archon_tasks": [(False, {"error": "db write error"})]})
    return svc


def _extract_update(svc: TaskService) -> dict:
    q = svc.execute_query.calls[-1]
    assert isinstance(q, QueryChain)
    for op, payload in q.ops:
        if op == "update" and isinstance(payload, dict):
            return payload
    raise AssertionError("No update payload recorded")


@pytest.mark.asyncio
@patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", new_callable=AsyncMock)
@patch("src.server.services.report_service.report_service.enforce_daily_quality_gate_with_audit", new_callable=AsyncMock)
@patch("src.server.services.report_service.report_service.send_summary_telegram", new_callable=AsyncMock)
async def test_daily_persists_quality_audit_preserves_fresh_db_metadata_and_blocks_send_on_failure(
    mock_send_telegram: AsyncMock, mock_daily_gate: AsyncMock, mock_broadcast: AsyncMock
) -> None:
    # 1. Passed (done): stale task_data metadata MUST NOT overwrite fresh DB metadata; update_logic merges centrally
    svc_done = _real_task_svc({"id": "t-done", "status": "doing", "metadata": {"other_key": "fresh_in_db", "db_tag": "keep"}})
    audit_pass = {"final_score": 91, "min_score": 85, "passed": True, "reasons": []}
    mock_daily_gate.return_value = ("Gated Daily Pass", True, audit_pass)
    with patch("src.server.services.projects.task_service.task_service", svc_done):
        await handle_workflow_success(
            task_id="t-done",
            agent_id=AgentUUIDs.SUPERVISOR,
            task_type=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value,
            task_title="[Daily] Executive Summary",
            task_data={"id": "t-done", "description": "raw", "metadata": {"other_key": "stale_in_memory"}},
            final_result="raw daily",
            messages=[],
            step_count=1,
            award_xp_fn=AsyncMock(),
        )
    done_payload = _extract_update(svc_done)
    assert done_payload["status"] == "done"
    assert done_payload["description"] == "Gated Daily Pass"
    assert done_payload["metadata"]["other_key"] == "fresh_in_db"
    assert done_payload["metadata"]["db_tag"] == "keep"
    assert done_payload["metadata"]["quality_audit"] == audit_pass
    assert done_payload["metadata"]["held_for_review"] is False
    mock_send_telegram.assert_awaited_once()

    # 2. Failed gate (review): status='review', held_for_review=True, Telegram NOT sent
    mock_send_telegram.reset_mock()
    svc_rev = _real_task_svc({"id": "t-rev", "status": "doing", "metadata": {"existing": "v1"}})
    audit_fail = {"final_score": 68, "min_score": 85, "passed": False, "reasons": ["missing company"]}
    mock_daily_gate.return_value = ("Gated Daily Weak", False, audit_fail)
    with patch("src.server.services.projects.task_service.task_service", svc_rev):
        await handle_workflow_success(
            task_id="t-rev",
            agent_id=AgentUUIDs.SUPERVISOR,
            task_type=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value,
            task_title="[Daily] Executive Summary",
            task_data={"id": "t-rev", "description": "raw", "metadata": {"existing": "stale"}},
            final_result="weak daily",
            messages=[],
            step_count=1,
            award_xp_fn=AsyncMock(),
        )
    rev_payload = _extract_update(svc_rev)
    assert rev_payload["status"] == "review"
    assert rev_payload["metadata"]["existing"] == "v1"
    assert rev_payload["metadata"]["quality_audit"] == audit_fail
    assert rev_payload["metadata"]["held_for_review"] is True
    mock_send_telegram.assert_not_awaited()

    # 3. DB update failure via run_workflow_engine_task: raises and MUST NOT send Telegram (normal or fallback)
    mock_send_telegram.reset_mock()
    svc_err = _real_task_svc({"id": "t-err", "status": "doing", "metadata": {}}, update_ok=False)
    mock_daily_gate.return_value = ("Gated Daily Pass", True, audit_pass)
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"success": True, "result": "raw", "metadata": {"messages": [], "step_count": 1}}
    resp.raise_for_status = MagicMock()
    with (
        patch("src.server.services.projects.task_service.task_service", svc_err),
        patch("httpx.AsyncClient.post", AsyncMock(return_value=resp)),
        pytest.raises(RuntimeError, match="persist"),
    ):
        await run_workflow_engine_task(
            task_id="t-err",
            task_data={"id": "t-err", "title": "[Daily] Executive Summary", "description": "raw", "feature": TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY},
            agent_id=AgentUUIDs.SUPERVISOR,
            award_xp_fn=AsyncMock(),
        )
    mock_send_telegram.assert_not_awaited()


@pytest.mark.asyncio
@patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", new_callable=AsyncMock)
@patch("src.server.services.system.telegram_service.telegram_service.send_message", new_callable=AsyncMock)
async def test_weekly_monthly_persist_quality_audit_preserve_fresh_db_metadata_and_block_on_failure(
    mock_send_telegram: AsyncMock, mock_broadcast: AsyncMock
) -> None:
    sb_ok = MagicMock()
    sb_ok.table.return_value.select.return_value.eq.return_value.neq.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
    report_service.supabase_client = sb_ok

    # Weekly passed -> done + fresh DB metadata preserved (stale create_task snapshot does NOT clobber DB)
    svc_weekly = _real_task_svc({"id": "w-1", "status": "todo", "metadata": {"prior": "fresh_db"}})
    svc_weekly.create_task = AsyncMock(return_value=(True, {"task": {"id": "w-1", "metadata": {"prior": "stale_create"}}}))
    audit_pass = {"final_score": 96, "min_score": 95, "passed": True, "reasons": []}
    with (
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="proj-1"),
        patch("src.server.services.projects.task_service.task_service", svc_weekly),
    ):
        await report_service._create_summary_task_and_log(
            days=7, title_prefix="Weekly", task_desc="Weekly body",
            log_details={"type": "weekly_executive_summary"}, auto_complete=True, quality_audit=audit_pass,
        )
    w_payload = _extract_update(svc_weekly)
    assert w_payload["status"] == "done"
    assert w_payload["metadata"]["prior"] == "fresh_db"
    assert w_payload["metadata"]["quality_audit"] == audit_pass
    assert w_payload["metadata"]["held_for_review"] is False
    mock_send_telegram.assert_awaited_once()

    # Monthly held -> review + held_for_review=True + Telegram NOT sent
    mock_send_telegram.reset_mock()
    svc_monthly = _real_task_svc({"id": "m-1", "status": "todo", "metadata": {"prior": "m"}})
    audit_fail = {"final_score": 80, "min_score": 95, "passed": False, "reasons": ["jargon"]}
    with (
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="proj-1"),
        patch("src.server.services.projects.task_service.task_service", svc_monthly),
    ):
        await report_service._create_summary_task_and_log(
            days=30, title_prefix="Monthly", task_desc="Monthly body",
            log_details={"type": "monthly_executive_summary"}, auto_complete=False, quality_audit=audit_fail,
        )
    m_payload = _extract_update(svc_monthly)
    assert m_payload["status"] == "review"
    assert m_payload["metadata"]["prior"] == "m"
    assert m_payload["metadata"]["quality_audit"] == audit_fail
    assert m_payload["metadata"]["held_for_review"] is True
    mock_send_telegram.assert_not_awaited()

    # Update failure -> raises RuntimeError, no archon_logs INFO insert, no Telegram
    mock_send_telegram.reset_mock()
    sb_fail = MagicMock()
    sb_fail.table.return_value.select.return_value.eq.return_value.neq.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
    report_service.supabase_client = sb_fail
    svc_fail = _real_task_svc({"id": "w-err", "status": "todo", "metadata": {}}, update_ok=False)
    with (
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="proj-1"),
        patch("src.server.services.projects.task_service.task_service", svc_fail),
        pytest.raises(RuntimeError, match="Failed to update Weekly"),
    ):
        await report_service._create_summary_task_and_log(
            days=7, title_prefix="Weekly", task_desc="Weekly body",
            log_details={"type": "weekly_executive_summary"}, auto_complete=True, quality_audit=audit_pass,
        )
    mock_send_telegram.assert_not_awaited()
    sb_fail.table.return_value.insert.assert_not_called()
