"""Phase 7.4 hardening regression tests covering Review Items A, B, and C."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from src.agents.models import WorkflowRequest
from src.agents.routes.workflow import run_workflow as run_workflow_route
from src.agents.workflow.engine import WorkflowEngine
from src.agents.workflow.state import SharedState
from src.agents.workflow.utils import flush_usage_events
from src.server.api_routes.internal_api import TokenUsagePayload, log_token_usage
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.settings import BudgetConfig
from src.server.schemas.wbr_settings import WBRBenchmarkConfig
from src.server.services.agent_workflow_runner import run_workflow_engine_task
from src.server.services.report_context import _fetch_paginated_rows, fetch_leads_context, fetch_token_context
from src.server.services.report_facts import check_deterministic_fact_contradictions, report_mentions_listed_company
from src.server.services.report_service import ReportService
from src.server.services.shared_constants import AgentUUIDs, TaskFeatureEnum
from src.server.services.token_usage_service import ReceiptUsageTracker
from tests.fake_query import FakeSupabase, QueryChain


# --- Item A: Offline synthetic counterexamples, varied numbers, tables, impersonation, non-causal contrast ---
def test_item_a_facts_impersonation_tables_causality_and_varied_numbers() -> None:
    ctx = (
        "Active Qualified Leads Pool\n"
        "- (總公司)南山人壽保險股份有限公司 (Title) -> qualified\n"
        "- 玉山銀行_玉山商業銀行股份有限公司 (Title) -> qualified\n"
        "FACT_POOL_QUALIFIED: records=26, unique_companies=24, sample_shown=5\n"
        "FACT_WINDOW_QUALIFIED: records=24, unique_companies=22, prev_records=1\n"
        "FACT_CONTACTED_SCOPE: new_leads_created_in_window_status_only\n"
        "FACT_TIMELINE_ERROR: event=104 WAF 403|count=1|post_qualified=12|pre_companies=南山人壽保險股份有限公司;;玉山銀行"
    )
    assert report_mentions_listed_company("請聯絡南山人壽。", ctx) is True
    assert report_mentions_listed_company("請聯絡玉山銀行。", ctx) is True
    assert report_mentions_listed_company("請聯絡玉山銀行假冒公司。", ctx) is False
    assert report_mentions_listed_company("請聯絡無關科技。", ctx) is False

    bad_cases = [
        "Active Qualified Leads 庫存達 5 家",
        "高意向潛客庫存 (家) | 5 | 5 |",
        "本期初篩潛客累積達 24 家（WoW +2300%）",
        "| 初篩潛客 (家) | 24 | 2 | +2300% |",
        "因請求過頻遭 WAF 封鎖（HTTP 403）",
        "實際外聯數 1 家受限於爬蟲阻塞",
        "因 403 造成南山人壽無法入庫",
    ]
    for s in bad_cases:
        assert len(check_deterministic_fact_contradictions(s, ctx)) >= 1, f"Expected contradiction: {s}"

    good_cases = [
        "本週新增 24 筆，22 家。庫存 24 家，抽樣 5 家。",
        "曾出現 403，是否因請求過頻仍待確認。",
        "| 指標 | 實際值 | 標準值 |\n| 高意向潛客抽樣 (Top 5) | 5 | 5 |\n| 初篩潛客 (筆) | 24 | 2 |",
        "實際外聯數 1 筆（僅本期新增名單狀態）；另於 12/23 觀察到 1 次爬蟲 403 紀錄。",
    ]
    for s in good_cases:
        assert check_deterministic_fact_contradictions(s, ctx) == [], f"Should be legal: {s}"

    # Varied numbers (proving no hardcoded 5 / 24 / 2300%)
    ctx2 = (
        "FACT_POOL_QUALIFIED: records=18, unique_companies=16, sample_shown=3\n"
        "FACT_WINDOW_QUALIFIED: records=15, unique_companies=13, prev_records=3\n"
    )
    assert len(check_deterministic_fact_contradictions("待跟進潛客庫存達 3 家", ctx2)) >= 1
    assert len(check_deterministic_fact_contradictions("| 合格潛客 (家) | 15 | 2 | +400% |", ctx2)) >= 1
    assert check_deterministic_fact_contradictions("本週新增 15 筆（13 家），庫存 16 家，抽樣 3 家。", ctx2) == []


# --- Item B: Fail-fast pagination, first-page range + PK tie-break, missing company/cost unknowns, dedup fail-fast ---
def test_item_b_pagination_fail_fast_range_pk_order_and_missing_company_or_cost() -> None:
    # 1. _fetch_paginated_rows raises on DB error, malformed payload, or non-dict row (no silent empty/partial)
    repo_err = MagicMock(spec=BaseRepository)
    repo_err.supabase_client = FakeSupabase()
    repo_err.execute_query.side_effect = [(True, {"data": [{"id": "1"}, {"id": "2"}]}), (False, {"error": "timeout"})]
    with pytest.raises(RuntimeError, match="offset=2"):
        _fetch_paginated_rows(repo_err, lambda: repo_err.supabase_client.table("leads").select("id"), "leads", page_size=2)

    repo_bad = MagicMock(spec=BaseRepository)
    repo_bad.supabase_client = FakeSupabase()
    repo_bad.execute_query.return_value = (True, {"data": "not-a-list"})
    with pytest.raises(RuntimeError, match="malformed"):
        _fetch_paginated_rows(repo_bad, lambda: repo_bad.supabase_client.table("leads").select("id"), "leads", page_size=10)

    # 2. First page ALSO applies .range(0, step-1) and deterministic PK tie-break .order("id", desc=False)
    captured_queries: list[QueryChain] = []
    repo_ok = MagicMock(spec=BaseRepository)
    repo_ok.supabase_client = FakeSupabase()

    def _capture(q: QueryChain, _ctx: str, **_kw: object) -> tuple[bool, dict]:
        captured_queries.append(q)
        return True, {"data": []}

    repo_ok.execute_query.side_effect = _capture
    with patch("src.server.services.report_context.load_settings_model", side_effect=[WBRBenchmarkConfig(WBR_TOKEN_PAGE_SIZE=50), BlogQualityConfig()]):
        fetch_leads_context(repo_ok, (datetime.now(UTC) - timedelta(days=7)).isoformat(), days=7)

    assert ("range", (0, 49)) in captured_queries[0].ops
    assert ("order", ("id", {"desc": False})) in captured_queries[0].ops
    assert ("range", (0, 49)) in captured_queries[1].ops
    assert ("order", ("id", {"desc": False})) in captured_queries[1].ops

    # 3. Missing company_name MUST NOT become record count or 0 companies
    repo_missing_comp = MagicMock(spec=BaseRepository)
    repo_missing_comp.supabase_client = FakeSupabase()
    now_iso = datetime.now(UTC).isoformat()
    repo_missing_comp.execute_query.side_effect = [
        (True, {"data": [{"id": "1", "company_name": "", "job_title": "AI", "status": "qualified", "created_at": now_iso}]}),
        (True, {"data": []}),
        (True, {"data": [{"id": "1", "company_name": None, "job_title": "AI", "status": "qualified", "created_at": now_iso}]}),
        (True, {"data": []}),
    ]
    with patch("src.server.services.report_context.load_settings_model", side_effect=[WBRBenchmarkConfig(), BlogQualityConfig()]):
        leads_ctx = fetch_leads_context(repo_missing_comp, (datetime.now(UTC) - timedelta(days=7)).isoformat(), days=7)
    assert "未知家數" in leads_ctx
    assert "unique_companies=unknown" in leads_ctx
    assert "0 家不重複企業" not in leads_ctx

    # 4. Missing cost_usd MUST NOT become $0.00 or 達標
    repo_missing_cost = MagicMock(spec=BaseRepository)
    repo_missing_cost.supabase_client = FakeSupabase()
    repo_missing_cost.execute_query.side_effect = [
        (True, {"data": [{"id": "t1", "input_tokens": 500, "output_tokens": 100, "cost_usd": None, "context_type": "x"}]}),
        (True, {"data": [{"id": "t0", "input_tokens": 100, "output_tokens": 20, "cost_usd": 0.1}]}),
    ]
    with patch("src.server.services.report_context.load_settings_model", side_effect=[WBRBenchmarkConfig(), BudgetConfig()]):
        tok_ctx = fetch_token_context(repo_missing_cost, (datetime.now(UTC) - timedelta(days=7)).isoformat(), days=7)
    assert "Total Cost: 未知" in tok_ctx
    assert "達標" not in tok_ctx
    assert "WoW Cost Comparison: 未知" in tok_ctx


@pytest.mark.asyncio
async def test_item_b_dedup_query_failure_blocks_report_generation() -> None:
    svc = ReportService(supabase_client=MagicMock())
    svc.execute_query = MagicMock(return_value=(False, {"error": "supabase down"}))  # type: ignore[method-assign]
    svc.gather_report_context = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="Failed to check duplicate summary task"):
        await svc.generate_weekly_executive_summary()
    svc.gather_report_context.assert_not_awaited()


# --- Item C: internal_api receipt, flush timeout, workflow route metadata, Daily & W/M usage confirmation ---
@pytest.mark.asyncio
async def test_item_c_internal_api_receipt_db_fail_and_missing_pricing() -> None:
    req = MagicMock()
    req.client = SimpleNamespace(host="127.0.0.1")
    req.headers = {}

    # 1. DB persist failure inside TokenUsageService.log_usage -> HTTP 500 (NOT HTTP 200!)
    sb_fail = MagicMock()
    sb_fail.table.return_value.insert.return_value.execute.side_effect = RuntimeError("db insert refused")
    payload = TokenUsagePayload(model="gemini-3.5-flash-lite", provider="google", input_tokens=100, output_tokens=20, request_id="r-fail", run_id="run-1")
    with (
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_fail),
        pytest.raises(HTTPException) as exc_info,
    ):
        await log_token_usage(payload, req)
    assert exc_info.value.status_code == 500

    # 2. DB persist ok + missing pricing -> HTTP 200 with usage_confirmed=False, cost_status="unknown", cost_usd=None
    sb_ok = MagicMock()
    sb_ok.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"request_id": "r-unpriced"}])
    p_unpriced = TokenUsagePayload(model="unpriced-x", provider="google", input_tokens=100, output_tokens=20, request_id="r-unpriced", run_id="run-1")
    with patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_ok):
        res_unpriced = await log_token_usage(p_unpriced, req)
    assert res_unpriced.success is True
    assert res_unpriced.usage_confirmed is False
    assert res_unpriced.cost_status == "unknown"
    assert res_unpriced.cost_usd is None
    assert any("missing_pricing" in r for r in res_unpriced.unconfirmed_reasons)

    # 3. DB persist ok + known pricing -> confirmed receipt; flush_usage_events verifies receipt & does not re-send
    p_ok = TokenUsagePayload(model="gemini-3.5-flash-lite", provider="google", input_tokens=1000, output_tokens=500, request_id="r-ok", run_id="run-1")
    with patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_ok):
        res_ok = await log_token_usage(p_ok, req)
    assert res_ok.usage_confirmed is True and res_ok.cost_status == "confirmed" and res_ok.cost_usd and res_ok.cost_usd > 0

    st = SharedState(usage_events=[{
        "request_id": "r-unpriced", "model": "unpriced-x", "provider": "google",
        "input_tokens": 100, "output_tokens": 20, "context_type": "report_daily_summary", "run_id": "d-1", "reported": False,
    }])
    with patch("src.agents.workflow.utils.report_agent_token_usage", AsyncMock(return_value=res_unpriced.model_dump())) as mock_rep:
        assert await flush_usage_events(st) == 1
        assert await flush_usage_events(st) == 0  # persisted -> never double-sent
    mock_rep.assert_awaited_once()
    assert any("missing_pricing" in r for r in st.usage_unconfirmed_reasons)


@pytest.mark.asyncio
async def test_item_c_daily_timeout_route_propagation_and_empty_report_tracker() -> None:
    # 1. Engine 2s flush timeout marks usage_flush_timeout + usage_events_unreported
    st = SharedState(
        final_result="Workflow completed successfully.",
        usage_events=[{"request_id": "r-1", "model": "m", "input_tokens": 10, "output_tokens": 5, "context_type": "report_daily_summary", "reported": False}],
    )

    async def _slow_flush(*_a: object, **_k: object) -> int:
        await asyncio.sleep(5.0)
        return 0

    with (
        patch("src.agents.workflow.engine.workflow_graph.run", AsyncMock(return_value=SimpleNamespace(state=st))),
        patch("src.agents.workflow.utils.flush_usage_events", side_effect=_slow_flush),
        patch("asyncio.wait_for", side_effect=TimeoutError()),
    ):
        eng_res = await WorkflowEngine()._execute_graph(st)
    assert "usage_flush_timeout" in eng_res["usage_unconfirmed_reasons"]
    assert eng_res["reported_cost_usd"] is None

    # 2. Agents workflow route preserves usage_unconfirmed_reasons in AgentResponse.metadata
    with patch("src.agents.routes.workflow.WorkflowEngine.run_workflow", AsyncMock(return_value=eng_res)):
        api_resp = await run_workflow_route(WorkflowRequest(prompt="run", context={"task_type": "daily_executive_summary", "task_id": "d-1"}))
    assert "usage_flush_timeout" in api_resp.metadata["usage_unconfirmed_reasons"]

    # 3. Remote Daily runner persists unconfirmed usage_audit into archon_tasks.metadata
    mock_ts = AsyncMock()
    mock_ts.save_agent_output.return_value = (True, {})
    mock_ts.update_task.return_value = (True, {})
    resp = MagicMock(status_code=200)
    resp.json.return_value = api_resp.model_dump()
    resp.raise_for_status = MagicMock()
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts),
        patch("httpx.AsyncClient.post", AsyncMock(return_value=resp)),
        patch("src.server.services.report_service.report_service.enforce_daily_quality_gate_with_audit", AsyncMock(return_value=("ok", True, {"final_score": 90, "passed": True}))),
        patch("src.server.services.report_service.report_service.send_summary_telegram", AsyncMock(return_value=True)),
    ):
        await run_workflow_engine_task(
            task_id="d-1",
            task_data={"id": "d-1", "title": "[Daily] Executive Summary", "description": "ctx", "feature": TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY},
            agent_id=AgentUUIDs.SUPERVISOR,
            award_xp_fn=AsyncMock(),
        )
    usage_audit = mock_ts.update_task.await_args.args[1]["metadata"]["usage_audit"]
    assert usage_audit["usage_confirmed"] is False
    assert usage_audit["cost_status"] == "unknown"
    assert usage_audit["cost_usd"] is None
    assert "usage_flush_timeout" in usage_audit["unconfirmed_reasons"]

    # 4. In-process Daily with 0 usage records -> usage_confirmed=False, cost_status="unknown", cost_usd=None
    mock_ts_in = AsyncMock()
    mock_ts_in.save_agent_output.return_value = (True, {})
    mock_ts_in.update_task.return_value = (True, {})
    with (
        patch("src.server.services.projects.task_service.task_service", mock_ts_in),
        patch("httpx.AsyncClient.post", AsyncMock(side_effect=httpx.ConnectError("down"))),
        patch("src.agents.workflow.engine.WorkflowEngine.run_workflow", AsyncMock(return_value={"success": True, "final_result": "ok", "messages": [], "step_count": 1, "usage_unconfirmed_reasons": [], "usage_events_count": 0, "reported_usage_events": 0})),
        patch("src.server.services.report_service.report_service.enforce_daily_quality_gate_with_audit", AsyncMock(return_value=("ok", True, {"final_score": 90, "passed": True}))),
        patch("src.server.services.report_service.report_service.send_summary_telegram", AsyncMock(return_value=True)),
    ):
        await run_workflow_engine_task(
            task_id="d-2",
            task_data={"id": "d-2", "title": "[Daily] Executive Summary", "description": "ctx", "feature": TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY},
            agent_id=AgentUUIDs.SUPERVISOR,
            award_xp_fn=AsyncMock(),
        )
    in_usage = mock_ts_in.update_task.await_args.args[1]["metadata"]["usage_audit"]
    assert in_usage["usage_confirmed"] is False and in_usage["cost_usd"] is None

    # 5. W/M empty tracker MUST NOT be confirmed $0.00, while generic ReceiptUsageTracker().summary() preserves zero-call semantics
    generic_empty = ReceiptUsageTracker().summary()
    assert generic_empty["usage_confirmed"] is True and generic_empty["cost_usd"] == 0.0

    svc_w = ReportService(supabase_client=MagicMock())
    svc_w._find_existing_summary_task_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    svc_w.gather_report_context = AsyncMock(return_value="ctx")  # type: ignore[method-assign]
    mock_ts_w = AsyncMock()
    mock_ts_w.create_task.return_value = (True, {"task": {"id": "w-empty-u"}})
    mock_ts_w.update_task.return_value = (True, {})
    with (
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="p-1"),
        patch("src.server.services.projects.task_service.task_service", mock_ts_w),
        patch("src.server.services.report_enrichment_service.report_enrichment_service.inject_nexus_oracle_insights", AsyncMock(side_effect=lambda c: c)),
        patch("src.server.services.report_enrichment_service.report_enrichment_service.attach_podcast_audio", AsyncMock(side_effect=lambda t: t)),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", AsyncMock(return_value=True)),
        patch("src.agents.workflow.engine_beta_graph.beta_graph.run", AsyncMock(return_value=SimpleNamespace(output="ok"))),
        patch.object(svc_w, "_enforce_map_reduce_quality_gate", AsyncMock(return_value=("ok", True, {"final_score": 96, "passed": True}))),
    ):
        await svc_w.generate_weekly_executive_summary()
    w_usage = mock_ts_w.update_task.await_args.args[1]["metadata"]["usage_audit"]
    assert w_usage["usage_confirmed"] is False and w_usage["cost_status"] == "unknown" and w_usage["cost_usd"] is None
