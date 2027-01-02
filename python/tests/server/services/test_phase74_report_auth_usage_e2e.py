"""Phase 7.4 targeted tests for Items 3, 7, 8, and 9 (auth, runner, token usage, audio/dedup, D/W/M E2E)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.agents.workflow.engine import WorkflowEngine
from src.agents.workflow.engine_beta_graph import BetaState, beta_graph
from src.agents.workflow.state import SharedState
from src.agents.workflow.utils import _accumulate_usage, _run_agent_with_retry, flush_usage_events
from src.server.config.model_ssot import get_model_path
from src.server.services.agent_workflow_runner import handle_workflow_success, run_workflow_engine_task
from src.server.services.projects.task_service import TaskService
from src.server.services.report_guardrail import evaluate_fact_consistency_judge, rewrite_summary_once
from src.server.services.report_service import ReportService
from src.server.services.shared_constants import AgentNames, AgentUUIDs, TaskFeatureEnum
from src.server.services.token_usage_service import ReceiptUsageTracker, TokenUsageService, receipt_usage_scope


# --- Item 3: save_agent_output_logic assignee_id authorization & agent_workflow_runner checks ---
@pytest.mark.asyncio
async def test_item3_save_agent_output_authorizes_strictly_by_assignee_id() -> None:
    svc = TaskService(supabase_client=MagicMock())
    svc.update_task = AsyncMock(return_value=(True, {"task": {"id": "t-1"}}))

    # 1. Same display name, DIFFERENT assignee_id -> REJECTED
    svc.get_task = AsyncMock(return_value=(True, {"task": {
        "id": "t-1", "assignee": AgentNames.SUPERVISOR, "assignee_id": "other-uuid-9999", "attachments": []
    }}))
    ok1, res1 = await svc.save_agent_output("t-1", {"content": "x"}, AgentUUIDs.SUPERVISOR)
    assert ok1 is False and "not authorized" in res1["error"]
    svc.update_task.assert_not_awaited()

    # 2. Missing assignee_id (even if display name matches caller string) -> REJECTED
    svc.get_task = AsyncMock(return_value=(True, {"task": {
        "id": "t-1", "assignee": AgentUUIDs.SUPERVISOR, "assignee_id": None, "attachments": []
    }}))
    ok2, _ = await svc.save_agent_output("t-1", {"content": "x"}, AgentUUIDs.SUPERVISOR)
    assert ok2 is False
    svc.update_task.assert_not_awaited()

    # 3. Display name passed as agent_id when assignee_id is UUID -> REJECTED
    svc.get_task = AsyncMock(return_value=(True, {"task": {
        "id": "t-1", "assignee": AgentNames.SUPERVISOR, "assignee_id": AgentUUIDs.SUPERVISOR, "attachments": []
    }}))
    ok3, _ = await svc.save_agent_output("t-1", {"content": "x"}, AgentNames.SUPERVISOR)
    assert ok3 is False
    svc.update_task.assert_not_awaited()

    # 4. Exact assignee_id UUID match -> AUTHORIZED
    ok4, _ = await svc.save_agent_output("t-1", {"content": "ok"}, AgentUUIDs.SUPERVISOR)
    assert ok4 is True
    svc.update_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_item3_workflow_runner_both_entries_abort_on_save_failure_and_delay_xp() -> None:
    task_data = {
        "id": "t-daily", "title": "[Daily] Executive Summary",
        "description": "raw context", "feature": TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY,
    }

    # 1. Remote HTTP entry: save_agent_output returns False -> raises, NO in-process fallback, NO done, NO XP, NO Telegram
    mock_ts = AsyncMock()
    mock_ts.save_agent_output.return_value = (False, {"error": "unauthorized"})
    mock_xp = AsyncMock()
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"success": True, "result": "daily body", "metadata": {"messages": [], "step_count": 1}}
    resp.raise_for_status = MagicMock()

    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts),
        patch("httpx.AsyncClient.post", AsyncMock(return_value=resp)),
        patch("src.agents.workflow.engine.WorkflowEngine.run_workflow", new_callable=AsyncMock) as mock_inproc,
        patch("src.server.services.report_service.report_service.send_summary_telegram", new_callable=AsyncMock) as mock_tg,
        pytest.raises(RuntimeError, match="Failed to save agent output"),
    ):
        await run_workflow_engine_task(task_id="t-daily", task_data=task_data, agent_id=AgentUUIDs.SUPERVISOR, award_xp_fn=mock_xp)
    mock_inproc.assert_not_awaited()
    mock_ts.update_task.assert_not_awaited()
    mock_xp.assert_not_awaited()
    mock_tg.assert_not_awaited()

    # 2. In-process fallback entry: save_agent_output returns False -> raises, NO fallback Telegram, NO XP, NO done
    mock_ts2 = AsyncMock()
    mock_ts2.save_agent_output.return_value = (False, {"error": "unauthorized"})
    mock_xp2 = AsyncMock()
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts2),
        patch("httpx.AsyncClient.post", AsyncMock(side_effect=httpx.ConnectError("down"))),
        patch(
            "src.agents.workflow.engine.WorkflowEngine.run_workflow",
            AsyncMock(return_value={"success": True, "final_result": "inproc body", "messages": [], "step_count": 2}),
        ),
        patch("src.server.services.report_service.report_service.send_summary_telegram", new_callable=AsyncMock) as mock_tg2,
        pytest.raises(RuntimeError, match="Failed to save agent output"),
    ):
        await run_workflow_engine_task(task_id="t-daily", task_data=task_data, agent_id=AgentUUIDs.SUPERVISOR, award_xp_fn=mock_xp2)
    mock_ts2.update_task.assert_not_awaited()
    mock_xp2.assert_not_awaited()
    mock_tg2.assert_not_awaited()

    # 3. Non-report task regression: save_ok + update_ok -> XP awarded AFTER update_task + notifies gateway
    order: list[str] = []
    mock_ts3 = AsyncMock()
    mock_ts3.save_agent_output.side_effect = lambda *a, **k: (order.append("save") or (True, {}))
    mock_ts3.update_task.side_effect = lambda *a, **k: (order.append("update") or (True, {}))
    mock_xp3 = AsyncMock(side_effect=lambda *a, **k: order.append("xp"))
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts3),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.notify_task_completion", new_callable=AsyncMock) as mock_gw,
    ):
        await handle_workflow_success(
            task_id="t-gen", agent_id=AgentUUIDs.DEV_BOT, task_type=TaskFeatureEnum.GENERAL.value,
            task_title="General Task", task_data={"id": "t-gen"}, final_result="done",
            messages=[], step_count=1, award_xp_fn=mock_xp3,
        )
    assert order == ["save", "update", "xp"]
    mock_gw.assert_awaited_once()


# --- Item 7: Per-call token usage, retry fallback model, missing receipt/pricing, dedup, zero server-only leaks ---
@pytest.mark.asyncio
async def test_item7_multistage_retry_missing_pricing_and_no_duplicate_usage() -> None:
    logged_payloads: list[dict] = []
    mock_sb = MagicMock()

    def _capture_insert(payload: dict) -> MagicMock:
        logged_payloads.append(dict(payload))
        q = MagicMock()
        q.execute.return_value = MagicMock(data=[payload])
        return q

    mock_sb.table.return_value.insert.side_effect = _capture_insert

    tracker = ReceiptUsageTracker()
    with (
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=mock_sb),
        receipt_usage_scope(run_id="run-w-1", batch_id=None, tracker=tracker),
    ):
        # 1. Multi-stage beta_graph: map + reduce each report ONCE with period+stage & run_id; re-flush does NOT duplicate
        state = BetaState(
            shared=SharedState(messages=[{"role": "user", "content": "ctx"}], report_period="weekly", conversation_id="run-w-1"),
            worker_targets=["sales"],
            report_period="weekly", run_id="run-w-1",
            usage_reporter=lambda ev: TokenUsageService.log_usage(
                request_id=ev["request_id"], model=ev["model"], provider="google",
                input_tokens=ev["input_tokens"], output_tokens=ev["output_tokens"],
                context_type=ev["context_type"], run_id=ev["run_id"],
            ),
        )
        fake_res = SimpleNamespace(output="insight", usage=lambda: SimpleNamespace(request_tokens=100, response_tokens=20))
        with (
            patch("src.agents.workflow.engine_beta_graph.Agent"),
            patch("src.agents.workflow.engine_beta_graph._run_agent_with_retry", AsyncMock(return_value=fake_res)),
        ):
            await beta_graph.run(deps=None, state=state)
            # Re-flushing MUST NOT re-report or log cumulative sum
            extra = await flush_usage_events(state.shared, reporter=state.usage_reporter)
            assert extra == 0

        # 2. Guardrail judge & rewrite each log ONCE under run-w-1 with period+stage
        judge_resp = SimpleNamespace(
            text='{"grounding": 5, "consistency": 5, "clarity": 5, "weaknesses": []}',
            model_version="gemini-3.5-flash-lite",
            usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=30),
        )
        rw_resp = SimpleNamespace(
            text="rewritten report",
            model_version="gemini-3.5-flash-lite",
            usage_metadata=SimpleNamespace(prompt_token_count=300, candidates_token_count=80),
        )
        with patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[judge_resp, rw_resp])):
            await evaluate_fact_consistency_judge("draft", "x" * 60, label="ReportService.weekly_quality_rewrite.fact_judge", run_id="run-w-1")
            await rewrite_summary_once(
                sys_prompt_key="MAP_REDUCE_SUPERVISOR_PROMPT", context_text="ctx", draft="draft",
                min_score=95, score=70, reasons=["gap"], label="ReportService.weekly_quality_rewrite", run_id="run-w-1",
            )

        # 3. Duplicate request_id is ignored
        dup_id = logged_payloads[0]["request_id"]
        before_cnt = len(logged_payloads)
        await TokenUsageService.log_usage(
            request_id=dup_id, model="gemini-3.5-flash-lite", provider="google",
            input_tokens=100, output_tokens=20, context_type="report_weekly_map_sales", run_id="run-w-1",
        )
        assert len(logged_payloads) == before_cnt

    ctx_types = [p["context_type"] for p in logged_payloads]
    assert ctx_types == ["report_weekly_map_sales", "report_weekly_reduce", "report_weekly_fact_judge", "report_weekly_rewrite"]
    assert all(p.get("run_id") == "run-w-1" for p in logged_payloads)
    assert tracker.summary()["usage_confirmed"] is True
    assert tracker.summary()["cost_status"] == "confirmed"
    assert tracker.summary()["cost_usd"] is not None and tracker.summary()["cost_usd"] > 0

    # 4. Missing pricing & missing receipt MUST mark cost unknown (None), never masquerade as 0
    tracker_unknown = ReceiptUsageTracker()
    with (
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=mock_sb),
        receipt_usage_scope(run_id="run-u-1", batch_id=None, tracker=tracker_unknown),
    ):
        await TokenUsageService.log_usage(
            request_id="req-unknown-price", model="unpriced-custom-model", provider="google",
            input_tokens=500, output_tokens=100, context_type="report_monthly_reduce", run_id="run-u-1",
        )
    s_unk = tracker_unknown.summary()
    assert s_unk["usage_confirmed"] is False
    assert s_unk["cost_status"] == "unknown"
    assert s_unk["cost_usd"] is None

    # 5. Missing usage receipt in _accumulate_usage marks unconfirmed & retry fallback records actual model
    st_retry = SharedState(conversation_id="daily-1", task_type=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value)
    fake_agent = MagicMock()
    fallback_res = SimpleNamespace(output="ok", usage=lambda: SimpleNamespace(request_tokens=42, response_tokens=11))
    fake_agent.run = AsyncMock(side_effect=[RuntimeError("429 RESOURCE_EXHAUSTED")] * 6 + [fallback_res])
    with (
        patch("src.agents.workflow.utils.os.getenv", return_value=None),
        patch("pydantic_ai.providers.google.GoogleProvider", MagicMock()),
        patch("pydantic_ai.models.google.GoogleModel", MagicMock()),
        patch("asyncio.sleep", new_callable=AsyncMock),
    ):
        res = await _run_agent_with_retry(fake_agent, "hello", st_retry, "gemini-3.6-flash")
    ev = _accumulate_usage(st_retry, res, "gemini-3.6-flash", stage="summary")
    assert ev is not None and ev["model"] == "gemini-3.5-flash-lite" and ev["context_type"] == "report_daily_summary"
    assert _accumulate_usage(st_retry, SimpleNamespace(usage=lambda: None), "gemini-3.5-flash-lite", stage="devbot") is None
    assert any("missing_usage_receipt" in r for r in st_retry.usage_unconfirmed_reasons)


@pytest.mark.asyncio
async def test_item7_daily_engine_does_not_double_log_decisions_and_agents_has_no_server_only_imports() -> None:
    # Decisions API already logged -> state has input_tokens=50 but 0 unreported usage_events -> engine flushes 0 calls
    state = SharedState(input_tokens=50, output_tokens=0, model_used=get_model_path("DECISION_MODEL").replace("models/", ""), final_result="Workflow completed successfully.")
    with (
        patch("src.agents.workflow.engine.workflow_graph.run", AsyncMock(return_value=SimpleNamespace(state=state))),
        patch("src.agents.workflow.utils.report_agent_token_usage", new_callable=AsyncMock) as mock_report,
    ):
        res = await WorkflowEngine()._execute_graph(state)
    assert res["success"] is True
    mock_report.assert_not_awaited()

    # Static import isolation check (no server-only apscheduler or direct TokenUsageService import in src/agents/)
    agents_root = Path(__file__).resolve().parents[3] / "src" / "agents"
    for py_file in agents_root.rglob("*.py"):
        src_txt = py_file.read_text(encoding="utf-8")
        assert "import apscheduler" not in src_txt
        assert "token_usage_service" not in src_txt


# --- Items 8 & 9: Dedup before spending, skip Podcast on fail, D/W/M E2E pass & reject zero side effects ---
@pytest.mark.asyncio
async def test_item8_dedup_before_spending_and_skip_podcast_on_failed_gate() -> None:
    svc = ReportService(supabase_client=MagicMock())
    svc._find_existing_summary_task_id = MagicMock(return_value="existing-task-1")  # type: ignore[method-assign]
    svc.gather_report_context = AsyncMock()  # type: ignore[method-assign]

    with (
        patch("src.agents.workflow.engine_beta_graph.beta_graph.run", new_callable=AsyncMock) as mock_bg,
        patch("src.server.services.report_enrichment_service.report_enrichment_service.inject_nexus_oracle_insights", new_callable=AsyncMock) as mock_oracle,
        patch("src.server.services.report_enrichment_service.report_enrichment_service.attach_podcast_audio", new_callable=AsyncMock) as mock_pod,
        patch("src.server.services.projects.task_service.task_service.create_task", new_callable=AsyncMock) as mock_create,
    ):
        await svc.generate_daily_executive_summary()
        await svc.generate_weekly_executive_summary()
        await svc.generate_monthly_executive_summary()

    svc.gather_report_context.assert_not_awaited()
    mock_oracle.assert_not_awaited()
    mock_bg.assert_not_awaited()
    mock_pod.assert_not_awaited()
    mock_create.assert_not_awaited()

    # Weekly gate FAILS -> preserves text, status='review', held_for_review=True, Podcast=0, Telegram=0
    svc2 = ReportService(supabase_client=MagicMock())
    svc2._find_existing_summary_task_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    svc2.gather_report_context = AsyncMock(return_value="Weekly context without cost")  # type: ignore[method-assign]
    mock_ts = AsyncMock()
    mock_ts.create_task.return_value = (True, {"task": {"id": "w-fail-1"}})
    mock_ts.update_task.return_value = (True, {})
    with (
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="proj-1"),
        patch("src.server.services.projects.task_service.task_service", mock_ts),
        patch("src.server.services.report_enrichment_service.report_enrichment_service.inject_nexus_oracle_insights", AsyncMock(side_effect=lambda c: c)),
        patch("src.server.services.report_enrichment_service.report_enrichment_service.attach_podcast_audio", new_callable=AsyncMock) as mock_pod2,
        patch("src.server.services.system.telegram_service.telegram_service.send_message", new_callable=AsyncMock) as mock_tg,
        patch("src.server.services.report_guardrail.rewrite_summary_once", AsyncMock(return_value=None)),
        patch("src.agents.workflow.engine_beta_graph.beta_graph.run", AsyncMock(return_value=SimpleNamespace(output="x"))),
    ):
        await svc2.generate_weekly_executive_summary()

    mock_pod2.assert_not_awaited()
    mock_tg.assert_not_awaited()
    assert mock_ts.create_task.await_args.kwargs["description"] == "x"
    upd_payload = mock_ts.update_task.await_args.args[1]
    assert upd_payload["status"] == "review"
    assert upd_payload["metadata"]["held_for_review"] is True
    assert upd_payload["metadata"]["quality_audit"]["passed"] is False


@pytest.mark.asyncio
async def test_item9_daily_e2e_pass_vs_reject_audio_telegram_xp_counts() -> None:
    task_data = {"id": "d-1", "title": "[Daily] Executive Summary", "description": "ctx", "feature": TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY}

    # 1. Daily REJECT (gate fail): status=review, held_for_review=True, XP=0, Telegram=0, Dual Voice=0
    mock_ts_fail = AsyncMock()
    mock_ts_fail.save_agent_output.return_value = (True, {})
    mock_ts_fail.update_task.return_value = (True, {})
    mock_xp_fail = AsyncMock()
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts_fail),
        patch("src.server.services.report_service.report_service.enforce_daily_quality_gate_with_audit", AsyncMock(return_value=("weak", False, {"final_score": 60, "passed": False}))),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", new_callable=AsyncMock) as mock_tg_f,
        patch("src.server.services.report_enrichment_service.report_enrichment_service.dispatch_dual_voice_briefings", new_callable=AsyncMock) as mock_voice_f,
    ):
        await handle_workflow_success(
            task_id="d-1", agent_id=AgentUUIDs.SUPERVISOR, task_type=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value,
            task_title=task_data["title"], task_data=task_data, final_result="weak",
            messages=[], step_count=1, award_xp_fn=mock_xp_fail,
        )
    assert mock_ts_fail.update_task.await_args.args[1]["status"] == "review"
    assert mock_ts_fail.update_task.await_args.args[1]["metadata"]["held_for_review"] is True
    mock_xp_fail.assert_not_awaited()
    mock_tg_f.assert_not_awaited()
    mock_voice_f.assert_not_awaited()

    # 2. Daily PASS: status=done, XP=1, Telegram=1, Dual Voice=1, Action Bar=1
    mock_ts_ok = AsyncMock()
    mock_ts_ok.save_agent_output.return_value = (True, {})
    mock_ts_ok.update_task.return_value = (True, {})
    mock_xp_ok = AsyncMock()
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts_ok),
        patch("src.server.services.report_service.report_service.enforce_daily_quality_gate_with_audit", AsyncMock(return_value=("strong daily", True, {"final_score": 95, "passed": True}))),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", AsyncMock(return_value=True)) as mock_tg_ok,
        patch("src.server.services.report_enrichment_service.report_enrichment_service.dispatch_dual_voice_briefings", AsyncMock(return_value=[])) as mock_voice_ok,
        patch("src.server.services.system.telegram_executive_card.dispatch_daily_action_bar", new_callable=AsyncMock) as mock_bar_ok,
    ):
        await handle_workflow_success(
            task_id="d-1", agent_id=AgentUUIDs.SUPERVISOR, task_type=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value,
            task_title=task_data["title"], task_data=task_data, final_result="strong daily",
            messages=[], step_count=1, award_xp_fn=mock_xp_ok,
        )
    assert mock_ts_ok.update_task.await_args.args[1]["status"] == "done"
    mock_xp_ok.assert_awaited_once()
    mock_tg_ok.assert_awaited_once()
    mock_voice_ok.assert_awaited_once()
    mock_bar_ok.assert_awaited_once()
