"""Phase 7.4 targeted tests for Items 1, 2, 4-5, and 6 (gates, W/M prompts, counts/aliases, causality)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agents.workflow.engine_beta_graph import BetaState, beta_graph
from src.agents.workflow.state import SharedState
from src.agents.workflow.utils import _build_pruned_history
from src.server.prompts import ALL_PROMPTS
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.settings import BudgetConfig
from src.server.schemas.wbr_settings import DailyReportConfig, WBRBenchmarkConfig
from src.server.services.prompt_service import PromptService
from src.server.services.report_context import fetch_leads_context
from src.server.services.report_facts import (
    build_timeline_causality_section,
    check_deterministic_fact_contradictions,
    extract_company_aliases,
    report_mentions_listed_company,
)
from src.server.services.report_guardrail import (
    enforce_map_reduce_report_gate,
    run_two_layer_report_gate,
    score_daily_report,
    score_wbr_report,
)
from src.server.services.report_service import ReportService
from src.server.services.shared_constants import PromptNameEnum


# --- Item 1: No Top Cost Drivers bypass, invalid type fails, L1->L2 order, Keep-Better, audit matches selected ---
@pytest.mark.asyncio
async def test_item1_map_reduce_gate_blocks_stub_without_cost_drivers_and_rejects_invalid_type() -> None:
    sb = MagicMock()
    no_cost_ctx = "Active Qualified Leads Pool:\n- (總公司)南山人壽保險股份有限公司 (AI) -> qualified"

    for period in ("Weekly", "Monthly"):
        with (
            patch("src.server.services.report_guardrail.evaluate_fact_consistency_judge", new_callable=AsyncMock) as mock_l2,
        ):
            out, passed, audit = await enforce_map_reduce_report_gate(
                supabase_client=sb,
                title_prefix=period,
                output_str="x",
                context_md=no_cost_ctx,
                rewrite_fn=AsyncMock(return_value=None),
            )
        assert out == "x"
        assert passed is False
        assert audit is not None
        assert audit["passed"] is False
        assert audit["final_score"] < 95
        assert audit["layer2_used"] is False
        assert audit["selected_layer2_used"] is False
        mock_l2.assert_not_awaited()

    with pytest.raises(ValueError, match="Unsupported map-reduce report type"):
        await enforce_map_reduce_report_gate(
            supabase_client=sb,
            title_prefix="Quarterly",
            output_str="x",
            context_md=no_cost_ctx,
            rewrite_fn=AsyncMock(),
        )


@pytest.mark.asyncio
async def test_item1_audit_matches_selected_text_and_respects_rewrite_cap() -> None:
    rewrite_calls: list[str] = []

    async def _rw(draft: str, score: int, reasons: list[str]) -> str:
        rewrite_calls.append(draft)
        return "REWRITE_WORSE"

    def _l1(txt: str) -> tuple[int, list[str]]:
        if txt == "INITIAL_75":
            return 75, ["missing driver"]
        return 96, []

    with patch(
        "src.server.services.report_guardrail.evaluate_fact_consistency_judge",
        new_callable=AsyncMock,
        return_value=(50, ["fabricated causality"]),
    ):
        best, passed, audit = await run_two_layer_report_gate(
            content="INITIAL_75",
            context_text="Real context data for testing",
            l1_score_fn=_l1,
            rewrite_fn=_rw,
            min_score=95,
            max_rewrite_attempts=2,
            label="unit_keep_better",
        )

    assert len(rewrite_calls) == 2
    assert best == "INITIAL_75"
    assert passed is False
    assert audit["final_score"] == 75
    assert audit["reasons"] == ["missing driver"]
    assert audit["kept_rewrite"] is False
    assert audit["selected_layer2_used"] is False


# --- Item 2: W/M separate reducer/rewrite prompts, DB custom key preserved, pruning, empty data, Monthly inputs ---
@pytest.mark.asyncio
async def test_item2_prompt_seeding_preserves_custom_weekly_key_and_separates_monthly() -> None:
    PromptService._reset_for_testing()
    mock_sb = MagicMock()
    custom_weekly = "CUSTOM_DB_WEEKLY_PROMPT_DO_NOT_OVERWRITE"
    mock_sb.table().select.return_value.execute.return_value = MagicMock(
        data=[{"prompt_name": PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT.value, "prompt": custom_weekly}]
    )
    mock_sb.table().upsert.return_value.execute.return_value = MagicMock(data=[])

    svc = PromptService(supabase_client=mock_sb)
    await svc.load_prompts()

    assert svc.get_prompt(PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT.value) == custom_weekly
    monthly_p = svc.get_prompt(PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT.value)
    assert monthly_p == ALL_PROMPTS["MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT"]
    assert "350" in monthly_p
    assert "450-650" not in monthly_p
    assert "Top Cost Drivers" not in monthly_p
    assert "實際值 | 標準值 | WoW | 狀態" not in monthly_p
    assert "未知" in monthly_p

    # Verify upsert seeded missing Monthly key without overwriting custom Weekly key
    upsert_rows = mock_sb.table().upsert.call_args[0][0]
    upserted_names = {r["prompt_name"] for r in upsert_rows}
    assert PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT.value in upserted_names
    assert PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT.value not in upserted_names


@pytest.mark.asyncio
async def test_item2_beta_graph_passes_actual_prompt_prunes_history_and_handles_empty_data() -> None:
    # 1. History pruning keeps [0] + last (max_messages - 1)
    msgs = [{"role": "user", "content": f"msg-{i}"} for i in range(10)]
    pruned = _build_pruned_history(msgs, max_messages=4)
    assert "msg-0" in pruned
    assert "msg-7" in pruned and "msg-9" in pruned
    assert "msg-2" not in pruned

    # 2. Verify actual reducer prompt passed into Agent for Monthly vs Weekly + empty data worker prompt
    captured_sys_prompts: list[str] = []
    captured_worker_prompts: list[str] = []

    class _FakeAgent:
        def __init__(self, *, model: str, system_prompt: str) -> None:
            captured_sys_prompts.append(system_prompt)

    fake_res = SimpleNamespace(
        output="ok",
        usage=lambda: SimpleNamespace(request_tokens=10, response_tokens=5),
    )

    async def _fake_run(agent: object, prompt: str, ctx_state: SharedState, model_name: str, deps: object = None) -> object:
        captured_worker_prompts.append(prompt)
        return fake_res

    with (
        patch("src.agents.workflow.engine_beta_graph.Agent", _FakeAgent),
        patch("src.agents.workflow.engine_beta_graph._run_agent_with_retry", side_effect=_fake_run),
        patch("src.agents.workflow.engine_beta_graph.flush_usage_events", new_callable=AsyncMock),
    ):
        empty_state = BetaState(
            shared=SharedState(messages=[]),
            worker_targets=["sales"],
            reducer_prompt_name=PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT,
            report_period="monthly",
        )
        await beta_graph.run(deps=None, state=empty_state)
        assert "無系統運行上下文資料" in captured_worker_prompts[0]
        assert "350" in captured_sys_prompts[-1]
        assert "450-650" not in captured_sys_prompts[-1]

    # 3. Verify Monthly rewrite uses MONTHLY_SUPERVISOR_PROMPT, NOT Weekly MAP_REDUCE_SUPERVISOR_PROMPT
    rw_mock = AsyncMock(return_value=None)
    await enforce_map_reduce_report_gate(
        supabase_client=MagicMock(),
        title_prefix="Monthly",
        output_str="x",
        context_md="Monthly context with data",
        rewrite_fn=rw_mock,
    )
    rw_mock.assert_awaited_once()
    assert rw_mock.await_args.kwargs["sys_prompt_key"] == PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT.value


@pytest.mark.asyncio
async def test_item2_monthly_context_provides_cpql_funnel_and_unknown_stages() -> None:
    svc = ReportService(supabase_client=MagicMock())
    now = datetime.now(UTC)
    leads_rows = [
        {"company_name": "(總公司)南山人壽保險股份有限公司", "job_title": "AI", "status": "qualified", "created_at": now.isoformat()},
        {"company_name": "玉山銀行_玉山商業銀行股份有限公司", "job_title": "AI", "status": "qualified", "created_at": now.isoformat()},
        {"company_name": "星辰科技股份有限公司", "job_title": "PM", "status": "contacted", "created_at": now.isoformat()},
    ]
    svc.execute_query = MagicMock(side_effect=[
        (True, {"data": leads_rows}),  # current 30d leads
        (True, {"data": []}),          # prev 30d leads
        (True, {"data": leads_rows[:2]}),  # full qualified pool
        (True, {"data": []}),          # blogs
        (True, {"data": [{"input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.40, "context_type": "blog_generation"}]}),
        (True, {"data": []}),          # prev 30d tokens
        (True, {"data": []}),          # logs
        (True, {"data": []}),          # tasks
    ])
    with (
        patch("src.server.services.report_context.load_settings_model", side_effect=[
            WBRBenchmarkConfig(), BlogQualityConfig(), WBRBenchmarkConfig(), BudgetConfig(), WBRBenchmarkConfig(),
        ]),
        patch("src.server.services.prompt_service.prompt_service.get_prompt", return_value="{leads_summary}\n{token_summary}\n{logs_summary}\n{tasks_summary}"),
    ):
        ctx = await svc.gather_report_context(30)

    assert "每合格商機 AI 成本：$0.2000 USD／筆（$0.2000 USD／不重複企業）" in ctx
    assert "會議=未知" in ctx
    assert "成交=0 筆（成交金額：未知）" in ctx
    assert "兩期等長皆為 30 天" in ctx


# --- Items 4-5: Full counts vs Top 5, pagination, 24 records/22 companies, contacted scope, company aliases ---
def test_item4_full_pool_pagination_and_deterministic_contradictions_override_l2() -> None:
    repo = MagicMock(spec=BaseRepository)
    repo.supabase_client = MagicMock()
    now_iso = datetime.now(UTC).isoformat()

    # Build 26 qualified pool rows across 24 unique companies (2 duplicate companies), fetched across 2 pages (page_size=20)
    pool_rows = [
        {"company_name": f"企業{i:02d}股份有限公司", "job_title": "AI", "status": "qualified", "enrichment_score": 80, "created_at": now_iso}
        for i in range(1, 25)
    ] + [
        {"company_name": "(總公司)企業01股份有限公司", "job_title": "LLM", "status": "qualified", "enrichment_score": 78, "created_at": now_iso},
        {"company_name": "企業02股份有限公司", "job_title": "RAG", "status": "qualified", "enrichment_score": 76, "created_at": now_iso},
    ]
    # 7-day window: 24 qualified records across 22 unique companies, 1 contacted; previous 7-day: 1 qualified
    win_rows = pool_rows[:22] + [pool_rows[24], pool_rows[25], {"company_name": "外聯企業股份有限公司", "job_title": "CTO", "status": "contacted", "created_at": now_iso}]

    cfg = WBRBenchmarkConfig(WBR_TOKEN_PAGE_SIZE=20)
    repo.execute_query.side_effect = [
        (True, {"data": win_rows[:20]}),     # current leads page 1
        (True, {"data": win_rows[20:]}),     # current leads page 2
        (True, {"data": [{"company_name": "上週企業股份有限公司", "status": "qualified"}]}),  # prev leads
        (True, {"data": pool_rows[:20]}),    # pool page 1
        (True, {"data": pool_rows[20:]}),    # pool page 2
        (True, {"data": []}),                # blogs
    ]
    with patch("src.server.services.report_context.load_settings_model", side_effect=[cfg, BlogQualityConfig()]):
        ctx = fetch_leads_context(repo, (datetime.now(UTC) - timedelta(days=7)).isoformat(), days=7)

    assert "FACT_POOL_QUALIFIED: records=26, unique_companies=24, sample_shown=5" in ctx
    assert "FACT_WINDOW_QUALIFIED: records=24, unique_companies=22, prev_records=1" in ctx
    assert "WoW +2300.0%" in ctx

    # Counterexample A (12/27 Daily bug): calling Top 5 sample "庫存 5 家" MUST fail deterministically
    bad_daily = (
        "### 下一步行動\n1. 今日聯絡企業01。\n### 論述\n目前高意向潛客庫存 5 家，待簽核文章 0 篇。\n"
        "| 指標 | 數值 |\n| :--- | :--- |\n| 庫存 | 5 家 |" + ("細節說明" * 20)
    )
    d_score, d_reasons = score_daily_report(bad_daily, context_text=ctx, config=DailyReportConfig())
    assert d_score < 85
    assert any("Top 5" in r and "26 筆／24 家" in r for r in d_reasons)

    # Legal contrast A: clearly distinguishes 26 records / 24 companies and Top 5 sample
    good_daily = (
        "### 下一步行動\n1. 今日優先聯絡企業01。\n### 論述\n全量庫存 26 筆（24 家不重複企業），以下聚焦 Top 5 樣本。\n"
        "| 指標 | 數值 |\n| :--- | :--- |\n| 全量庫存 | 26 筆 / 24 家 |" + ("細節說明" * 15)
    )
    gd_score, gd_reasons = score_daily_report(good_daily, context_text=ctx, config=DailyReportConfig())
    assert gd_score >= 85 and gd_reasons == []

    # Counterexample B (12/27 Weekly bug): writing "24 家" or "企業家數 +2300%" or "全部外聯活動僅 1 次"
    bad_weekly = (
        "### 下一步行動\n1. 聯絡企業01。\n### 論述\n本週新增 24 家合格企業，企業家數 +2300%，全部外聯活動僅 1 次。\n"
        "| 指標 | 實際值 | 標準值 | WoW | 狀態 |\n| :--- | :--- | :--- | :--- | :--- |\n"
        "| Qualified | 24 家 | 2 筆 | +2300% | 🟢 |" + ("補充說明" * 40)
    )
    w_score, w_reasons = score_wbr_report(bad_weekly, context_text=ctx, config=WBRBenchmarkConfig())
    assert w_score < 95
    assert any("24 筆" in r and "22 家" in r for r in w_reasons)
    assert any("筆數變化" in r for r in w_reasons)
    assert any("全部外聯活動" in r for r in w_reasons)


def test_item5_company_alias_normalization_and_strict_matching() -> None:
    ctx = (
        "Active Qualified Leads Pool:\n"
        "- (總公司)南山人壽保險股份有限公司 (AI 架構師) -> qualified\n"
        "- 玉山銀行_玉山商業銀行股份有限公司 (數據架構師) -> qualified\n"
        "- 星辰雲|星辰數據股份有限公司 (CTO) -> qualified"
    )
    assert "南山人壽" in extract_company_aliases("(總公司)南山人壽保險股份有限公司")
    assert "總公司" not in extract_company_aliases("(總公司)南山人壽保險股份有限公司")
    assert "玉山銀行" in extract_company_aliases("玉山銀行_玉山商業銀行股份有限公司")
    assert "玉山商業銀行" in extract_company_aliases("玉山銀行_玉山商業銀行股份有限公司")
    assert "星辰雲" in extract_company_aliases("星辰雲|星辰數據股份有限公司")

    # Positive matches
    assert report_mentions_listed_company("本週優先聯絡南山人壽與玉山銀行。", ctx) is True
    assert report_mentions_listed_company("已針對星辰雲安排顧問會議。", ctx) is True
    # Counterexamples: arbitrary substrings, fabricated companies, homonyms
    for bad_text in (
        "請聯絡總公司討論保險規劃。",
        "本週拜訪商業銀行與銀行業客戶。",
        "優先推進南山產物與南山中學專案。",
        "已與玉山證券和玉山金控對焦。",
        "本月鎖定台積電與富邦金控。",
    ):
        assert report_mentions_listed_company(bad_text, ctx) is False, f"Should reject: {bad_text}"


# --- Item 6: Causality 12/23 403 timeline facts, counterexamples & legal hypothesis contrast ---
@pytest.mark.asyncio
async def test_item6_causality_timeline_blocks_fabrications_and_allows_grounded_hypothesis() -> None:
    leads = [
        {"company_name": "(總公司)南山人壽保險股份有限公司", "status": "qualified", "created_at": "2026-12-23T00:41:20Z"},
        {"company_name": "玉山銀行_玉山商業銀行股份有限公司", "status": "qualified", "created_at": "2026-12-23T00:41:20Z"},
        *[
            {"company_name": f"後續企業{i}股份有限公司", "status": "qualified", "created_at": f"2026-12-24T0{i % 9}:00:00Z"}
            for i in range(12)
        ],
    ]
    logs = [
        {"level": "ERROR", "source": "job104-crawler", "message": "104 WAF/限流 403 Forbidden", "created_at": "2026-12-23T11:13:38Z"},
    ]
    timeline_md = build_timeline_causality_section(leads, logs)
    assert "count=1|post_qualified=12" in timeline_md
    assert "南山人壽" in timeline_md and "玉山銀行" in timeline_md

    full_ctx = (
        "Top Cost Drivers: Alice 104 職缺初篩決策 ($0.2224, 51%)\n"
        "Active Qualified Leads Pool:\n"
        "- (總公司)南山人壽保險股份有限公司 (AI) -> qualified\n"
        "- 玉山銀行_玉山商業銀行股份有限公司 (AI) -> qualified\n"
        + timeline_md
    )

    # Counterexample: fabricated causal assertions -> blocked deterministically even if L2 would return 100!
    bad_causal_report = (
        "### 下一步行動\n1. 聯絡南山人壽與玉山銀行，調整 Alice 104 職缺初篩決策。\n"
        "### 三條核心論述\n"
        "1. 12/23 104 WAF 403 因請求過頻導致南山人壽與玉山銀行被阻斷，採集全面中斷。\n"
        "2. 403 異常同時造成本週外聯受阻與成本下降。\n"
        "3. Alice 104 職缺初篩決策佔比 51%。\n"
        "| 指標 | 實際值 | 標準值 | WoW | 狀態 |\n| :--- | :--- | :--- | :--- | :--- |\n"
        "| 成本 | $0.439 | $0.800 | -13% | 🟢 |" + ("補充說明" * 20)
    )
    c_reasons = check_deterministic_fact_contradictions(bad_causal_report, full_ctx)
    assert len(c_reasons) >= 4
    with patch("src.server.services.report_guardrail.evaluate_fact_consistency_judge", AsyncMock(return_value=(100, []))) as mock_l2:
        _, passed_bad, audit_bad = await run_two_layer_report_gate(
            content=bad_causal_report,
            context_text=full_ctx,
            l1_score_fn=lambda t: score_wbr_report(t, context_text=full_ctx),
            rewrite_fn=AsyncMock(return_value=None),
            min_score=95,
            max_rewrite_attempts=0,
            label="unit_causal_bad",
        )
    assert passed_bad is False
    assert audit_bad["final_score"] < 95
    mock_l2.assert_not_awaited()  # L1 deterministic contradiction blocks BEFORE L2; L2=100 cannot override!

    # Legal contrast: cites 403, WAF, 南山人壽, 玉山銀行, and marks cause as hypothesis -> PASSES!
    good_causal_report = (
        "### 下一步行動\n1. 優先推進南山人壽與玉山銀行外聯，並檢視 Alice 104 職缺初篩決策成本。\n"
        "### 三條核心論述\n"
        "1. 12/23 11:13 觀察到一次 104 WAF 403 紀錄，惟南山人壽與玉山銀行已於 00:41 入庫，且事件後仍新增 12 筆 qualified，採集未全面中斷。\n"
        "2. 403 觸發原因仍屬待驗證假設，需補查請求節奏，不代表外聯或成本變化由此導致。\n"
        "3. Alice 104 職缺初篩決策佔比 51%，週成本維持預算內。\n"
        "| 指標 | 實際值 | 標準值 | WoW | 狀態 |\n| :--- | :--- | :--- | :--- | :--- |\n"
        "| 成本 | $0.439 | $0.800 | -13% | 🟢 |"
    )
    assert check_deterministic_fact_contradictions(good_causal_report, full_ctx) == []
    good_score, good_reasons = score_wbr_report(good_causal_report, context_text=full_ctx)
    assert good_score >= 95 and good_reasons == []
