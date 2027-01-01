"""Unit tests for Amazon WBR benchmarks, paginated token context, and ReportService failure guard."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.wbr_settings import DailyReportConfig, MonthlyReportConfig, WBRBenchmarkConfig
from src.server.services.guardrail_service import GuardrailService
from src.server.services.report_context import (
    fetch_leads_context,
    fetch_tasks_context,
    fetch_token_context,
)
from src.server.services.report_service import ReportService


@pytest.mark.parametrize(
    ("suffix", "reason"),
    [
        ("", None),
        (" $x+y$", "含禁用 LaTeX"),
        (" $2 + 2$", "含禁用 LaTeX"),
        (r" \frac{1}{2}", "含禁用 LaTeX"),
        (" 未追蹤", "含『未追蹤』"),
    ],
)
def test_monthly_usd_amounts_and_forbidden_content(suffix: str, reason: str | None) -> None:
    report = "| 商機成本 | $0.0778 USD／筆（$0.0838 USD／家） |\n下一步決策" + "執行進度" * 60
    score, reasons = GuardrailService.score_monthly_report(report + suffix)
    assert (score, reasons) == ((70, [reason]) if reason else (100, []))


def test_wbr_benchmark_helpers() -> None:
    cfg = WBRBenchmarkConfig()
    assert "紅燈超標" in cfg.format_upper_bound_status(0.415, 0.25, " USD")
    assert "達標" in cfg.format_upper_bound_status(0.20, 0.25, " USD")
    assert "紅燈未達標" in cfg.format_lower_bound_status(0, 1, " 家")
    assert "達標" in cfg.format_lower_bound_status(2, 1, " 家")
    assert cfg.format_wow_delta(0.5, 0.4) == "WoW +25.0%"
    assert cfg.format_wow_delta(0.3, 0.4) == "WoW -25.0%"
    assert cfg.format_wow_delta(0.3, 0.0).startswith("WoW N/A")


def test_fetch_token_context_paginates_and_compares_budget_and_wow() -> None:
    repo = MagicMock(spec=BaseRepository)
    repo.supabase_client = MagicMock()

    curr_batch = [{"input_tokens": 100, "output_tokens": 50, "cost_usd": 0.40}]
    prev_batch = [{"input_tokens": 80, "output_tokens": 40, "cost_usd": 0.20}]
    repo.execute_query.side_effect = [
        (True, {"data": curr_batch}),
        (True, {"data": prev_batch}),
    ]

    cutoff = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    with patch("src.server.services.report_context.load_settings_model") as mock_load:
        from src.server.schemas.settings import BudgetConfig

        mock_load.side_effect = [WBRBenchmarkConfig(), BudgetConfig(WEEKLY_BUDGET_THRESHOLD=0.25)]
        summary = fetch_token_context(repo, cutoff)

    assert "Total Cost: $0.4000 USD" in summary
    assert "紅燈超標" in summary
    assert "WoW +100.0%" in summary


def test_fetch_leads_and_tasks_context_surface_stalled_and_failure_standards() -> None:
    repo = MagicMock(spec=BaseRepository)
    repo.supabase_client = MagicMock()
    old_ts = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    repo.execute_query.side_effect = [
        (True, {"data": [{"company_name": "Acme", "job_title": "AI", "status": "qualified", "created_at": old_ts}]}),
        (True, {"data": [{"status": "qualified"}]}),
        (True, {"data": [{"company_name": "Acme", "job_title": "AI", "status": "qualified", "created_at": old_ts}]}),
        (True, {"data": [{"title": "Post 1", "status": "draft", "ai_score": 68}]}),
        (True, {"data": [{"title": "T1", "status": "failed", "assignee": "a"}, {"title": "T2", "status": "done", "assignee": "a"}]}),
        (True, {"data": [{"status": "done"}, {"status": "done"}]}),
    ]

    cutoff = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    with patch("src.server.services.report_context.load_settings_model") as mock_load:
        from src.server.schemas.blog_quality_settings import BlogQualityConfig

        mock_load.side_effect = [WBRBenchmarkConfig(), BlogQualityConfig(), WBRBenchmarkConfig()]
        leads_ctx = fetch_leads_context(repo, cutoff)
        tasks_ctx = fetch_tasks_context(repo, cutoff)

    assert "紅燈未達標" in leads_ctx
    assert "Stalled Zombie Leads" in leads_ctx
    assert "Acme (滯留 10 天)" in leads_ctx
    assert "紅燈超標" in tasks_ctx


@pytest.mark.asyncio
async def test_report_service_blocks_fake_done_on_failed_summary() -> None:
    svc = ReportService()
    svc.supabase_client = MagicMock()
    svc.supabase_client.table.return_value.select.return_value.eq.return_value.neq.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
    svc.gather_report_context = AsyncMock(return_value="ctx")  # type: ignore[method-assign]
    svc._create_summary_task_and_log = AsyncMock()  # type: ignore[method-assign]

    fake_graph = MagicMock()
    fake_graph.run = AsyncMock(return_value=SimpleNamespace(output="Failed to generate summary: 401 UNAUTHENTICATED"))

    with (
        patch("src.server.services.prompt_service.prompt_service.get_prompt", return_value="{context_md}"),
        patch(
            "src.server.services.report_enrichment_service.report_enrichment_service.inject_nexus_oracle_insights",
            AsyncMock(return_value="ctx"),
        ),
        patch("src.agents.workflow.engine_beta_graph.beta_graph", fake_graph),
        pytest.raises(RuntimeError, match="Weekly Executive Summary generation failed"),
    ):
        await svc.generate_weekly_executive_summary()

    svc._create_summary_task_and_log.assert_not_awaited()


def test_score_wbr_report_enforces_95_gate_against_untracked_and_missing_drivers() -> None:
    cfg = WBRBenchmarkConfig()
    ctx = (
        "Top Cost Drivers: Alice 104 職缺初篩決策 ($0.4000, 62%)\n"
        "Active Qualified Leads Pool:\n- 靜安健康股份有限公司 (AI) -> qualified"
    )
    vague_report = (
        "### 下一步行動\n1. 重分配系統額度並聯繫靜安健康股份有限公司。\n"
        "| 指標 | 實際值 | 標準值 | WoW | 狀態 |\n| :--- | :--- | :--- | :--- | :--- |\n"
        "| Contacted | 0 | 1 | 未追蹤 | 🔴 |\n" + ("補充說明" * 60)
    )
    vague_score, vague_reasons = GuardrailService.score_wbr_report(vague_report, context_text=ctx, config=cfg)
    assert vague_score < cfg.wbr_min_send_score
    assert any("未追蹤" in r or "重分配系統" in r for r in vague_reasons)

    solid_report = (
        "### 下一步行動\n1. 優先對靜安健康股份有限公司發起顧問外聯。\n"
        "2. 檢查 Alice 104 職缺初篩決策篩選頻率以壓低 API 預算。\n"
        "### 三條核心論述\n1. 預算主因來自 Alice 104 職缺初篩決策佔比過高。\n"
        "2. 靜安健康股份有限公司等 4 家高意向潛客尚未推進至 contacted。\n"
        "3. 工單失敗率維持 2.2% 達標水準。\n"
        "| 指標 | 實際值 | 標準值 | WoW | 狀態 |\n| :--- | :--- | :--- | :--- | :--- |\n"
        "| API 成本 | $0.646 | $0.800 | -10.3% | 🟢 |\n"
        "| Contacted | 0 家 | 1 家 | 0% | 🔴 |\n"
        "| Qualified | 4 家 | 2 家 | +100% | 🟢 |\n"
        "| 失敗率 | 2.2% | 5.0% | -15% | 🟢 |"
    )
    solid_score, solid_reasons = GuardrailService.score_wbr_report(solid_report, context_text=ctx, config=cfg)
    assert solid_score >= cfg.wbr_min_send_score
    assert solid_reasons == []


def test_score_daily_and_monthly_report_gates() -> None:
    d_cfg = DailyReportConfig()
    d_ctx = "Active Qualified Leads Pool:\n- 靜安健康股份有限公司 (AI) -> qualified"
    bad_daily = "### 下一步\n請處理異常。\n### 論述\n今日無異常。\n" + ("細節補充" * 35)
    bad_d_score, bad_d_reasons = GuardrailService.score_daily_report(bad_daily, context_text=d_ctx, config=d_cfg)
    assert bad_d_score < d_cfg.daily_min_send_score
    assert any("待聯絡企業" in r for r in bad_d_reasons)

    good_daily = (
        "### 下一步行動\n1. 今日優先聯絡靜安健康進行架構對焦。\n"
        "### 三條論述\n1. 靜安健康具明確照護數位轉型痛點。\n2. 部落格待簽核 1 篇。\n3. 系統無活躍錯誤。\n"
        "| 指標 | 數值 |\n| :--- | :--- |\n| 待聯絡 | 靜安健康 |"
    )
    good_d_score, good_d_reasons = GuardrailService.score_daily_report(good_daily, context_text=d_ctx, config=d_cfg)
    assert good_d_score >= d_cfg.daily_min_send_score
    assert good_d_reasons == []

    m_cfg = MonthlyReportConfig()
    m_ctx = "### 🎯 管理者戰略關注焦點 (Management Steering Focus)\n衝刺靜安健康外聯轉化"
    jargon_monthly = (
        "### 下一步決策\n1. 調整 WAF 與 Auto-Repair 參數。\n"
        "### 商業論述\n本月潛客轉換成本穩定。\n| 指標 | 數值 |\n| :--- | :--- |\n| 潛客 | 12 家 |"
        + ("補充說明" * 50)
    )
    j_score, j_reasons = GuardrailService.score_monthly_report(jargon_monthly, context_text=m_ctx, config=m_cfg)
    assert j_score < m_cfg.monthly_min_send_score
    assert any("工程術語" in r for r in j_reasons)

    clean_monthly = (
        "### 下一步決策\n1. 聚焦靜安健康與福又達進行月度顧問成交推進。\n"
        "### 執行成績與商業成果\n針對上月戰略關注焦點，本月已完成焦點名單盤點並維持單筆合格商機成本可控，"
        "持續推進潛客外聯轉換閉環。\n| 指標 | 本月 | 上月 | 狀態 |\n| :--- | :--- | :--- | :--- |\n"
        "| 合格潛客 | 12 家 | 8 家 | 🟢 |" + ("月度營運摘要" * 20)
    )
    c_score, c_reasons = GuardrailService.score_monthly_report(clean_monthly, context_text=m_ctx, config=m_cfg)
    assert c_score >= m_cfg.monthly_min_send_score
    assert c_reasons == []


@pytest.mark.asyncio
async def test_enforce_daily_quality_gate_triggers_single_rewrite() -> None:
    svc = ReportService()
    svc.supabase_client = MagicMock()
    d_ctx = "Active Qualified Leads Pool:\n- 靜安健康股份有限公司 (AI) -> qualified" + ("x" * 100)
    weak_daily = "### 下一步\n請處理。\n### 論述\n無。\n" + ("補充說明" * 35)
    strong_daily = (
        "### 下一步行動\n1. 今日優先聯絡靜安健康。\n### 論述\n靜安健康具明確導入需求。\n"
        "| 指標 | 數值 |\n| :--- | :--- |\n| 潛客 | 靜安健康 |" + ("補充說明" * 15)
    )
    svc._rewrite_summary_once = AsyncMock(return_value=strong_daily)  # type: ignore[method-assign]
    out = await svc.enforce_daily_quality_gate(weak_daily, context_text=d_ctx)
    svc._rewrite_summary_once.assert_awaited_once()
    assert "靜安健康" in out


@pytest.mark.asyncio
async def test_phase_74_four_stage_gate_order_keep_better_and_audit_fields() -> None:
    """Verify Format (L1) -> Fact (L2) -> Repair+KeepBetter -> Audit trail contract."""
    from src.server.services.report_guardrail import run_two_layer_report_gate

    # 1. L1 failure MUST skip L2 fact judge (save tokens), then rewrite & keep better
    l1_calls = 0

    def _l1(txt: str) -> tuple[int, list[str]]:
        nonlocal l1_calls
        l1_calls += 1
        return (70, ["missing table"]) if "BAD" in txt else (96, [])

    with patch(
        "src.server.services.report_guardrail.evaluate_fact_consistency_judge",
        new_callable=AsyncMock,
    ) as mock_l2:
        mock_l2.return_value = (60, ["429 不得歸因為 contacted=0", "內文 0% 與表格 N/A 矛盾"])
        best, passed, audit = await run_two_layer_report_gate(
            content="BAD draft",
            context_text="x" * 100,
            l1_score_fn=_l1,
            rewrite_fn=AsyncMock(return_value="GOOD draft"),
            min_score=95,
            max_rewrite_attempts=1,
            label="unit_wbr",
        )

    assert l1_calls == 2
    mock_l2.assert_awaited_once()  # Only called after rewrite passed L1
    assert best == "BAD draft"  # Keep-Better: L2=60 < initial L1=70, so keep original draft
    assert passed is False
    assert audit["initial_score"] == 70
    assert audit["final_score"] == 70
    assert audit["rewritten"] is True
    assert audit["kept_rewrite"] is False
    assert audit["layer2_used"] is True
    assert "git_sha" in audit and "evaluated_at" in audit

    # 2. L2 unavailable must honestly record layer2_used=False (never fake 100)
    with patch(
        "src.server.services.report_guardrail.evaluate_fact_consistency_judge",
        new_callable=AsyncMock,
        return_value=None,
    ):
        _, passed2, audit2 = await run_two_layer_report_gate(
            content="GOOD draft",
            context_text="x" * 100,
            l1_score_fn=lambda _t: (96, []),
            rewrite_fn=AsyncMock(),
            min_score=95,
            max_rewrite_attempts=1,
            label="unit_wbr_offline",
        )
    assert passed2 is True
    assert audit2["layer2_used"] is False
    assert audit2["final_score"] == 96
