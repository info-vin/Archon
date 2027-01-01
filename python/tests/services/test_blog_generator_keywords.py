import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.marketing import DraftBlogRequest, PitchRequest
from src.server.services.marketing.blog_generator import BlogGenerator
from tests.helpers.daily_blog_fakes import make_daily_blog_supabase


@pytest.mark.asyncio
async def test_draft_blog_passes_industry_and_keywords_to_gemini() -> None:
    mock_sb = MagicMock()
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])

    generator = BlogGenerator(mock_sb)

    fake_response = SimpleNamespace(
        text='{"title": "AI Audit Guide", "content": "Generated body", "excerpt": "Short summary"}',
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )

    with (
        patch.object(generator, "_get_expert_style_context", new=AsyncMock(return_value="brand style ctx")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", new=AsyncMock(return_value=["fake-key"])),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            new=AsyncMock(return_value=fake_response),
        ) as mock_gen,
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS PROMPT"),
        patch("src.server.services.marketing.blog_generator.GuardrailService.validate_input", return_value=(True, "")),
        patch("src.server.services.marketing.blog_generator.GuardrailService.audit_output", return_value=(True, "")),
        patch.object(generator, "execute_query", return_value=(True, {"data": [{}]})) as mock_exec,
    ):
        success, result = await generator.draft_blog(
            topic="AI Audit",
            industry=["Manufacturing", "Semiconductor"],
            keywords="語氣更口語，補上 14 天上線案例",
        )

    assert success is True
    assert result["title"] == "AI Audit Guide"
    mock_exec.assert_called_once()
    mock_gen.assert_awaited_once()
    from src.server.config.model_ssot import SYSTEM_MODELS

    assert mock_gen.call_args.kwargs["model"] == SYSTEM_MODELS["GROUNDING_TEXT"]
    assert mock_gen.call_args.kwargs["config"].response_mime_type is None
    contents_arg = mock_gen.call_args.kwargs["contents"]
    assert "Topic: AI Audit" in contents_arg
    assert "Target Industry: Manufacturing, Semiconductor" in contents_arg
    assert "Instruction / Keywords: 語氣更口語，補上 14 天上線案例" in contents_arg


@pytest.mark.asyncio
async def test_draft_blog_logs_exact_grounding_model_once_without_guessing() -> None:
    """Item C: draft_blog logs token usage once via real TokenUsageService using actual grounding model."""
    from src.server.config.model_ssot import SYSTEM_MODELS

    mock_sb = MagicMock()
    generator = BlogGenerator(mock_sb)
    fake_response = SimpleNamespace(
        text='{"title": "AI Audit Guide", "content": "Generated body", "excerpt": "Short summary"}',
        usage_metadata=SimpleNamespace(prompt_token_count=123, candidates_token_count=456),
    )
    inserted_usage: list[dict] = []
    token_sb = MagicMock()

    def _table(name: str) -> MagicMock:
        t = MagicMock()
        if name == "token_usage":
            def _ins(payload: dict) -> MagicMock:
                inserted_usage.append(dict(payload))
                q = MagicMock()
                q.execute.return_value = MagicMock(data=[{"id": "tu-1", **payload}])
                return q
            t.insert.side_effect = _ins
        else:
            t.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        return t

    token_sb.table.side_effect = _table
    with (
        patch.object(generator, "_get_expert_style_context", new=AsyncMock(return_value="ctx")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", new=AsyncMock(return_value=["fake-key"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", new=AsyncMock(return_value=fake_response)),
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS PROMPT"),
        patch("src.server.services.marketing.blog_generator.GuardrailService.validate_input", return_value=(True, "")),
        patch("src.server.services.marketing.blog_generator.GuardrailService.audit_output", return_value=(True, "")),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
        patch.object(generator, "execute_query", return_value=(True, {"data": [{}]})),
    ):
        ok, _ = await generator.draft_blog("AI Audit", ["Tech"], "keywords", preview_only=False)

    assert ok is True
    assert len(inserted_usage) == 1
    assert inserted_usage[0]["model"] == SYSTEM_MODELS["GROUNDING_TEXT"]
    assert inserted_usage[0]["input_tokens"] == 123
    assert inserted_usage[0]["output_tokens"] == 456
    assert "draft_blog" in str(inserted_usage[0]["context_type"])


@pytest.mark.asyncio
async def test_blog_usage_tracker_marks_log_failure_and_missing_pricing_unconfirmed() -> None:
    """Item C: real TokenUsageService.log_usage DB write failure and missing pricing mark usage_confirmed=False, cost=None."""
    from src.server.services.marketing.blog_usage_metadata import BlogUsageTracker

    failing_sb = MagicMock()
    failing_sb.table.return_value.insert.return_value.execute.side_effect = RuntimeError("db insert timeout")
    tracker = BlogUsageTracker(correlation_id="blog:test-fail")
    resp = SimpleNamespace(
        model_version="gpt-4o",
        usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=100),
    )
    with patch("src.server.services.token_usage_service.get_supabase_client", return_value=failing_sb):
        entry = await tracker.log_response(resp, requested_model="gpt-4o", context_label="BlogGenerator.eeat_judge")

    assert entry["stage"] == "eeat_judge"
    assert entry["usage_confirmed"] is False
    assert entry["cost_usd"] is None
    assert entry["status"] == "log_failed"
    summary = tracker.to_metadata()
    assert summary["usage_confirmed"] is False
    assert summary["known_cost_usd"] is None
    assert summary["unconfirmed_reasons"]

    ok_sb = MagicMock()
    ok_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"id": "tu-1"}])
    tracker_unpriced = BlogUsageTracker(correlation_id="blog:test-unpriced")
    resp_unpriced = SimpleNamespace(
        model_version="unpriced-custom-model",
        usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=25),
    )
    with patch("src.server.services.token_usage_service.get_supabase_client", return_value=ok_sb):
        entry2 = await tracker_unpriced.log_response(
            resp_unpriced, requested_model="unpriced-custom-model", context_label="BlogGenerator.draft_blog"
        )
    assert entry2["usage_confirmed"] is False
    assert entry2["cost_usd"] is None
    assert entry2["status"] == "missing_pricing"


@pytest.mark.asyncio
async def test_draft_blog_preview_only_skips_db_insert() -> None:
    mock_sb = MagicMock()
    generator = BlogGenerator(mock_sb)

    fake_response = SimpleNamespace(
        text='{"title": "Regen Draft", "content": "Updated markdown", "excerpt": "Summary"}',
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )

    with (
        patch.object(generator, "_get_expert_style_context", new=AsyncMock(return_value="brand style ctx")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", new=AsyncMock(return_value=["fake-key"])),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            new=AsyncMock(return_value=fake_response),
        ),
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS PROMPT"),
        patch("src.server.services.marketing.blog_generator.GuardrailService.validate_input", return_value=(True, "")),
        patch("src.server.services.marketing.blog_generator.GuardrailService.audit_output", return_value=(True, "")),
        patch.object(generator, "execute_query") as mock_exec,
    ):
        success, result = await generator.draft_blog(
            topic="AI Audit",
            industry=None,
            keywords="更精簡",
            preview_only=True,
        )

    assert success is True
    assert result["title"] == "Regen Draft"
    mock_exec.assert_not_called()


def test_pitch_and_draft_schemas_accept_optional_fields() -> None:
    pitch = PitchRequest(company="Acme", job_title="CTO", description="ISO audit")
    assert pitch.description == "ISO audit"

    draft = DraftBlogRequest(topic="Topic", preview_only=True)
    assert draft.preview_only is True


@pytest.mark.asyncio
async def test_draft_daily_market_report_physical_returns_failed_on_db_error() -> None:
    mock_sb = make_daily_blog_supabase()
    generator = BlogGenerator(mock_sb)
    fake_response = SimpleNamespace(
        text='{"title": "Market Daily", "content": "### Insight", "excerpt": "Summary"}'
    )

    rag_hit = (True, {"results": [{"id": "c-1", "content": "實測紀錄", "metadata": {"source_id": "git-case-err01"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_hit)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", new=AsyncMock(return_value=fake_response)),
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS"),
        patch.object(generator, "_evaluate_eeat_judge", new=AsyncMock(return_value=(88, []))),
        patch.object(generator, "execute_query", side_effect=[(True, {"data": []}), (False, {"error": "DB down"})]),
    ):
        res = await generator.draft_daily_market_report_physical("task-1", {"description": "Leads"})

    assert res.startswith("Failed to insert")


@pytest.mark.asyncio
async def test_draft_daily_market_report_physical_sends_telegram_card_on_success() -> None:
    mock_sb = make_daily_blog_supabase()
    generator = BlogGenerator(mock_sb)
    valid_content = (
        "生技團隊在既有核心系統外疊加事件驅動中介層時，應以 SSOT 主從劃分搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列，"
        "避免點對點 Cron 互寫造成雙寫衝突與靜默失敗。若團隊尚未釐清客戶主檔寫入權限，則不建議急著導入自動化。"
        "企業在導入可稽核中介層時，應先盤點資料流與失敗重試規範，確保前線團隊能穩定追蹤每筆同步狀態。" * 5
    )
    fake_response = SimpleNamespace(
        text=json.dumps(
            {
                "title": "Market Daily",
                "content": valid_content,
                "excerpt": "Summary",
                "key_points": ["Point 1", "Point 2"],
                "used_references": ["Acme"],
            },
            ensure_ascii=False,
        )
    )
    mock_send_card = AsyncMock(return_value=True)

    rag_hit = (True, {"results": [{"id": "c-2", "content": "生技跨系統實測紀錄", "metadata": {"source_id": "git-case-ok02"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_hit)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", new=AsyncMock(return_value=fake_response)),
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS"),
        patch.object(generator, "_evaluate_eeat_judge", new=AsyncMock(return_value=(88, []))),
        patch.object(generator, "execute_query", side_effect=[(True, {"data": []}), (True, {"data": [{"id": "post-uuid-1"}]})]),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_send_card),
    ):
        res = await generator.draft_daily_market_report_physical("task-1", {"description": "Leads"})

    assert res.startswith("Successfully")
    mock_send_card.assert_awaited_once()
    card_kwargs = mock_send_card.await_args.kwargs
    assert card_kwargs["post_id"] == "post-uuid-1"
    assert card_kwargs["title"] == "Market Daily"
    assert card_kwargs["excerpt"] == "Summary"
    assert card_kwargs["content"] == valid_content
    assert card_kwargs["ai_score"] == 88
    assert card_kwargs["key_points"] == ["Point 1", "Point 2"]
    assert card_kwargs["used_references"] == ["Acme"]
    assert card_kwargs["image_url"].startswith("https://")


@pytest.mark.asyncio
async def test_draft_daily_market_report_physical_skips_duplicate_same_day() -> None:
    mock_sb = make_daily_blog_supabase()
    generator = BlogGenerator(mock_sb)
    mock_llm = AsyncMock()

    with (
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", new=mock_llm),
        patch.object(generator, "execute_query", return_value=(True, {"data": [{"id": "existing-post-1"}]})),
    ):
        res = await generator.draft_daily_market_report_physical("task-dup", {"description": "Leads"})

    assert "Skipped duplicate" in res
    assert "existing-post-1" in res
    mock_llm.assert_not_awaited()


@pytest.mark.asyncio
async def test_telegram_blog_approval_callbacks() -> None:
    from src.server.schemas.settings import NotificationConfig
    from src.server.services.guardrail_service import GuardrailService
    from src.server.services.system.telegram_blog_handlers import (
        build_blog_card_payload,
        handle_blog_callback_query,
        is_blog_callback,
    )

    assert is_blog_callback("bg_ok:post-123") is True
    assert is_blog_callback("bg_no:post-123") is True
    assert is_blog_callback("bg_exp:post-123") is True
    assert is_blog_callback("approve:post-123") is False

    flags = GuardrailService.find_red_flags("急需 Decisions API 並附上求職建議")
    assert flags == ["Decisions API", "求職"]

    payload = build_blog_card_payload(
        "post-123",
        "Market Daily",
        "Short excerpt",
        "chat-1",
        ai_score=85,
        word_count=1114,
        key_points=["重點一", "重點二"],
        used_references=["Acme"],
        red_flags=flags,
        preview_url="https://telegra.ph/test-12-02",
        edit_url="https://example.test/brand",
    )
    assert payload["parse_mode"] == "HTML"
    assert payload["disable_web_page_preview"] is True
    assert "紅旗檢查" in payload["text"]
    assert "<blockquote>" in payload["text"] and "重點一" in payload["text"]
    kb = payload["reply_markup"]["inline_keyboard"]
    assert kb[0][0]["url"] == "https://telegra.ph/test-12-02"
    assert kb[0][1]["url"] == "https://example.test/brand"
    assert kb[1][0]["callback_data"] == "bg_ok:post-123"

    post_api_fn = AsyncMock(return_value={"ok": True})
    mock_process = AsyncMock(return_value=True)
    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=MagicMock()),
        patch("src.server.services.marketing.content_handler.ApprovalManager.process_approval", mock_process),
    ):
        res = await handle_blog_callback_query(
            action_raw="bg_ok",
            post_id="post-123",
            chat_id="chat-1",
            callback_id="cb-1",
            config=NotificationConfig(),
            post_api_fn=post_api_fn,
        )

    assert res["status"] == "processed"
    mock_process.assert_awaited_once_with(
        item_type="blog", item_id="post-123", action="approve", notes="Approved via Telegram"
    )


@pytest.mark.asyncio
async def test_telegram_blog_expand_and_telegraph_degradation() -> None:
    from src.server.schemas.settings import NotificationConfig
    from src.server.services.system.telegram_blog_handlers import handle_blog_callback_query
    from src.server.services.system.telegram_bot_gateway import TelegramBotGateway

    post_api_fn = AsyncMock(return_value={"ok": True})
    mock_sb = MagicMock()
    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=mock_sb),
        patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": [{"title": "Title A", "content": "Paragraph 1\nParagraph 2"}]}),
        ),
    ):
        exp_res = await handle_blog_callback_query(
            action_raw="bg_exp",
            post_id="post-123",
            chat_id="chat-1",
            callback_id="cb-2",
            config=NotificationConfig(),
            post_api_fn=post_api_fn,
        )
    assert exp_res["status"] == "processed"
    assert exp_res["chunks"] == 1
    assert "Paragraph 1" in post_api_fn.await_args_list[-1].args[1]["text"]

    # Telegraph failure must degrade gracefully and still send card
    gw = TelegramBotGateway()
    cfg = NotificationConfig(
        TELEGRAM_TOKEN="t",
        TELEGRAM_TO="10001",
        TELEGRAPH_ACCESS_TOKEN="tg-token",
    )
    with (
        patch.object(gw, "get_config", new=AsyncMock(return_value=cfg)),
        patch(
            "src.server.services.system.telegram_bot_gateway.create_telegraph_preview",
            new=AsyncMock(return_value=None),
        ),
        patch.object(gw, "_post_telegram_api", new=AsyncMock(return_value={"ok": True})) as mock_post,
    ):
        ok = await gw.send_blog_approval_card("post-1", "Clean B2B Title", "Summary", content="Clean body", ai_score=80)
    assert ok is True
    assert mock_post.await_args.args[1]["disable_web_page_preview"] is True

