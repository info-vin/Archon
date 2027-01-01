"""Tests for P75-20270101 A & B: persistent daily candidate idempotency, unknown side-effects, cross-round stats, and dispatcher outcome contracts."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.repositories.blog_daily_receipt_repository import (
    DAILY_CANDIDATE_RECEIPTS_TABLE,
    build_candidate_key,
    claim_daily_candidate,
)
from src.server.services.agents.dispatcher import DailyMarketReportStrategy, DraftFromLeadsStrategy
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.projects.task_service import TaskService
from src.server.services.shared_constants import AgentUUIDs
from tests.fake_query import FakeSupabase, QueryChain, ScriptedQuery
from tests.helpers.daily_blog_fakes import InMemoryDailyReceiptStore, make_daily_blog_supabase


def _pad(core: str, target_len: int = 620) -> str:
    filler = "企業在既有核心系統外疊加可稽核中介層時，應先盤點資料主權與例外處理流程，確保前線團隊能穩定追蹤每筆同步狀態。"
    text = core
    while len(text) < target_len:
        text += "\n" + filler
    return text


def _low_draft_json(company: str) -> str:
    return json.dumps(
        {"title": f"{company}一般觀察", "content": _pad(f"{company}面臨數位斷層，建議整合流程。"), "excerpt": "摘要"},
        ensure_ascii=False,
    )


def _high_draft_json(company: str) -> str:
    body = _pad(
        f"{company}採用 API 閘道、權限隔離、冪等鍵與 DLQ 死信佇列整合既有系統，保留核心不汰換。"
        "實測案例上線紀錄顯示異常顯著下降。若每月異常低於十筆或缺乏資料負責人，則不建議急著導入自動化。"
    )
    return json.dumps({"title": f"{company}跨系統整合實務", "content": body, "excerpt": "架構摘要"}, ensure_ascii=False)


def _rag_hit(source_id: str = "git-case-2e942564", content: str = "實測跨系統同步案例紀錄") -> tuple[bool, dict]:
    return (True, {"results": [{"id": "c-1", "content": content, "metadata": {"source_id": source_id}}]})


def _usage_resp(text: str, model: str | None = None) -> SimpleNamespace:
    eff_model = model or SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1]
    return SimpleNamespace(
        text=text, model_version=eff_model, usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=120)
    )


@pytest.mark.asyncio
async def test_timeout_reclaim_reentry_skips_saved_candidate_completes_remaining_and_tracks_cross_round_stats() -> None:
    """A: Round 1 saves candidate 0 as draft; timeout reclaim Round 2 skips candidate 0 (0 LLM/insert/bill) and completes candidate 1."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]

    cand_a = {"lead_id": "lead-f977aee8", "company_name": "企業A", "description": "企業A整合需求"}
    cand_b = {"lead_id": "lead-34704f", "company_name": "曜越", "description": "曜越整合需求"}
    task_round1 = {"title": "Daily Market Intelligence", "description": "A", "metadata": {"candidate_leads": [cand_a]}}
    task_round2 = {"title": "Daily Market Intelligence", "description": "A+B", "metadata": {"candidate_leads": [cand_a, cand_b]}}

    low_a = _usage_resp(_low_draft_json("企業A"))
    low_b = _usage_resp(_low_draft_json("曜越"))
    mock_llm = AsyncMock(side_effect=[low_a, low_a, low_b, low_b])
    mock_tg = AsyncMock(return_value=True)
    mock_usage = AsyncMock()

    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", mock_usage),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg),
    ):
        msg1 = await gen.draft_daily_market_report_physical("task-147f4530", task_round1)
        assert "held 1 draft(s)" in msg1
        assert mock_llm.await_count == 2
        assert len(store.blog_posts) == 1
        assert mock_tg.await_count == 1
        assert mock_usage.await_count == 2

        # Round 2 re-entry: candidate 0 MUST NOT re-draft/rewrite/insert/bill; untouched candidate 1 MUST complete
        msg2 = await gen.draft_daily_market_report_physical("task-147f4530", task_round2)
        assert "across rounds (1 new, 1 reused; 2 total posts)" in msg2
        assert mock_llm.await_count == 4  # Only 2 new calls for candidate 1 (draft+rewrite)
        assert len(store.blog_posts) == 2
        assert mock_usage.await_count == 4
        assert gen.last_run_result["this_round"]["reused_existing"] == 1
        assert gen.last_run_result["this_round"]["held_below_gate"] == 1
        assert gen.last_run_result["cross_round"]["total_saved_posts"] == 2
        assert gen.last_run_result["cross_round"]["held_candidates"] == 2

        # Round 3 pure re-entry: 0 LLM, 0 inserts, 0 notifications, 0 billing
        msg3 = await gen.draft_daily_market_report_physical("task-147f4530", task_round2)
        assert "across rounds (0 new, 2 reused; 2 total posts)" in msg3
        assert mock_llm.await_count == 4
        assert len(store.blog_posts) == 2
        assert mock_tg.await_count == 2  # No third notification on pure re-entry
        assert mock_usage.await_count == 4


@pytest.mark.asyncio
async def test_concurrent_pending_claim_blocks_unknown_side_effect_without_blocking_untouched_candidate() -> None:
    """A: Concurrent/crashed pending receipt blocks re-drafting candidate 0 (23505), while untouched candidate 1 still finishes."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    # Simulate Worker 1 atomically holding candidate 0 in 'pending' state (in-flight or crashed mid-LLM)
    claim_state, _ = claim_daily_candidate(
        sb, task_id="task-race", candidate_key=build_candidate_key(0, "lead-1", "公司A"),
        candidate_index=0, lead_id="lead-1", company_name="公司A",
    )
    assert claim_state == "claimed"

    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    task_data = {
        "title": "Daily",
        "description": "fallback",
        "metadata": {
            "candidate_leads": [
                {"lead_id": "lead-1", "company_name": "公司A", "description": "公司A需求"},
                {"lead_id": "lead-2", "company_name": "公司B", "description": "公司B需求"},
            ]
        },
    }
    low_b = _usage_resp(_low_draft_json("公司B"))
    mock_llm = AsyncMock(side_effect=[low_b, low_b])
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", AsyncMock(return_value=True)),
    ):
        msg = await gen.draft_daily_market_report_physical("task-race", task_data)

    assert msg.startswith("Blocked Daily Market Intelligence")
    assert mock_llm.await_count == 2  # Only candidate 1 ran; candidate 0 was blocked with 0 LLM calls
    assert len(store.blog_posts) == 1
    assert store.blog_posts[0]["generation_metadata"]["lead_id"] == "lead-2"
    assert gen.last_run_result["outcome"] == "blocked_unknown_side_effect"
    assert gen.last_run_result["has_unknown_side_effect"] is True
    assert gen.last_run_result["usage_audit"]["usage_confirmed"] is False
    assert gen.last_run_result["usage_audit"]["known_cost_usd"] is None
    assert gen.last_run_result["this_round"]["blocked_unknown_side_effect"] == 1
    assert gen.last_run_result["this_round"]["held_below_gate"] == 1


@pytest.mark.asyncio
async def test_legacy_pre_migration_drafts_recognized_and_fail_closed_when_receipt_table_missing() -> None:
    """A: Legacy blog_posts rows without receipts are recognized (0 LLM); missing migration table fails closed (0 LLM/insert)."""
    # 1. Fail-closed BEFORE migration is applied (PGRST205 / 42P01)
    missing_table_err = RuntimeError(f"relation public.{DAILY_CANDIDATE_RECEIPTS_TABLE} does not exist (42P01)")
    sb_unapplied = make_daily_blog_supabase(fail_on_claim=missing_table_err)
    gen_unapplied = BlogGenerator(sb_unapplied)
    gen_unapplied._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    mock_llm_fail_closed = AsyncMock()
    mock_tg_fail_closed = AsyncMock()
    with (
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm_fail_closed),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg_fail_closed),
    ):
        msg_fc = await gen_unapplied.draft_daily_market_report_physical(
            "task-no-mig", {"title": "Daily", "description": "A", "metadata": {"candidate_leads": [{"lead_id": "l1", "company_name": "A", "description": "A"}]}}
        )
    assert msg_fc.startswith("Failed")
    assert gen_unapplied.last_run_result["outcome"] == "failed"
    assert gen_unapplied.last_run_result["reason"] == "daily_candidate_receipt_store_unavailable"
    mock_llm_fail_closed.assert_not_awaited()
    mock_tg_fail_closed.assert_not_awaited()
    sb_unapplied.blog_table.insert.assert_not_called()

    # 2. Legacy draft recognition (e.g. task 147f4530 already has ec00dc & 428d5b for lead f977aee8 before receipts existed)
    legacy_rows = [
        {"id": "ec00dc", "title": "首稿", "status": "draft", "ai_score": 66, "generation_metadata": {"task_id": "task-147f", "lead_id": "f977aee8", "company_name": "舊客A"}},
        {"id": "428d5b", "title": "重複稿", "status": "draft", "ai_score": 43, "generation_metadata": {"task_id": "task-147f", "lead_id": "f977aee8", "company_name": "舊客A"}},
    ]
    sb_legacy = make_daily_blog_supabase(legacy_posts=legacy_rows, record_inserted_posts=True)
    gen_legacy = BlogGenerator(sb_legacy)
    gen_legacy._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen_legacy._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    gen_legacy._evaluate_eeat_judge = AsyncMock(return_value=(90, []))  # type: ignore[method-assign]

    high_b = _usage_resp(_high_draft_json("新客B"))
    mock_llm_legacy = AsyncMock(return_value=high_b)
    mock_card = AsyncMock()
    td = {
        "title": "Daily",
        "description": "fallback",
        "metadata": {
            "candidate_leads": [
                {"lead_id": "f977aee8", "company_name": "舊客A", "description": "舊客A需求"},
                {"lead_id": "lead-new-b", "company_name": "新客B", "description": "新客B需求"},
            ]
        },
    }
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit(content="新客B實測跨系統同步案例紀錄"))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm_legacy),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_card),
    ):
        msg_leg = await gen_legacy.draft_daily_market_report_physical("task-147f", td)

    assert "Successfully" in msg_leg
    assert mock_llm_legacy.await_count == 1  # Only 新客B called LLM; 舊客A reconciled without LLM
    mock_card.assert_awaited_once()
    assert set(gen_legacy.last_run_result["cross_round"]["post_ids"]) >= {"ec00dc", "428d5b"}
    assert gen_legacy.last_run_result["candidates"][0]["legacy_reconciled"] is True


@pytest.mark.asyncio
@patch("src.server.services.projects.tasks.update_logic.sse_manager.broadcast", new_callable=AsyncMock)
@patch("src.server.services.marketing.content_handler.ContentHandler")
async def test_dispatcher_truthful_outcomes_no_fake_done_or_xp_and_task_service_accepts_failed(
    MockContentHandler: MagicMock, _mock_broadcast: AsyncMock
) -> None:
    """B: Real TaskService validates 'failed'; dispatcher distinguishes review/held/skip/blocked/failed and never awards XP on non-submitted outcomes."""
    assert TaskService(FakeSupabase()).validate_status("failed") == (True, "")

    cases = [
        ("submitted_for_review", "Successfully generated Daily Market Intelligence blog post.", {"outcome": "submitted_for_review", "usage_audit": {"usage_confirmed": True, "known_cost_usd": 0.002}}, "done", True, False),
        ("reused_review", "Skipped duplicate daily market report (existing task review post: p1).", {"outcome": "reused_review", "usage_audit": {"usage_confirmed": True, "known_cost_usd": 0.0, "cost_status": "zero_calls"}}, "done", False, False),
        ("held_below_gate", "Daily Market Intelligence held 2 draft(s) below quality gate.", {"outcome": "held_below_gate", "usage_audit": {"usage_confirmed": False, "known_cost_usd": None, "unconfirmed_reasons": ["missing_pricing:x"]}}, "review", False, True),
        ("skipped_no_evidence", "Skipped Daily Market Intelligence: no grounded evidence pack for 2 candidate(s) (0 drafts, 0 LLM calls).", {"outcome": "skipped_no_evidence", "usage_audit": {"usage_confirmed": True, "known_cost_usd": 0.0, "cost_status": "zero_calls"}}, "review", False, False),
        ("blocked_unknown_side_effect", "Blocked Daily Market Intelligence re-entry due to unknown side effect.", {"outcome": "blocked_unknown_side_effect", "usage_audit": {"usage_confirmed": False, "known_cost_usd": None, "unconfirmed_reasons": ["unknown_side_effect_blocked"]}}, "failed", False, True),
        ("failed", "Failed to draft daily market report: receipt store unavailable.", {"outcome": "failed", "reason": "daily_candidate_receipt_store_unavailable", "usage_audit": {"usage_confirmed": False, "known_cost_usd": None}}, "failed", False, False),
    ]

    for label, msg, run_res, expected_status, expect_xp, expect_held in cases:
        mock_handler = MockContentHandler.return_value
        mock_handler.blog_generator = MagicMock(last_skip_reasons=[], last_run_result=run_res)
        mock_handler.blog_generator.draft_daily_market_report_physical = AsyncMock(return_value=msg)

        svc = TaskService(supabase_client=FakeSupabase())
        svc.get_task = AsyncMock(return_value=(True, {"task": {"id": "t-b", "status": "doing", "metadata": {"existing": 1}}}))
        svc.save_agent_output = AsyncMock(return_value=(True, {}))
        svc.execute_query = ScriptedQuery({"archon_tasks": [(True, {"data": [{"id": "t-b", "status": expected_status}]})]})
        agent_svc = AsyncMock()

        with patch("src.server.services.projects.task_service.task_service", svc):
            await DailyMarketReportStrategy().execute("t-b", {"id": "t-b", "title": "Daily Market Intelligence"}, AgentUUIDs.MARKET_BOT, agent_svc)

        q = svc.execute_query.calls[-1]
        assert isinstance(q, QueryChain)
        upd = next(p for op, p in q.ops if op == "update" and isinstance(p, dict))
        assert upd["status"] == expected_status, f"{label}: expected {expected_status}, got {upd['status']}"
        assert upd["metadata"]["existing"] == 1
        assert upd["metadata"]["held_for_review"] is expect_held
        assert upd["metadata"]["blog_execution_result"]["outcome"] == label
        assert upd["metadata"]["usage_audit"] == run_res["usage_audit"]
        saved_payload = svc.save_agent_output.await_args.args[1]
        assert saved_payload["outcome"] == label and saved_payload["task_status"] == expected_status
        if expect_xp:
            agent_svc._award_agent_xp.assert_awaited_once()
        else:
            agent_svc._award_agent_xp.assert_not_awaited()

    # DraftFromLeadsStrategy: unscored drafts held as 'review' (no XP) & 0-draft failure marked 'failed' (no XP)
    for d_msg, d_res, exp_st in [
        ("Successfully generated 1 blog drafts from 1 leads (skipped 0 without evidence).", {"outcome": "held_below_gate", "drafts_created": 1, "usage_audit": {"usage_confirmed": False, "known_cost_usd": None}}, "review"),
        ("Failed draft_from_leads: generated 0 blog drafts from 1 lead(s).", {"outcome": "failed", "drafts_created": 0}, "failed"),
    ]:
        mock_handler = MockContentHandler.return_value
        mock_handler.blog_generator = MagicMock(last_skip_reasons=[], last_run_result=d_res)
        mock_handler.draft_from_leads_physical = AsyncMock(return_value=d_msg)
        svc = TaskService(supabase_client=FakeSupabase())
        svc.get_task = AsyncMock(return_value=(True, {"task": {"id": "t-l", "status": "doing", "metadata": {"lead_ids": ["l1"]}}}))
        svc.save_agent_output = AsyncMock(return_value=(True, {}))
        svc.execute_query = ScriptedQuery({"archon_tasks": [(True, {"data": [{"id": "t-l", "status": exp_st}]})]})
        agent_svc = AsyncMock()
        with patch("src.server.services.agents.dispatcher.task_service", svc):
            await DraftFromLeadsStrategy().execute("t-l", {"id": "t-l", "title": "AI Draft from Leads", "metadata": {"lead_ids": ["l1"]}}, AgentUUIDs.MARKET_BOT, agent_svc)
        q = svc.execute_query.calls[-1]
        assert isinstance(q, QueryChain)
        upd = next(p for op, p in q.ops if op == "update" and isinstance(p, dict))
        assert upd["status"] == exp_st
        agent_svc._award_agent_xp.assert_not_awaited()


@pytest.mark.asyncio
async def test_r2_notification_failure_mixed_pending_reentry_and_cross_round_usage_preservation() -> None:
    """r2 #3/#4: Approval card False/exception blocks submitted/XP & no resend; same-day review does not swallow task re-entry; cross-round usage preserved; runner error keeps prior details."""
    from src.server.services.marketing.blog_daily_outcomes import resolve_blog_strategy_outcome

    task = {"title": "Daily", "description": "test", "metadata": {"candidate_leads": [{"lead_id": "lead-a", "company_name": "曜越", "description": "- **曜越** (產業: 科技 | Score: 95)"}]}}

    def _make_gen(sb: MagicMock, *, judge_score: int | None = 95) -> BlogGenerator:
        g = BlogGenerator(sb)
        g._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
        if judge_score is not None:
            g._evaluate_eeat_judge = AsyncMock(return_value=(judge_score, []))  # type: ignore[method-assign]
        return g

    # 1. Approval card returns False -> review_saved_notify_failed (no XP); Round 2 re-entry NOT swallowed by same-day review check, no resend, usage_audit keeps Round 1 unknown usage
    gen = _make_gen(make_daily_blog_supabase(record_inserted_posts=True))
    card_false = AsyncMock(return_value=False)
    llm_ok = AsyncMock(return_value=_usage_resp(_high_draft_json("曜越")))
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit(content="曜越實測跨系統同步案例紀錄"))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", llm_ok),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", card_false),
    ):
        m1, m2 = await gen.draft_daily_market_report_physical("task-notif-fail", task), None
        r1 = gen.last_run_result
        m2 = await gen.draft_daily_market_report_physical("task-notif-fail", task)
        r2 = gen.last_run_result

    assert r1["outcome"] == "review_saved_notify_failed" and "notification failed" in m1
    assert resolve_blog_strategy_outcome(m1, r1, [])["award_xp"] is False and resolve_blog_strategy_outcome(m1, r1, [])["task_status"] == "review"
    assert r2["outcome"] == "review_saved_notify_failed" and card_false.await_count == 1 and llm_ok.await_count == 1 and "not re-sent" in (m2 or "")
    assert r2["this_round_usage"]["total_calls"] == 0 and r2["this_round_usage"]["cost_status"] == "zero_calls"
    assert r2["usage_audit"]["total_calls"] == 1 and r2["usage_audit"]["usage_confirmed"] is False and r2["usage_audit"]["known_cost_usd"] is None
    assert "missing_usage_record" in r2["usage_audit"]["unconfirmed_reasons"]

    # 2. Approval card raises TimeoutError -> review_saved_notify_unknown (status=failed, no XP, no resend on re-entry)
    gen_exc = _make_gen(make_daily_blog_supabase(record_inserted_posts=True))
    card_exc = AsyncMock(side_effect=TimeoutError("tg timeout"))
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit(content="曜越實測跨系統同步案例紀錄"))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=_usage_resp(_high_draft_json("曜越")))),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", card_exc),
    ):
        me1 = await gen_exc.draft_daily_market_report_physical("task-notif-exc", task)
        re1 = gen_exc.last_run_result
        me2 = await gen_exc.draft_daily_market_report_physical("task-notif-exc", task)
        re2 = gen_exc.last_run_result
    assert re1["outcome"] == "review_saved_notify_unknown" and re1["has_unknown_side_effect"] is True
    assert resolve_blog_strategy_outcome(me1, re1, [])["award_xp"] is False and resolve_blog_strategy_outcome(me1, re1, [])["task_status"] == "failed"
    assert re2["outcome"] == "review_saved_notify_unknown" and card_exc.await_count == 1 and "unknown" in me2

    # 3. Mixed pending candidate 0 + review candidate 1 -> partial_review_with_unknown_side_effect (NO XP!)
    sb_mix = make_daily_blog_supabase(record_inserted_posts=True)
    claim_daily_candidate(sb_mix, task_id="task-mix", candidate_key=build_candidate_key(0, "lead-0", "甲公司"), candidate_index=0, lead_id="lead-0", company_name="甲公司")
    gen_mix = _make_gen(sb_mix)
    mix_task = {"title": "Daily", "description": "mix", "metadata": {"candidate_leads": [
        {"lead_id": "lead-0", "company_name": "甲公司", "description": "- **甲公司** (產業: 科技 | Score: 80)"},
        {"lead_id": "lead-1", "company_name": "曜越", "description": "- **曜越** (產業: 科技 | Score: 95)"},
    ]}}
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit(content="曜越實測跨系統同步案例紀錄"))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=_usage_resp(_high_draft_json("曜越")))),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", AsyncMock(return_value=True)),
    ):
        mm = await gen_mix.draft_daily_market_report_physical("task-mix", mix_task)
    assert gen_mix.last_run_result["outcome"] == "partial_review_with_unknown_side_effect" and gen_mix.last_run_result["has_unknown_side_effect"] is True
    assert resolve_blog_strategy_outcome(mm, gen_mix.last_run_result, [])["award_xp"] is False

    # 4. Mid-run exception after candidate 0 ran MUST preserve candidate_reports and pre-error usage (not wipe to [])
    gen_err = _make_gen(make_daily_blog_supabase(record_inserted_posts=True), judge_score=None)
    err_task = {"title": "Daily", "description": "err", "metadata": {"candidate_leads": [
        {"lead_id": "lead-0", "company_name": "甲公司", "description": "- **甲公司** (產業: 科技 | Score: 80)"},
        {"lead_id": "lead-1", "company_name": "乙公司", "description": "- **乙公司** (產業: 科技 | Score: 80)"},
    ]}}
    orig_claim, call_n = claim_daily_candidate, {"n": 0}

    def _claim_fail_second(*a, **kw):  # type: ignore[no-untyped-def]
        call_n["n"] += 1
        if call_n["n"] == 2:
            raise RuntimeError("transient db crash on candidate 2")
        return orig_claim(*a, **kw)

    low_a = _usage_resp(_low_draft_json("甲公司"))
    with (
        patch("src.server.services.marketing.blog_daily_runner.claim_daily_candidate", side_effect=_claim_fail_second),
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit(content="甲公司實測紀錄"))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[low_a, low_a])),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
    ):
        me = await gen_err.draft_daily_market_report_physical("task-mid-err", err_task)
    assert me.startswith("Failed") and len(gen_err.last_run_result["candidates"]) == 1
    assert gen_err.last_run_result["this_round_usage"]["total_calls"] == 2
    assert gen_err.last_run_result["usage_audit"]["known_input_tokens"] == 400 and gen_err.last_run_result["usage_audit"]["usage_confirmed"] is False
