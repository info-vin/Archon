"""Cases B & R isolated tests: pre-audit draft checkpoint, single-consumer recovery, zero leakage, and read-only reconciliation."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.repositories.blog_daily_receipt_repository import build_candidate_key, claim_daily_candidate
from src.server.services.marketing.blog_daily_reconcile import reconcile_pending_candidate_evidence
from src.server.services.marketing.blog_generator import BlogGenerator
from tests.helpers.daily_blog_fakes import InMemoryDailyReceiptStore, make_daily_blog_supabase

_SECRET_DRAFT_MARKER = "CONFIDENTIAL_DRAFT_BODY_SHOULD_NEVER_LEAK_7749"


def _rich_draft_json(company: str, *, include_secret: bool = True) -> str:
    secret = f" {_SECRET_DRAFT_MARKER}" if include_secret else ""
    body = (
        f"## {company} 系統架構觀察\n\n"
        f"依據參考工程案例實測，{company}在導入跨系統治理與自動化流程前，應先評估現有資料流瓶頸與維運人力配置。{secret}\n\n"
        "### 不適用時機與維護代價\n"
        "若團隊尚未建立單一資料表結構或每週人工重複操作低於 2 小時，則可暫緩導入，避免增加額外維運負擔與錯誤排查成本。\n\n"
        "### 架構對照\n"
        "![架構圖](https://example.com/arch.png)\n\n"
        "| 階段 | 檢查重點 | 風險邊界 |\n|---|---|---|\n| 第一階段 | 盤點欄位與權限 | 避免跨庫寫入 |\n| 第二階段 | 導入回執防重 | 禁止重複扣費 |\n\n"
        "實務上應以小範圍唯讀對帳先行驗證，確認可回滾與可稽核後再逐步放量。"
        "此外，管理團隊應先界定每週人工複核工時上限與異常回退規則，避免在缺乏基準指標的情況下盲目擴大自動化範圍，"
        "唯有透過逐筆可驗證的稽核紀錄、明確的成本上限與獨立驗收流程，才能讓跨系統協作長期穩定運轉並降低後續維護成本。"
    )
    return json.dumps({"title": f"{company} 架構治理實測觀察", "content": body, "excerpt": "摘要"}, ensure_ascii=False)


def _low_draft_json(company: str) -> str:
    body = f"{company} 簡短觀察。{_SECRET_DRAFT_MARKER}"
    return json.dumps({"title": f"{company} 簡短觀察", "content": body, "excerpt": "摘要"}, ensure_ascii=False)


def _usage_resp(text: str, *, in_tok: int = 4881, out_tok: int = 1205) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        model_version=SYSTEM_MODELS["GROUNDING_TEXT"],
        usage_metadata=SimpleNamespace(prompt_token_count=in_tok, candidates_token_count=out_tok),
    )


def _rag_hit() -> tuple[bool, dict]:
    return (True, {"results": [{"id": "c-1", "content": "實測跨系統同步案例紀錄", "metadata": {"source_id": "git-case-2e942564"}}]})


@pytest.mark.asyncio
async def test_case_b_persists_draft_checkpoint_before_audit_and_preserves_across_cancel_and_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Draft + usage persisted BEFORE score_and_rewrite_draft; preserved across CancelledError & failure; zero full-text leakage."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-b2", "company_name": "晨間科技", "description": "晨間科技需求"}]},
    }
    ck = build_candidate_key(0, "lead-b2", "晨間科技")

    seen_checkpoint_before_audit: dict[str, object] = {}

    async def _cancel_at_audit(*_args: object, **_kwargs: object) -> tuple:
        row = store.receipts[("task-b-cancel", ck)]
        seen_checkpoint_before_audit["stage"] = row.get("checkpoint_stage")
        seen_checkpoint_before_audit["has_cp"] = isinstance(row.get("draft_checkpoint"), dict)
        seen_checkpoint_before_audit["usage_calls"] = (row.get("usage_summary") or {}).get("total_calls")
        raise asyncio.CancelledError()

    caplog.set_level(logging.DEBUG)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=_usage_resp(_low_draft_json("晨間科技")))),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb),
        patch("src.server.services.marketing.blog_daily_runner.score_and_rewrite_draft", side_effect=_cancel_at_audit),
    ):
        with pytest.raises(asyncio.CancelledError):
            await gen.draft_daily_market_report_physical("task-b-cancel", task)

    assert seen_checkpoint_before_audit == {"stage": "quality_audit_and_rewrite", "has_cp": True, "usage_calls": 1}
    row = store.receipts[("task-b-cancel", ck)]
    assert row["status"] == "failed"
    assert isinstance(row["draft_checkpoint"], dict)
    assert row["draft_checkpoint"]["title"] == "晨間科技 簡短觀察"
    assert row["usage_summary"]["total_calls"] == 1
    assert row["usage_summary"]["known_input_tokens"] == 4881
    # Because interruption happened inside quality_audit_and_rewrite -> unconfirmed side effect -> recovery MUST BLOCK!
    rec_blocked = await gen.recover_daily_candidate_from_checkpoint(
        task_id="task-b-cancel", candidate_key=ck, consumer_id="consumer-1"
    )
    assert rec_blocked["recovered"] is False
    assert rec_blocked["outcome"] == "blocked_unknown_side_effect"
    assert "unconfirmed_or_inflight_stage:quality_audit_and_rewrite" in rec_blocked["reason"]
    # Zero draft body leakage into logs or candidate reports!
    assert _SECRET_DRAFT_MARKER not in caplog.text
    assert _SECRET_DRAFT_MARKER not in json.dumps(gen.last_run_result, ensure_ascii=False)


@pytest.mark.asyncio
async def test_case_b_safe_single_consumer_recovery_no_dup_draft_rewrite_notify_insert_and_enforces_gate() -> None:
    """Safe recovery from audit_completed skips draft/rewrite/judge, enforces gate, locks single consumer, never unlocks by time."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(side_effect=RuntimeError("cover storage temp error"))  # type: ignore[method-assign]
    task = {
        "title": "Daily Market Intelligence",
        "description": "fallback",
        "metadata": {"candidate_leads": [{"lead_id": "lead-rec", "company_name": "星河精密", "description": "星河精密需求"}]},
    }
    ck = build_candidate_key(0, "lead-rec", "星河精密")
    mock_llm = AsyncMock(return_value=_usage_resp(_rich_draft_json("星河精密")))
    mock_tg = AsyncMock(return_value=True)

    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb),
        patch("src.server.services.marketing.blog_research_audit.GuardrailService.score_b2b_article", return_value=(90, [])),
        patch.object(gen, "_evaluate_eeat_judge", AsyncMock(return_value=(92, []))),
        patch.object(gen, "_notify_approval_card", AsyncMock(return_value=("sent", None))) as mock_notify,
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg),
    ):
        await gen.draft_daily_market_report_physical("task-rec-1", task)

    assert mock_llm.await_count == 1  # draft only (passed L1=90 + L2=92 without rewrite)
    calls_before_recovery = mock_llm.await_count
    mock_notify.assert_not_awaited()
    assert len(store.blog_posts) == 0
    row = store.receipts[("task-rec-1", ck)]
    assert row["status"] == "failed" and row["checkpoint_stage"] == "audit_completed"
    assert row["usage_summary"]["usage_confirmed"] is True

    # Wrong task / wrong lead / wrong company MUST be blocked before acquiring lock
    wrong_lead = await gen.recover_daily_candidate_from_checkpoint(
        task_id="task-rec-1", candidate_key=ck, consumer_id="c-wrong", expected_lead_id="other-lead"
    )
    assert wrong_lead["recovered"] is False and wrong_lead["reason"] == "candidate_lead_id_mismatch"
    assert store.receipts[("task-rec-1", ck)]["recovery_lock_owner"] is None

    # Consumer 1 safely recovers from audit_completed -> ZERO additional LLM calls, 1 post insert, 1 notify!
    gen._resolve_cover_url = AsyncMock(return_value="https://example.com/cover.png")  # type: ignore[method-assign]
    with (
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch.object(gen, "_notify_approval_card", AsyncMock(return_value=("sent", None))) as mock_notify_rec,
    ):
        rec1 = await gen.recover_daily_candidate_from_checkpoint(
            task_id="task-rec-1", candidate_key=ck, consumer_id="consumer-A",
            expected_lead_id="lead-rec", expected_company_name="星河精密",
        )
        # Consumer 2 MUST be blocked even if recovery_claimed_at is aged > 2 hours (never unlocks by time!)
        store.receipts[("task-rec-1", ck)]["recovery_claimed_at"] = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
        rec2 = await gen.recover_daily_candidate_from_checkpoint(
            task_id="task-rec-1", candidate_key=ck, consumer_id="consumer-B",
            expected_lead_id="lead-rec", expected_company_name="星河精密",
        )

    assert rec1["recovered"] is True and rec1["outcome"] == "submitted_for_review"
    assert mock_llm.await_count == calls_before_recovery  # ZERO duplicate draft or rewrite calls!
    assert mock_notify_rec.await_count == 1  # Exactly 1 Telegram notification!
    assert len(store.blog_posts) == 1
    assert store.blog_posts[0]["status"] == "review"
    assert store.blog_posts[0]["generation_metadata"]["token_usage"]["total_calls"] == calls_before_recovery
    assert rec2["recovered"] is False
    assert _SECRET_DRAFT_MARKER not in json.dumps(gen.last_run_result, ensure_ascii=False)


@pytest.mark.asyncio
async def test_case_b_recovery_from_draft_persisted_runs_quality_gate_without_bypass_and_blocks_tampered_cp() -> None:
    """Recovery from draft_persisted never calls draft LLM, runs full quality gate (holds low score as draft), and blocks tampered sha256."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    gen = BlogGenerator(sb)
    ck = build_candidate_key(0, "lead-dp", "低分企業")
    claim_daily_candidate(sb, task_id="task-dp", candidate_key=ck, candidate_index=0, lead_id="lead-dp", company_name="低分企業")

    from src.server.repositories.blog_daily_checkpoint_repository import save_draft_checkpoint
    from src.server.services.marketing.blog_daily_recovery import build_draft_checkpoint

    raw = _low_draft_json("低分企業")
    cp = build_draft_checkpoint(
        task_id="task-dp", candidate_key=ck, candidate_index=0, lead_id="lead-dp", company_name="低分企業",
        attempt_id="att-1", raw_text=raw, result=json.loads(raw), full_context="低分企業 實測背景",
        evidence={"rag_sources": [{"source_id": "git-case-1", "content": "實測"}], "verified_sources": [], "website_summary": None, "data_shape": ["text"]},
    )
    usage = {
        "correlation_id": "blog:task-dp:0", "usage_confirmed": True, "total_calls": 1,
        "known_input_tokens": 4881, "known_output_tokens": 1205, "known_cost_usd": 0.00097,
        "unconfirmed_reasons": [],
        "stages": [{"stage": "draft", "request_id": "req-d1", "input_tokens": 4881, "output_tokens": 1205, "cost_usd": 0.00097, "usage_confirmed": True}],
    }
    save_draft_checkpoint(sb, task_id="task-dp", candidate_key=ck, checkpoint=cp, usage_summary=usage)

    # Tamper checkpoint content -> integrity mismatch blocks recovery
    store.receipts[("task-dp", ck)]["draft_checkpoint"]["content"] += " tampered"
    bad_hash = await gen.recover_daily_candidate_from_checkpoint(task_id="task-dp", candidate_key=ck, consumer_id="c-tamper")
    assert bad_hash["recovered"] is False and bad_hash["reason"] == "checkpoint_integrity_mismatch"
    # Restore valid content & recover -> low score MUST be held as 'draft' (gate NOT bypassed!), 0 draft calls
    store.receipts[("task-dp", ck)]["draft_checkpoint"]["content"] = json.loads(raw)["content"]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.com/cover.png")  # type: ignore[method-assign]
    mock_rewrite_llm = AsyncMock(return_value=_usage_resp(raw, in_tok=100, out_tok=50))
    with (
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_rewrite_llm),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb),
    ):
        rec = await gen.recover_daily_candidate_from_checkpoint(task_id="task-dp", candidate_key=ck, consumer_id="c-valid")
    assert rec["recovered"] is True and rec["outcome"] == "held_below_gate"
    assert len(store.blog_posts) == 1 and store.blog_posts[0]["status"] == "draft"
    # Only rewrite (1 call), NEVER repeated draft call!
    assert mock_rewrite_llm.await_count == 1
    assert store.blog_posts[0]["generation_metadata"]["token_usage"]["total_calls"] == 2


@pytest.mark.asyncio
async def test_case_r_legacy_pending_without_checkpoint_exact_reconcile_reentry_and_cli(tmp_path: Path) -> None:
    """R: Exact f8c7b530 pending + 4881/1205/$0.000970 draft usage reconciles read-only, excludes wrong keys, never claims success or $0."""
    task_id = "f8c7b530-0000-0000-0000-000000000001"
    ck = build_candidate_key(0, "lead-f8", "晨間科技")
    receipt_row = {
        "task_id": task_id, "candidate_key": ck, "candidate_index": 0,
        "lead_id": "lead-f8", "company_name": "晨間科技",
        "status": "pending", "has_unknown_side_effect": True, "draft_checkpoint": None,
        "usage_summary": None, "notification_status": "not_needed", "blog_post_id": None,
    }
    usage_rows = [
        {"request_id": "req-f8-draft", "run_id": f"blog:{task_id}:0", "batch_id": "draft", "input_tokens": 4881, "output_tokens": 1205, "cost_usd": 0.000970},
        {"request_id": "req-wrong-task", "run_id": "blog:other-task:0", "batch_id": "draft", "input_tokens": 9999, "output_tokens": 999, "cost_usd": 0.5},
        {"request_id": "req-wrong-idx", "run_id": f"blog:{task_id}:1", "batch_id": "draft", "input_tokens": 8888, "output_tokens": 888, "cost_usd": 0.4},
    ]
    wrong_task_post = {"id": "post-other", "status": "review", "generation_metadata": {"task_id": "other-task", "lead_id": "lead-f8"}}

    rep = reconcile_pending_candidate_evidence(
        task_id=task_id, candidate_key=ck, candidate_index=0, lead_id="lead-f8", company_name="晨間科技",
        receipt_row=receipt_row, blog_posts=[wrong_task_post], token_usage_rows=usage_rows,
    )
    assert rep["read_only"] is True
    assert rep["reconciliation_status"] == "usage_recorded_without_post_manual_audit_required"
    assert rep["can_declare_success"] is False and rep["can_auto_recover"] is False
    assert rep["total_cost_confirmed"] is False and rep["confirmed_cost_usd"] is None
    assert rep["observed_usage"]["total_calls"] == 1
    assert rep["observed_usage"]["input_tokens"] == 4881 and rep["observed_usage"]["output_tokens"] == 1205
    assert rep["observed_usage"]["observed_cost_usd"] == 0.00097
    assert rep["excluded_wrong_key_usage_rows"] == 2 and rep["excluded_wrong_task_posts"] == 1

    # Duplicate request_id & ambiguous multi-post MUST be flagged as blocked_ambiguous
    amb_rep = reconcile_pending_candidate_evidence(
        task_id=task_id, candidate_key=ck, candidate_index=0, lead_id="lead-f8", company_name="晨間科技",
        receipt_row=receipt_row,
        blog_posts=[
            {"id": "p1", "status": "draft", "generation_metadata": {"task_id": task_id, "lead_id": "lead-f8"}},
            {"id": "p2", "status": "draft", "generation_metadata": {"task_id": task_id, "lead_id": "lead-f8"}},
        ],
        token_usage_rows=[usage_rows[0], usage_rows[0]],
    )
    assert amb_rep["reconciliation_status"] == "blocked_ambiguous"
    assert any("ambiguous_posts_match" in a for a in amb_rep["ambiguities"])
    assert any("duplicate_token_usage_request_ids" in a for a in amb_rep["ambiguities"])

    # Integrated into re-entry report automatically (read-only, zero DB writes)
    store = InMemoryDailyReceiptStore(token_usage=usage_rows)
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    claim_daily_candidate(sb, task_id=task_id, candidate_key=ck, candidate_index=0, lead_id="lead-f8", company_name="晨間科技")
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    task = {"title": "Daily Market Intelligence", "description": "fallback", "metadata": {"candidate_leads": [{"lead_id": "lead-f8", "company_name": "晨間科技", "description": "需求"}]}}
    await gen.draft_daily_market_report_physical(task_id, task)
    reentry_rec = gen.last_run_result["candidates"][0]["diagnostics"]["reconciliation"]
    assert reentry_rec["reconciliation_status"] == "usage_recorded_without_post_manual_audit_required"
    assert reentry_rec["observed_usage"]["observed_cost_usd"] == 0.00097
    assert reentry_rec["confirmed_cost_usd"] is None

    # Standalone read-only CLI offline test
    snap_path = tmp_path / "f8_snapshot.json"
    snap_path.write_text(json.dumps({
        "task_id": task_id, "candidate_key": ck, "candidate_index": 0,
        "lead_id": "lead-f8", "company_name": "晨間科技",
        "receipt_row": receipt_row, "blog_posts": [wrong_task_post], "token_usage_rows": usage_rows,
    }), encoding="utf-8")
    repo_root = Path(__file__).resolve().parents[4]
    proc = subprocess.run(
        [sys.executable, "-B", str(repo_root / "scripts" / "reconcile_bob_daily_report.py"), "--snapshot-json", str(snap_path)],
        capture_output=True, text=True, check=True,
    )
    cli_out = json.loads(proc.stdout)
    assert cli_out["reconciliation_status"] == "usage_recorded_without_post_manual_audit_required"
    assert cli_out["observed_usage"]["observed_cost_usd"] == 0.00097
