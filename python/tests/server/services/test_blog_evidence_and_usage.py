"""Tests for Items B/C/D: strict blog evidence gate, real ReceiptUsageTracker accounting, metadata provenance, and dispatcher guards."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.services.agents.dispatcher import DailyMarketReportStrategy, DraftFromLeadsStrategy
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.marketing.blog_research_audit import has_grounded_evidence_pack, revise_rejected_blog_post
from src.server.services.marketing.blog_usage_metadata import BlogUsageTracker
from src.server.services.projects.task_service import TaskService
from src.server.services.shared_constants import AgentUUIDs
from tests.fake_query import FakeSupabase, QueryChain, ScriptedQuery
from tests.helpers.daily_blog_fakes import make_daily_blog_supabase


def _pad_body(core: str, target_len: int = 620) -> str:
    filler = "企業在既有核心系統外疊加可稽核中介層時，應先盤點資料主權與例外處理流程，確保前線團隊能穩定追蹤每筆同步狀態。"
    text = core
    while len(text) < target_len:
        text += "\n" + filler
    return text


def _token_usage_supabase_double() -> tuple[MagicMock, list[dict]]:
    """Supabase test double that executes real TokenUsageService.log_usage and records inserted payloads."""
    inserted: list[dict] = []
    sb = MagicMock()

    def _table(name: str) -> MagicMock:
        t = MagicMock()
        if name == "token_usage":
            def _insert(payload: dict) -> MagicMock:
                inserted.append(dict(payload))
                q = MagicMock()
                q.execute.return_value = MagicMock(data=[{"id": f"tu-{len(inserted)}", **payload}])
                return q
            t.insert.side_effect = _insert
        else:
            t.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        return t

    sb.table.side_effect = _table
    return sb, inserted


def test_evidence_gate_rejects_empty_markers_fake_metadata_style_constraints_and_missing_source_ids() -> None:
    """Item B: reject empty [RAG]:, bare git-case-, arbitrary metadata, style-lesson, and missing DB source_id."""
    for fake_ctx in ("[RAG]:", "[RAG]:   \n", "[RAG]: 冒充內容", "[官網實證摘要]:   ", "[官網實證摘要]: 冒充摘要", "git-case-", "git-case-2e942564", "[BRAND VOICE CONSTRAINTS]:\nRule: cite git-case-2e942564 [RAG]: fake"):
        assert has_grounded_evidence_pack({}, fake_ctx) is False

    for fake_meta in ({"source_id": "git-case-"}, {"source_id": "git-case-deadbeef"}, {"evidence_pack": ["verified source"]}, {"evidence_pack": {"sha": "2e942564"}}):
        assert has_grounded_evidence_pack({"metadata": fake_meta}, "") is False

    sb_empty = MagicMock()
    sb_empty.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
    assert has_grounded_evidence_pack({"metadata": {"source_id": "git-case-deadbeef"}}, "", supabase_client=sb_empty) is False

    sb_style = MagicMock()
    sb_style.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(
        data=[{"source_id": "style-lesson-abc123", "summary": "語氣要像顧問", "metadata": {"knowledge_type": "editorial_constraint"}}]
    )
    assert has_grounded_evidence_pack({"metadata": {"source_id": "style-lesson-abc123"}}, "", supabase_client=sb_style) is False

    sb_real = MagicMock()
    sb_real.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(
        data=[{"source_id": "git-case-2e942564", "summary": "修正共享連線隔離導致 429 降為 0", "metadata": {"knowledge_type": "case_study"}}]
    )
    assert has_grounded_evidence_pack({"metadata": {"source_id": "git-case-2e942564"}}, "", supabase_client=sb_real) is True


@pytest.mark.asyncio
async def test_usage_tracker_marks_unknown_when_no_matching_receipt_record_created() -> None:
    """r2 Fix 2: if TokenUsageService.log_usage writes no ReceiptUsageRecord, usage_confirmed MUST be False."""
    tracker = BlogUsageTracker(correlation_id="blog:no-record")
    resp = SimpleNamespace(model_version="gpt-4o", usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=50))
    with patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock(return_value=None)):
        entry = await tracker.log_response(resp, requested_model="gpt-4o", context_label="BlogGenerator.draft_blog")

    assert entry["usage_confirmed"] is False
    assert entry["cost_usd"] is None
    assert entry["status"] == "unknown_usage"
    assert entry["reason"] == "missing_usage_record"
    summary = tracker.to_metadata()
    assert summary["usage_confirmed"] is False
    assert summary["known_cost_usd"] is None
    assert "missing_usage_record" in summary["unconfirmed_reasons"]


@pytest.mark.asyncio
async def test_daily_report_rejects_style_only_fallback_and_records_real_token_usage_and_metadata() -> None:
    """Items B/C/D: style-only candidate skipped with 0 LLM; grounded candidate runs real TokenUsageService accounting."""
    mock_sb = make_daily_blog_supabase()
    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    gen.execute_query = MagicMock(return_value=(True, {"data": [{"id": "post-grounded-1"}]}))  # type: ignore[method-assign]

    rag_calls = [
        (True, {"results": [{"id": "c-style", "content": "不要用禁用詞", "metadata": {"source_id": "style-lesson-001", "knowledge_type": "editorial_constraint", "tags": ["style_lesson"]}}]}),
        (True, {"results": [{"id": "c-case", "content": "實測專案案例紀錄：士盟集團改用事件驅動中介層與冪等鍵後異常歸零", "metadata": {"source_id": "git-case-2e942564", "source": "git://2e942564"}, "similarity_score": 0.88}]}),
    ]
    good_draft = json.dumps({
        "title": "士盟集團跨系統整合架構邊界",
        "content": _pad_body("士盟集團面對多系統雙寫衝突，應以 SSOT 主從劃分搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列，實測案例上線紀錄顯示異常攔截顯著改善。若每月異常低於十筆則先別急著自動化。"),
        "excerpt": "架構摘要",
    }, ensure_ascii=False)
    l2_pass = json.dumps({"expertise": 5, "trust": 5, "experience": 4, "actionability": 5, "authority": 4, "weaknesses": []})
    draft_resp = SimpleNamespace(text=good_draft, model_version="gpt-4o", usage_metadata=SimpleNamespace(prompt_token_count=300, candidates_token_count=450))
    judge_resp = SimpleNamespace(text=l2_pass, model_version="gpt-4o", usage_metadata=SimpleNamespace(prompt_token_count=150, candidates_token_count=60))

    token_sb, token_rows = _token_usage_supabase_double()
    task_data = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [
            {"lead_id": "lead-no-ev", "company_name": "無證據公司", "description": "無證據公司 [RAG]: fake git-case-"},
            {"lead_id": "lead-real", "company_name": "士盟集團", "description": "士盟集團物流整合"},
        ]},
    }
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(side_effect=rag_calls)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="Rule: git-case-fake")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[draft_resp, judge_resp])) as mock_llm,
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", AsyncMock()),
    ):
        msg = await gen.draft_daily_market_report_physical("task-trace-1", task_data)

    assert "Successfully" in msg
    assert mock_llm.await_count == 2
    assert len(token_rows) == 2
    assert token_rows[0]["batch_id"] == "draft" and token_rows[1]["batch_id"] == "eeat_judge"
    assert token_rows[0]["model"] == "gpt-4o" and token_rows[0]["input_tokens"] == 300

    gmeta = mock_sb.table.return_value.insert.call_args.args[0]["generation_metadata"]
    assert gmeta["task_id"] == "task-trace-1" and gmeta["lead_id"] == "lead-real"
    assert gmeta["evidence_sources"]["rag_sources"][0]["source_id"] == "git-case-2e942564"
    assert gmeta["quality_audit"]["passed"] is True
    assert gmeta["token_usage"]["usage_confirmed"] is True
    assert gmeta["token_usage"]["known_cost_usd"] is not None and gmeta["token_usage"]["known_cost_usd"] > 0
    assert gmeta["evidence_skip_reasons"][0]["company_name"] == "無證據公司"


@pytest.mark.asyncio
async def test_draft_from_leads_skips_ungrounded_and_revise_preserves_provenance_with_real_usage() -> None:
    """Items B/C/D: draft_from_leads skips ungrounded leads; missing usage_metadata is unknown; revise preserves provenance."""
    mock_sb = MagicMock()
    gen = BlogGenerator(mock_sb)
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    leads_data = [
        {"id": "lead-ungrounded", "company_name": "陌生公司", "identified_need": "AI", "job_title": "PM", "company_website": ""},
        {"id": "lead-web", "company_name": "欣欣天然氣", "identified_need": "同步", "job_title": "工程師", "company_website": "https://www.shinshingas.com.tw"},
    ]
    gen.execute_query = MagicMock(side_effect=[(True, {"data": leads_data}), (True, {"data": [{"id": "post-l2"}]})])  # type: ignore[method-assign]
    resp_no_usage = SimpleNamespace(
        text=json.dumps({"title": "欣欣天然氣系統同步", "content": _pad_body("欣欣天然氣保留舊系統並導入中介層與冪等鍵，異常低於十筆先不自動化。"), "excerpt": "摘要"}, ensure_ascii=False),
        usage_metadata=None,
    )
    token_sb, token_rows = _token_usage_supabase_double()
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=(True, {"results": []}))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="Brand rule")),
        patch("src.server.services.marketing.sales_pitch._fetch_company_website_snippet", AsyncMock(return_value="欣欣天然氣提供公用事業天然氣供應與管線維運服務")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=resp_no_usage)) as mock_llm,
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
    ):
        msg = await gen.draft_from_leads_physical("task-leads-1", ["lead-ungrounded", "lead-web"])

    assert "1 blog draft" in msg and mock_llm.await_count == 1 and token_rows == []
    gmeta = mock_sb.table.return_value.insert.call_args.args[0][0]["generation_metadata"]
    assert gmeta["token_usage"]["usage_confirmed"] is False and gmeta["token_usage"]["known_cost_usd"] is None

    # Now test revise_rejected_blog_post with real TokenUsageService recording
    orig_meta = {
        "task_id": "task-orig-1", "lead_id": "lead-orig-1", "company_name": "士盟集團",
        "evidence_sources": {"rag_sources": [{"source_id": "git-case-2e942564"}], "verified_source_ids": ["git-case-2e942564"], "website_url": None, "has_website_summary": False},
        "quality_audit": {"initial_score": 70, "final_score": 70, "passed": False, "reasons": ["樣板詞"]},
        "token_usage": {"correlation_id": "blog:task-orig-1", "usage_confirmed": True, "total_calls": 1, "known_input_tokens": 100, "known_output_tokens": 200, "known_cost_usd": 0.00225, "unconfirmed_reasons": [], "stages": [{"stage": "draft", "request_id": "blog-draft-11111111", "model": "gpt-4o", "input_tokens": 100, "output_tokens": 200, "cost_usd": 0.00225, "usage_confirmed": True}]},
    }
    rev_sb = MagicMock()
    rev_sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": "post-rev-1", "title": "士盟集團舊稿", "content": "舊內容", "excerpt": "舊摘要", "image_url": "https://example.test/cover.png", "generation_metadata": orig_meta}]
    )
    rev_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[{"id": "post-rev-1"}])
    revised_body = _pad_body("士盟集團改用事件驅動中介層、Webhook、冪等鍵與 DLQ 死信佇列隔離寫入失敗，保留既有核心系統不汰換。實測案例上線紀錄顯示錯誤歸零。若每月異常低於十筆，團隊不應急著自動化。")
    rev_resp = SimpleNamespace(text=json.dumps({"title": "士盟集團修訂稿", "content": revised_body, "excerpt": "修訂摘要"}, ensure_ascii=False), model_version="gpt-4o", usage_metadata=SimpleNamespace(prompt_token_count=220, candidates_token_count=330))
    judge_resp = SimpleNamespace(text=json.dumps({"expertise": 5, "trust": 5, "experience": 4, "actionability": 4, "authority": 4, "weaknesses": []}), model_version="gpt-4o", usage_metadata=SimpleNamespace(prompt_token_count=110, candidates_token_count=40))
    with (
        patch("src.server.services.settings_service.load_settings_model", return_value=BlogQualityConfig(BLOG_MIN_SEND_SCORE=85, BLOG_ENABLE_EEAT_JUDGE=True)),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[rev_resp, judge_resp])),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
        patch("src.server.services.marketing.blog_generator.BlogGenerator._notify_approval_card", AsyncMock()),
    ):
        passed = await revise_rejected_blog_post(rev_sb, "post-rev-1", "補強實測數據")

    assert passed is True and len(token_rows) == 2
    upd = rev_sb.table.return_value.update.call_args.args[0]
    assert upd["status"] == "review"  # Never auto-published
    nm = upd["generation_metadata"]
    assert nm["task_id"] == "task-orig-1" and nm["evidence_sources"] == orig_meta["evidence_sources"]
    assert len(nm["audit_history"]) == 1 and nm["token_usage"]["usage_confirmed"] is True
    assert len(nm["token_usage"]["stages"]) == 3


@pytest.mark.asyncio
@patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", new_callable=AsyncMock)
@patch("src.server.services.marketing.content_handler.ContentHandler")
async def test_dispatcher_strategies_check_update_task_no_xp_on_skip_or_failure_and_preserve_db_metadata(
    MockContentHandler: MagicMock, mock_broadcast: AsyncMock
) -> None:
    """r2 Fix 3: DailyMarketReportStrategy & DraftFromLeadsStrategy check update_task, skip XP on skip/fail, merge metadata only in update_logic."""
    skip_list = [{"company_name": "陌生公司", "lead_id": "l-1", "reason": "no_verified_rag_source_or_official_website_summary"}]
    mock_handler = MockContentHandler.return_value
    mock_handler.blog_generator = MagicMock(last_skip_reasons=skip_list)
    mock_handler.blog_generator.draft_daily_market_report_physical = AsyncMock(return_value="Skipped Daily Market Intelligence: no grounded evidence")
    mock_handler.draft_from_leads_physical = AsyncMock(return_value="Skipped draft_from_leads: no grounded evidence")

    def _real_svc(db_meta: dict, ok: bool = True) -> TaskService:
        svc = TaskService(supabase_client=FakeSupabase())
        svc.get_task = AsyncMock(return_value=(True, {"task": {"id": "t-1", "status": "doing", "metadata": db_meta}}))
        svc.save_agent_output = AsyncMock(return_value=(True, {}))
        svc.execute_query = ScriptedQuery({"archon_tasks": [(ok, {"data": [{"id": "t-1", "status": "done"}]} if ok else {"error": "db down"})]})
        return svc

    def _payload(svc: TaskService) -> dict:
        q = svc.execute_query.calls[-1]
        assert isinstance(q, QueryChain)
        return next(p for op, p in q.ops if op == "update" and isinstance(p, dict))

    # 1. DailyMarketReportStrategy on skip: marks review (not done), preserves fresh DB metadata, NO XP awarded
    svc_daily = _real_svc({"other": "fresh_db"})
    agent_svc = AsyncMock()
    with patch("src.server.services.projects.task_service.task_service", svc_daily):
        await DailyMarketReportStrategy().execute(
            "t-1", {"id": "t-1", "title": "Daily Market Intelligence", "metadata": {"other": "stale_mem"}},
            AgentUUIDs.MARKET_BOT, agent_svc,
        )
    daily_upd = _payload(svc_daily)
    assert daily_upd["status"] == "review"
    assert daily_upd["metadata"]["other"] == "fresh_db"
    assert daily_upd["metadata"]["evidence_skip_reasons"] == skip_list
    assert daily_upd["metadata"]["blog_execution_result"]["outcome"] == "skipped_no_evidence"
    agent_svc._award_agent_xp.assert_not_awaited()

    # 2. DailyMarketReportStrategy on update_task failure: raises, NO save_agent_output, NO XP
    svc_daily_err = _real_svc({}, ok=False)
    agent_svc.reset_mock()
    with (
        patch("src.server.services.projects.task_service.task_service", svc_daily_err),
        pytest.raises(RuntimeError, match="Failed to persist DailyMarketReportStrategy"),
    ):
        await DailyMarketReportStrategy().execute("t-1", {"id": "t-1", "title": "Daily Market Intelligence"}, AgentUUIDs.MARKET_BOT, agent_svc)
    svc_daily_err.save_agent_output.assert_not_awaited()
    agent_svc._award_agent_xp.assert_not_awaited()

    # 3. DraftFromLeadsStrategy on skip: marks review (not done), preserves fresh DB metadata, NO XP
    svc_leads = _real_svc({"lead_ids": ["l-1"], "other": "fresh_db"})
    agent_svc.reset_mock()
    with patch("src.server.services.agents.dispatcher.task_service", svc_leads):
        await DraftFromLeadsStrategy().execute(
            "t-1", {"id": "t-1", "title": "AI Draft from Leads", "metadata": {"lead_ids": ["l-1"], "other": "stale_mem"}},
            AgentUUIDs.MARKET_BOT, agent_svc,
        )
    leads_upd = _payload(svc_leads)
    assert leads_upd["status"] == "review"
    assert leads_upd["metadata"]["lead_ids"] == ["l-1"]
    assert leads_upd["metadata"]["other"] == "fresh_db"
    assert leads_upd["metadata"]["evidence_skip_reasons"] == skip_list
    assert leads_upd["metadata"]["blog_execution_result"]["outcome"] == "skipped_no_evidence"
    agent_svc._award_agent_xp.assert_not_awaited()

    # 4. DraftFromLeadsStrategy on update_task failure: raises, NO XP
    svc_leads_err = _real_svc({}, ok=False)
    agent_svc.reset_mock()
    with (
        patch("src.server.services.agents.dispatcher.task_service", svc_leads_err),
        pytest.raises(RuntimeError, match="Failed to persist DraftFromLeadsStrategy"),
    ):
        await DraftFromLeadsStrategy().execute(
            "t-1", {"id": "t-1", "title": "AI Draft from Leads", "metadata": {"lead_ids": ["l-1"]}},
            AgentUUIDs.MARKET_BOT, agent_svc,
        )
    agent_svc._award_agent_xp.assert_not_awaited()


@pytest.mark.asyncio
async def test_ssot_pricing_blog_user_id_none_and_multi_unconfirmed_reasons() -> None:
    """Guard against model_ssot pricing drift, market-bot FK rejection, and masked persist errors."""
    from src.server.config.model_ssot import DEFAULT_TOKEN_PRICING, SYSTEM_MODELS
    from src.server.services.marketing.blog_usage_metadata import BlogUsageTracker
    from src.server.services.token_usage_service import ReceiptUsageTracker, TokenUsageService

    for key in ("DEFAULT_TEXT", "GROUNDING_TEXT", "DEFAULT_PRO", "SUPERVISOR_MODEL", "DECISION_MODEL", "TTS_MODEL"):
        model_id = SYSTEM_MODELS[key].split("/")[-1]
        assert model_id in DEFAULT_TOKEN_PRICING, f"Missing DEFAULT_TOKEN_PRICING for {key} ({model_id})"
        rates = DEFAULT_TOKEN_PRICING[model_id]
        assert rates["input"] >= 0 and rates["output"] >= 0

    grounding_model = SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1]
    usage_tracker = ReceiptUsageTracker()
    usage_tracker.mark_unconfirmed(None, f"missing_pricing:{grounding_model}")
    usage_tracker.mark_unconfirmed(None, "token_usage_persist_failed")
    assert usage_tracker.summary()["unconfirmed_reasons"] == [
        f"missing_pricing:{grounding_model}",
        "token_usage_persist_failed",
    ]

    captured: dict = {}

    async def _fake_log_usage(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)

    fake_resp = SimpleNamespace(
        model_version=grounding_model,
        usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=30),
    )
    with patch.object(TokenUsageService, "log_usage", side_effect=_fake_log_usage):
        await BlogUsageTracker(correlation_id="blog:test:1").log_response(
            fake_resp,
            requested_model=SYSTEM_MODELS["GROUNDING_TEXT"],
            context_label="BlogGenerator.draft_daily_market_report",
        )
    assert captured["user_id"] is None
    assert captured["model"] == grounding_model
