"""Unit tests for Amazon WBR benchmarks, paginated token context, and ReportService failure guard."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.wbr_settings import WBRBenchmarkConfig
from src.server.services.guardrail_service import GuardrailService
from src.server.services.report_context import (
    fetch_leads_context,
    fetch_tasks_context,
    fetch_token_context,
)
from src.server.services.report_service import ReportService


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
