import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.agents.dispatcher import DailyMarketReportStrategy, agent_dispatcher
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.shared_constants import AgentUUIDs
from tests.helpers.daily_blog_fakes import make_daily_blog_supabase


@pytest.mark.asyncio
async def test_dispatcher_routes_to_daily_market_report_strategy():
    """Verify that AgentDispatcher routes 'Daily Market Intelligence' tasks to DailyMarketReportStrategy."""
    task_data = {
        "title": "Daily Market Intelligence (2026-08-26)",
        "description": "Some description"
    }
    strategy = agent_dispatcher.get_strategy(AgentUUIDs.MARKET_BOT, task_data)
    assert isinstance(strategy, DailyMarketReportStrategy)

@pytest.mark.asyncio
@patch("src.server.services.marketing.content_handler.ContentHandler")
@patch("src.server.services.projects.task_service.task_service", new_callable=AsyncMock)
async def test_daily_market_report_strategy_execute_success(mock_task_service, MockContentHandler):
    """Verify that DailyMarketReportStrategy executes the handler and updates task."""
    mock_handler_instance = MockContentHandler.return_value
    mock_handler_instance.blog_generator = MagicMock()
    mock_handler_instance.blog_generator.draft_daily_market_report_physical = AsyncMock(return_value="Success msg")
    mock_task_service.update_task.return_value = (True, {"task": {"id": "test-task-123", "status": "done"}})
    mock_task_service.save_agent_output.return_value = (True, {})

    mock_agent_service = AsyncMock()

    strategy = DailyMarketReportStrategy()
    task_id = "test-task-123"
    task_data = {"id": task_id, "title": "Daily Market Intelligence"}

    await strategy.execute(task_id, task_data, AgentUUIDs.MARKET_BOT, mock_agent_service)

    mock_handler_instance.blog_generator.draft_daily_market_report_physical.assert_awaited_once_with(task_id, task_data)
    mock_task_service.update_task.assert_awaited_once()
    upd_task_id, upd_fields = mock_task_service.update_task.await_args.args
    assert upd_task_id == task_id
    assert upd_fields["status"] == "done"
    assert upd_fields["metadata"]["blog_execution_result"]["outcome"] == "submitted_for_review"
    assert upd_fields["metadata"]["held_for_review"] is False
    mock_agent_service._award_agent_xp.assert_awaited_once_with(AgentUUIDs.MARKET_BOT, task_data, "Success msg")

@pytest.mark.asyncio
@patch("src.server.services.marketing.blog_generator.genai.Client")
@patch("src.server.services.credential_service.credential_service.get_credential", new_callable=AsyncMock)
@patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt")
async def test_blog_generator_draft_daily_market_report_physical(mock_get_prompt, mock_get_credential, MockGenaiClient):
    """Verify physical execution inserts a blog post via supabase."""
    # Setup mocks
    mock_get_credential.return_value = "fake-api-key"
    mock_get_prompt.return_value = "Fake prompt"

    mock_client_instance = MockGenaiClient.return_value
    mock_generate = AsyncMock()
    mock_response = MagicMock()
    valid_content = (
        "面對跨系統資料斷層，企業應以 SSOT 主從劃分搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列建立可稽核中介層，"
        "避免點對點 Cron 互寫造成雙寫衝突。若團隊尚未釐清主檔寫入權限，則不建議急著導入自動化。"
        "團隊在推進流程整合時，應先確立例外重試與監控告警機制，確保資料流穩定。" * 5
    )
    mock_response.text = json.dumps(
        {"title": "Test Report", "content": valid_content, "excerpt": "Test"},
        ensure_ascii=False,
    )
    mock_generate.return_value = mock_response
    mock_client_instance.aio.models.generate_content = mock_generate

    mock_supabase = make_daily_blog_supabase()
    mock_table = mock_supabase.blog_table

    # Route execute_query by real query type: select returns no existing posts, insert returns generated id
    def _fake_execute_query(query, error_context: str = ""):
        res = query.execute()
        return True, {"data": list(res.data or [])}

    generator = BlogGenerator(mock_supabase)
    mock_notify_card = AsyncMock(return_value=True)
    mock_tg_send = AsyncMock()
    mock_rag_cls = MagicMock()
    mock_librarian_cls = MagicMock()

    rag_hit = (True, {"results": [{"id": "c-1", "content": "實測整合紀錄", "metadata": {"source_id": "git-case-12345678"}}]})
    mock_rag_cls.return_value.perform_rag_query = AsyncMock(return_value=rag_hit)
    mock_librarian_cls.return_value.get_style_constraints = AsyncMock(return_value="")
    with (
        patch("src.server.services.search.rag_service.RAGService", mock_rag_cls),
        patch("src.server.services.librarian_service.LibrarianService", mock_librarian_cls),
        patch.object(generator, "execute_query", side_effect=_fake_execute_query),
        patch.object(generator, "_evaluate_eeat_judge", AsyncMock(return_value=(88, []))),
        patch.object(generator, "_resolve_cover_url", AsyncMock(return_value="https://example.test/cover.png")),
        patch(
            "src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card",
            mock_notify_card,
        ),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg_send),
    ):
        task_data = {
            "title": "Daily Market Intelligence (Test)",
            "description": "Raw data goes here",
        }
        result = await generator.draft_daily_market_report_physical("task-123", task_data)

        assert "Successfully generated" in result

        # Verify LLM was called
        mock_generate.assert_awaited_once()
        args, kwargs = mock_generate.call_args
        assert "Raw data goes here" in kwargs["contents"]

        # Verify db select (no existing post) and insert (with returned id)
        mock_supabase.table.assert_any_call("blog_posts")
        mock_table.select.assert_called()
        mock_table.insert.assert_called_once()
        insert_payload = mock_table.insert.call_args[0][0]
        assert insert_payload["title"] == "Test Report"
        assert insert_payload["content"] == valid_content
        assert insert_payload["status"] == "review"

        # Verify returned post id and isolated approval-card notification
        assert generator.last_run_result["outcome"] == "submitted_for_review"
        assert generator.last_run_result["candidates"][0]["blog_post_id"] == "post-1"
        assert generator.last_run_result["candidates"][0]["notification_status"] == "sent"
        mock_notify_card.assert_awaited_once()
        assert mock_notify_card.await_args is not None
        assert mock_notify_card.await_args.kwargs["post_id"] == "post-1"
        assert mock_notify_card.await_args.kwargs["title"] == "Test Report"
        mock_tg_send.assert_not_awaited()
