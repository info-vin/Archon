"""Case B isolated tests: Bob daily market report interruption gaps, timeouts, cancellation, diagnostics, and safe recovery."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.repositories.blog_daily_receipt_repository import (
    build_candidate_key,
    claim_daily_candidate,
)
from src.server.services.llm.gemini_client import generate_content_with_fallback
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.system.worker_service import WorkerService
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


def _rag_hit(source_id: str = "git-case-2e942564", content: str = "實測跨系統同步案例紀錄") -> tuple[bool, dict]:
    return (True, {"results": [{"id": "c-1", "content": content, "metadata": {"source_id": source_id}}]})


def _usage_resp(text: str) -> SimpleNamespace:
    eff_model = SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1]
    return SimpleNamespace(
        text=text, model_version=eff_model, usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=120)
    )


@pytest.mark.asyncio
async def test_case_b_gemini_client_timeout_never_retries_or_rotates_keys_while_safe_errors_fallback() -> None:
    """TimeoutError with 2 keys & default retries MUST issue exactly 1 SDK call (no retry, no key fallback); safe key error still falls back."""
    calls: list[str] = []

    class _SlowClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

        async def _gen(self, **_kwargs: object) -> object:
            calls.append(self.api_key)
            await asyncio.sleep(1.0)
            return None

    for retries in (0, 2):
        calls.clear()
        with pytest.raises(TimeoutError):
            await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents="hello",
                candidate_keys=["key-1", "key-2"],
                max_retries=retries,
                initial_delay=0.01,
                client_cls=_SlowClient,
                timeout_secs=0.01,
            )
        assert calls == ["key-1"], f"max_retries={retries}: expected single call on key-1, got {calls}"

    # Safe non-timeout failure on key-1 MUST still fall back to key-2
    fallback_calls: list[str] = []

    class _SafeFallbackClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

        async def _gen(self, **_kwargs: object) -> object:
            fallback_calls.append(self.api_key)
            if self.api_key == "key-1":
                raise RuntimeError("API_KEY_INVALID")
            return SimpleNamespace(text="ok-from-key-2")

    resp = await generate_content_with_fallback(
        model=SYSTEM_MODELS["DEFAULT_TEXT"],
        contents="hello",
        candidate_keys=["key-1", "key-2"],
        client_cls=_SafeFallbackClient,
        timeout_secs=1.0,
    )
    assert resp.text == "ok-from-key-2"
    assert fallback_calls == ["key-1", "key-2"]


@pytest.mark.asyncio
async def test_case_b_bob_draft_and_rewrite_timeout_never_retries_or_rotates_key() -> None:
    """Real Bob draft & rewrite paths with 2 keys and default retries must make 1 call per timed-out stage and close with unknown cost."""
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-to", "company_name": "逾時企業", "description": "逾時企業需求"}]},
    }
    low_resp = _usage_resp(_low_draft_json("逾時企業"))
    seen_keys: list[str] = []

    class _TimeoutOnNthClient:
        fail_on_call = 1

        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

        async def _gen(self, **_kwargs: object) -> object:
            seen_keys.append(self.api_key)
            if len(seen_keys) == self.fail_on_call:
                await asyncio.sleep(1.0)
            return low_resp

    orig_gen = generate_content_with_fallback

    async def _fast_timeout_gen(**kw: object) -> object:
        return await orig_gen(**kw, timeout_secs=0.01)  # type: ignore[arg-type]

    # 1. Draft stage timeout -> 1 SDK call total, no retry, no key-2
    store1 = InMemoryDailyReceiptStore()
    gen1 = BlogGenerator(make_daily_blog_supabase(store=store1, record_inserted_posts=True))
    gen1._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    _TimeoutOnNthClient.fail_on_call = 1
    seen_keys.clear()
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1", "k2"])),
        patch("src.server.services.marketing.blog_generator.genai.Client", _TimeoutOnNthClient),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", side_effect=_fast_timeout_gen),
    ):
        await gen1.draft_daily_market_report_physical("task-bob-draft-to", task)
    assert seen_keys == ["k1"]
    r_d = store1.receipts[("task-bob-draft-to", "lead:lead-to")]
    assert r_d["status"] == "failed" and r_d["has_unknown_side_effect"] is True and r_d["usage_summary"]["known_cost_usd"] is None

    # 2. Rewrite stage timeout -> draft (call #1) succeeds, rewrite (call #2) times out -> 2 SDK calls total, no key-2
    store2 = InMemoryDailyReceiptStore()
    gen2 = BlogGenerator(make_daily_blog_supabase(store=store2, record_inserted_posts=True))
    gen2._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    _TimeoutOnNthClient.fail_on_call = 2
    seen_keys.clear()
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1", "k2"])),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.marketing.blog_generator.genai.Client", _TimeoutOnNthClient),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", side_effect=_fast_timeout_gen),
    ):
        await gen2.draft_daily_market_report_physical("task-bob-rw-to", task)
    assert seen_keys == ["k1", "k1"]
    r_rw = store2.receipts[("task-bob-rw-to", "lead:lead-to")]
    assert r_rw["status"] == "failed" and r_rw["has_unknown_side_effect"] is True and r_rw["usage_summary"]["total_calls"] == 2 and r_rw["usage_summary"]["known_cost_usd"] is None


@pytest.mark.asyncio
async def test_case_b_pre_llm_post_llm_and_cancelled_error_close_receipt_with_diagnostics_and_preserve_usage() -> None:
    """Exceptions outside LLM try-block (evidence, cover_url) and asyncio.CancelledError must never leave opaque pending rows or drop usage."""
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-b1", "company_name": "測試企業", "description": "測試企業需求"}]},
    }

    # 1. Pre-LLM error during collect_grounded_research_evidence
    store1 = InMemoryDailyReceiptStore()
    sb1 = make_daily_blog_supabase(store=store1, record_inserted_posts=True)
    gen1 = BlogGenerator(sb1)
    gen1._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    with patch(
        "src.server.services.marketing.blog_daily_runner.collect_grounded_research_evidence",
        AsyncMock(side_effect=RuntimeError("rag exploded")),
    ):
        await gen1.draft_daily_market_report_physical("task-pre-llm", task)

    r1 = store1.receipts[("task-pre-llm", "lead:lead-b1")]
    assert r1["status"] == "failed"
    assert r1["has_unknown_side_effect"] is True
    assert any("evidence_collection" in str(x) for x in (r1.get("reasons") or []))
    assert r1.get("usage_summary", {}).get("usage_confirmed") is False
    assert r1.get("usage_summary", {}).get("known_cost_usd") is None

    # 2. Post-LLM error during _resolve_cover_url MUST close receipt AND preserve LLM usage_meta!
    store2 = InMemoryDailyReceiptStore()
    sb2 = make_daily_blog_supabase(store=store2, record_inserted_posts=True)
    gen2 = BlogGenerator(sb2)
    gen2._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen2._resolve_cover_url = AsyncMock(side_effect=RuntimeError("storage boom"))  # type: ignore[method-assign]
    low = _usage_resp(_low_draft_json("測試企業"))
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[low, low])),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
    ):
        await gen2.draft_daily_market_report_physical("task-post-llm", task)

    r2 = store2.receipts[("task-post-llm", "lead:lead-b1")]
    assert r2["status"] == "failed"
    assert r2["has_unknown_side_effect"] is True
    assert any("cover_resolution" in str(x) for x in (r2.get("reasons") or []))
    assert r2.get("usage_summary", {}).get("total_calls") == 2
    assert r2.get("usage_summary", {}).get("known_input_tokens") == 400
    assert r2.get("usage_summary", {}).get("known_cost_usd") is None

    # 3. asyncio.CancelledError mid-LLM MUST persist interrupted diagnostics & re-raise CancelledError!
    store3 = InMemoryDailyReceiptStore()
    sb3 = make_daily_blog_supabase(store=store3, record_inserted_posts=True)
    gen3 = BlogGenerator(sb3)
    gen3._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=asyncio.CancelledError())),
    ):
        with pytest.raises(asyncio.CancelledError):
            await gen3.draft_daily_market_report_physical("task-cancelled", task)

    r3 = store3.receipts[("task-cancelled", "lead:lead-b1")]
    assert r3["status"] == "failed"
    assert r3["has_unknown_side_effect"] is True
    assert any("CancelledError" in str(x) for x in (r3.get("reasons") or []))
    assert any("llm_draft" in str(x) for x in (r3.get("reasons") or []))


@pytest.mark.asyncio
async def test_case_b_stale_pending_never_cleared_by_timeout_and_surfaces_traceable_diagnostics() -> None:
    """08:11 pending receipt re-entered at 09:18 (>60m later) MUST stay blocked (0 LLM/insert/notify, cost unknown) with traceable diagnostics."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    ck = build_candidate_key(0, "lead-0811", "晨間科技")
    claim_daily_candidate(sb, task_id="task-0811", candidate_key=ck, candidate_index=0, lead_id="lead-0811", company_name="晨間科技")
    # Simulate 08:11 timestamp (> 67 min old) with checkpoint stage from interrupted round 1
    stale_ts = (datetime.now(UTC) - timedelta(minutes=67)).isoformat()
    store.receipts[("task-0811", ck)]["created_at"] = stale_ts
    store.receipts[("task-0811", ck)]["updated_at"] = stale_ts
    store.receipts[("task-0811", ck)]["reasons"] = ["stage:llm_draft"]

    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    mock_llm = AsyncMock()
    mock_tg = AsyncMock()
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-0811", "company_name": "晨間科技", "description": "晨間科技需求"}]},
    }
    with (
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-0811", task)

    assert msg.startswith("Blocked Daily Market Intelligence")
    mock_llm.assert_not_awaited()
    mock_tg.assert_not_awaited()
    assert len(store.blog_posts) == 0
    # Pending row MUST NOT be cleared or reset!
    assert store.receipts[("task-0811", ck)]["status"] == "pending"
    assert store.receipts[("task-0811", ck)]["has_unknown_side_effect"] is True
    # Traceable diagnostics surfaced in last_run_result, cost strictly unknown (never $0)
    res = gen.last_run_result
    assert res["outcome"] == "blocked_unknown_side_effect"
    assert res["usage_audit"]["usage_confirmed"] is False
    assert res["usage_audit"]["known_cost_usd"] is None
    cand_rep = res["candidates"][0]
    assert cand_rep["diagnostics"]["receipt_status"] == "pending"
    assert cand_rep["diagnostics"]["last_stage"] == "llm_draft"
    assert cand_rep["diagnostics"]["receipt_updated_at"] == stale_ts


@pytest.mark.asyncio
async def test_case_b_worker_service_stop_cancels_and_drains_active_tasks() -> None:
    """WorkerService.stop() must cancel & await in-flight tasks so CancelledError cleanup runs cleanly."""
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def _slow_agent_task(task_id: str, agent_id: str, immediate: bool = False) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    stored_meta: dict[str, Any] = {"candidate_leads": [{"lead_id": "lead-w1", "company_name": "晨間科技"}]}
    update_calls: list[dict[str, Any]] = []

    async def _fake_get_task(task_id: str) -> tuple[bool, dict[str, Any]]:
        return True, {"task": {"id": task_id, "assignee_id": "market-bot", "metadata": dict(stored_meta)}}

    async def _fake_update_task(task_id: str, payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        if isinstance(payload.get("metadata"), dict):
            stored_meta.update(payload["metadata"])
        update_calls.append(dict(payload))
        return True, {"task": {"id": task_id, "status": payload.get("status"), "metadata": dict(stored_meta)}}

    with patch("src.server.services.settings_service.SettingsService.get_setting", return_value="5"):
        ws = WorkerService(max_concurrent_tasks=2)

    with (
        patch("src.server.services.system.worker_service.task_service.list_tasks", AsyncMock(return_value=(True, {"tasks": [{"id": "t-w1", "assignee_id": "market-bot"}]}))),
        patch("src.server.services.system.worker_service.task_service.get_task", AsyncMock(side_effect=_fake_get_task)),
        patch("src.server.services.system.worker_service.task_service.update_task", AsyncMock(side_effect=_fake_update_task)),
        patch("src.server.services.system.worker_service.global_throttler.wait_for_capacity", AsyncMock()),
        patch("src.server.services.system.worker_service.agent_service.run_agent_task", side_effect=_slow_agent_task),
        patch("src.server.services.settings_service.SettingsService.get_setting", return_value="lite"),
    ):
        await ws._process_queued_tasks()
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await ws.stop()

    assert cancelled.is_set(), "WorkerService.stop() must cancel and drain in-flight tasks"
    assert ws._active_task_ids == set()
    assert ws._active_tasks == set()
    assert len(update_calls) == 2
    assert update_calls[0]["metadata"]["worker_execution"]["last_stage"] == "claimed_processing"
    assert update_calls[1]["metadata"]["worker_execution"]["last_status"] == "cancelled"
    assert update_calls[0]["metadata"]["worker_execution"]["last_attempt_id"] == update_calls[1]["metadata"]["worker_execution"]["last_attempt_id"]


@pytest.mark.asyncio
async def test_case_b_pending_receipt_with_landed_post_carries_forward_usage_without_duplicate_draft_or_zero_cost() -> None:
    """When Round 1 crashed after blog_posts insert (leaving receipt pending), Round 2 reuses landed post (0 LLM/insert/notify) and preserves usage."""
    landed_post = {
        "id": "post-landed-1",
        "title": "晨間科技觀察",
        "status": "draft",
        "ai_score": 66,
        "generation_metadata": {
            "task_id": "task-landed",
            "lead_id": "lead-landed",
            "company_name": "晨間科技",
            "token_usage": {
                "usage_confirmed": False,
                "total_calls": 2,
                "known_input_tokens": 500,
                "known_output_tokens": 300,
                "known_cost_usd": None,
                "unconfirmed_reasons": ["missing_pricing:test"],
                "stages": [
                    {"stage": "draft", "request_id": "req-l1", "input_tokens": 250, "output_tokens": 150, "cost_usd": None, "usage_confirmed": False, "reason": "missing_pricing:test"},
                    {"stage": "rewrite", "request_id": "req-l2", "input_tokens": 250, "output_tokens": 150, "cost_usd": None, "usage_confirmed": False, "reason": "missing_pricing:test"},
                ],
            },
        },
    }
    store = InMemoryDailyReceiptStore(legacy_posts=[landed_post])
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    ck = build_candidate_key(0, "lead-landed", "晨間科技")
    claim_daily_candidate(sb, task_id="task-landed", candidate_key=ck, candidate_index=0, lead_id="lead-landed", company_name="晨間科技")

    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    mock_llm = AsyncMock()
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-landed", "company_name": "晨間科技", "description": "晨間科技需求"}]},
    }
    with patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm):
        msg = await gen.draft_daily_market_report_physical("task-landed", task)

    assert msg.startswith("Blocked Daily Market Intelligence")
    mock_llm.assert_not_awaited()
    assert len(store.blog_posts) == 1
    assert gen.last_run_result["cross_round"]["total_saved_posts"] == 1
    assert gen.last_run_result["usage_audit"]["total_calls"] == 2
    assert gen.last_run_result["usage_audit"]["known_input_tokens"] == 500
    assert gen.last_run_result["usage_audit"]["known_cost_usd"] is None
    assert gen.last_run_result["candidates"][0]["diagnostics"]["recovery_action"] == "reused_landed_post_with_unknown_side_effect"
