"""0102-RCA r2 tests: CAS race guards, strict checkpoint validation counterexamples, no-ID insert, redaction, and CLI R guards."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.repositories.blog_daily_checkpoint_repository import save_draft_checkpoint
from src.server.repositories.blog_daily_receipt_repository import build_candidate_key, claim_daily_candidate
from src.server.services.marketing.blog_daily_recovery import build_audit_checkpoint, build_draft_checkpoint
from src.server.services.marketing.blog_generator import BlogGenerator
from tests.helpers.daily_blog_fakes import InMemoryDailyReceiptStore, make_daily_blog_supabase

_SECRET_EXC_BODY = "ULTRA_SECRET_DRAFT_EXCERPT_DO_NOT_LEAK_9182"


def _draft_json(company: str) -> str:
    return json.dumps(
        {"title": f"{company}架構評析", "content": f"實測 {company} 跨系統資料流。{_SECRET_EXC_BODY}", "excerpt": "摘要"},
        ensure_ascii=False,
    )


def _usage_resp(text: str, *, in_tok: int = 1000, out_tok: int = 200) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        model_version=SYSTEM_MODELS["GROUNDING_TEXT"],
        usage_metadata=SimpleNamespace(prompt_token_count=in_tok, candidates_token_count=out_tok),
    )


def _rag_hit() -> tuple[bool, dict]:
    return (True, {"results": [{"id": "c-1", "content": "實測案例紀錄", "metadata": {"source_id": "git-case-2e942564"}}]})


def _seed_recoverable_receipt(
    sb: Any,
    store: InMemoryDailyReceiptStore,
    *,
    task_id: str,
    lead_id: str = "lead-r2",
    company: str = "星河精密",
    stage: str = "audit_completed",
) -> tuple[str, dict[str, Any]]:
    ck = build_candidate_key(0, lead_id, company)
    claim_daily_candidate(sb, task_id=task_id, candidate_key=ck, candidate_index=0, lead_id=lead_id, company_name=company)
    raw = _draft_json(company)
    parsed = json.loads(raw)
    cp = build_draft_checkpoint(
        task_id=task_id, candidate_key=ck, candidate_index=0, lead_id=lead_id, company_name=company,
        attempt_id="att-1", raw_text=raw, result=parsed, full_context=f"{company} 實測案例背景",
        evidence={"rag_sources": [{"source_id": "git-case-1", "content": "實測"}], "verified_sources": [], "website_summary": None, "data_shape": ["text"]},
    )
    usage = {
        "correlation_id": f"blog:{task_id}:0", "usage_confirmed": True, "total_calls": 1,
        "known_input_tokens": 1000, "known_output_tokens": 200, "known_cost_usd": 0.0005,
        "unconfirmed_reasons": [],
        "stages": [{"stage": "draft", "request_id": f"req-{task_id}-1", "input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.0005, "usage_confirmed": True}],
    }
    save_draft_checkpoint(sb, task_id=task_id, candidate_key=ck, checkpoint=cp, usage_summary=usage)
    if stage == "audit_completed":
        audit_payload = {"initial_score": 90, "final_score": 92, "min_score": 85, "passed": True, "rewritten": False, "kept_rewrite": False, "layer2_used": True, "reasons": []}
        acp = build_audit_checkpoint(
            cp, result=parsed, final_title=parsed["title"], final_content=parsed["content"],
            final_score=92, final_reasons=[], audit_payload=audit_payload,
        )
        store.receipts[(task_id, ck)]["draft_checkpoint"] = acp
        store.receipts[(task_id, ck)]["checkpoint_stage"] = "audit_completed"
    return ck, store.receipts[(task_id, ck)]


@pytest.mark.asyncio
async def test_r2_blocker1_interleaved_worker_and_recovery_cas_prevents_parallel_audit_and_insert() -> None:
    """Blocker 1: Original worker & recovery consumer interleaved at draft_persisted and audit_completed; loser CAS=0 aborts without side effects or overwriting winner."""
    # Race A: Recovery acquires lock right after original worker saves draft_persisted (before audit CAS)
    store_a = InMemoryDailyReceiptStore()
    sb_a = make_daily_blog_supabase(store=store_a, record_inserted_posts=True)
    gen_orig = BlogGenerator(sb_a)
    gen_orig._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen_rec = BlogGenerator(sb_a)
    gen_rec._resolve_cover_url = AsyncMock(return_value="https://example.com/c.png")  # type: ignore[method-assign]
    ck = build_candidate_key(0, "lead-race", "競態科技")
    task = {"title": "Daily Market Intelligence", "description": "fb", "metadata": {"candidate_leads": [{"lead_id": "lead-race", "company_name": "競態科技", "description": "需求"}]}}

    orig_save_draft = save_draft_checkpoint
    rec_result_holder: dict[str, Any] = {}
    audit_calls = {"orig": 0, "rec": 0}

    def _race_after_draft(*args: Any, **kwargs: Any) -> dict[str, Any]:
        row = orig_save_draft(*args, **kwargs)
        # Simulate recovery consumer racing in and taking the lock right at draft_persisted!
        store_a.receipts[("task-race-a", ck)]["recovery_lock_owner"] = "consumer-winner"
        return row

    async def _orig_audit(*_a: Any, **_kw: Any) -> tuple:
        audit_calls["orig"] += 1
        raise AssertionError("Original worker MUST NOT enter audit after CAS loss!")

    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=_usage_resp(_draft_json("競態科技")))),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_a),
        patch("src.server.services.marketing.blog_daily_runner.save_draft_checkpoint", side_effect=_race_after_draft),
        patch("src.server.services.marketing.blog_daily_runner.score_and_rewrite_draft", side_effect=_orig_audit),
    ):
        await gen_orig.draft_daily_market_report_physical("task-race-a", task)

    assert audit_calls["orig"] == 0
    assert len(store_a.blog_posts) == 0
    # Winner's receipt MUST NOT be overwritten by loser!
    assert store_a.receipts[("task-race-a", ck)]["recovery_lock_owner"] == "consumer-winner"
    assert store_a.receipts[("task-race-a", ck)]["status"] == "pending"
    assert store_a.receipts[("task-race-a", ck)]["checkpoint_stage"] == "draft_persisted"

    # Race B: Recovery wins during original worker's cover_resolution; original worker CAS before insert returns 0 rows -> 0 duplicate insert!
    store_b = InMemoryDailyReceiptStore()
    sb_b = make_daily_blog_supabase(store=store_b, record_inserted_posts=True)
    gen_orig_b = BlogGenerator(sb_b)
    gen_orig_b._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen_rec_b = BlogGenerator(sb_b)
    gen_rec_b._resolve_cover_url = AsyncMock(return_value="https://example.com/rec-cover.png")  # type: ignore[method-assign]

    async def _slow_cover_interleaving(*_a: Any, **_kw: Any) -> str:
        with patch.object(gen_rec_b, "_notify_approval_card", AsyncMock(return_value=("sent", None))):
            rec_result_holder["res"] = await gen_rec_b.recover_daily_candidate_from_checkpoint(
                task_id="task-race-b", candidate_key=ck, consumer_id="consumer-B"
            )
        return "https://example.com/orig-cover.png"

    gen_orig_b._resolve_cover_url = _slow_cover_interleaving  # type: ignore[method-assign]
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=_rag_hit())),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=_usage_resp(_draft_json("競態科技")))),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_b),
        patch("src.server.services.marketing.blog_research_audit.GuardrailService.score_b2b_article", return_value=(90, [])),
        patch.object(gen_orig_b, "_evaluate_eeat_judge", AsyncMock(return_value=(92, []))),
    ):
        await gen_orig_b.draft_daily_market_report_physical("task-race-b", task)

    assert rec_result_holder["res"]["recovered"] is True
    assert len(store_b.blog_posts) == 1  # Strictly 1 post inserted (winner only)!
    assert store_b.receipts[("task-race-b", ck)]["status"] == "review"
    assert store_b.receipts[("task-race-b", ck)]["recovery_lock_owner"] == "consumer-B"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutator_name,expected_reason",
    [
        ("cp_lead_mismatch", "checkpoint_lead_id_mismatch"),
        ("cp_stage_mismatch", "checkpoint_stage_mismatch"),
        ("cp_company_mismatch", "checkpoint_company_mismatch"),
        ("cp_index_mismatch", "checkpoint_candidate_index_mismatch"),
        ("usage_total_calls_7", "usage_total_calls_stage_count_mismatch"),
        ("usage_wrong_cid", "usage_correlation_id_mismatch"),
        ("usage_dup_req_id", "usage_stage_missing_or_duplicate_request_id"),
        ("audit_passed_str_false", "audit_passed_not_bool"),
        ("audit_passed_score_20", "audit_passed_contradicts_score_below_min"),
        ("audit_passed_no_l2", "audit_passed_contradicts_missing_layer2"),
        ("missing_evidence", "checkpoint_missing_grounded_evidence"),
    ],
)
async def test_r2_blocker2_validate_recoverable_checkpoint_rejects_codex_counterexamples(
    mutator_name: str, expected_reason: str
) -> None:
    """Blocker 2: Real recover_daily_candidate_from_checkpoint blocks every identity/stage/usage/audit bypass counterexample."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=True)
    tid = f"task-ce-{mutator_name}"
    ck, row = _seed_recoverable_receipt(sb, store, task_id=tid, stage="audit_completed")

    if mutator_name == "cp_lead_mismatch":
        row["draft_checkpoint"]["lead_id"] = "lead-OTHER"
    elif mutator_name == "cp_stage_mismatch":
        row["draft_checkpoint"]["stage"] = "draft_persisted"
    elif mutator_name == "cp_company_mismatch":
        row["draft_checkpoint"]["company_name"] = "冒充企業"
    elif mutator_name == "cp_index_mismatch":
        row["draft_checkpoint"]["candidate_index"] = 3
    elif mutator_name == "usage_total_calls_7":
        row["usage_summary"]["total_calls"] = 7
    elif mutator_name == "usage_wrong_cid":
        row["usage_summary"]["correlation_id"] = "blog:other-task:0"
    elif mutator_name == "usage_dup_req_id":
        st = dict(row["usage_summary"]["stages"][0])
        row["usage_summary"]["stages"].append(st)
        row["usage_summary"]["total_calls"] = 2
    elif mutator_name == "audit_passed_str_false":
        row["draft_checkpoint"]["audit_payload"].update({"passed": "false", "final_score": 20, "layer2_used": False})
        row["draft_checkpoint"]["final_score"] = 20
    elif mutator_name == "audit_passed_score_20":
        row["draft_checkpoint"]["audit_payload"].update({"passed": True, "final_score": 20, "layer2_used": True})
        row["draft_checkpoint"]["final_score"] = 20
    elif mutator_name == "audit_passed_no_l2":
        row["draft_checkpoint"]["audit_payload"].update({"passed": True, "final_score": 92, "layer2_used": False})
    elif mutator_name == "missing_evidence":
        row["draft_checkpoint"]["evidence_sources"] = {"rag_sources": [], "verified_source_ids": [], "has_website_summary": False}

    gen = BlogGenerator(sb)
    mock_notify = AsyncMock()
    with patch.object(gen, "_notify_approval_card", mock_notify):
        res = await gen.recover_daily_candidate_from_checkpoint(task_id=tid, candidate_key=ck, consumer_id="c-ce")

    assert res["recovered"] is False
    assert res["reason"] == expected_reason
    assert len(store.blog_posts) == 0
    mock_notify.assert_not_awaited()
    assert store.receipts[(tid, ck)]["recovery_lock_owner"] is None


@pytest.mark.asyncio
async def test_r2_blocker2_missing_post_id_blocks_success_and_exceptions_never_leak_draft(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Insert missing post_id MUST NOT declare success or notify; exceptions carrying draft text never leak to logs/returns."""
    store = InMemoryDailyReceiptStore()
    sb = make_daily_blog_supabase(store=store, record_inserted_posts=False)
    # Override blog_posts.insert to return a row WITHOUT 'id'
    bad_insert = MagicMock()
    bad_insert.execute.return_value = SimpleNamespace(data=[{"title": "no-id"}])
    sb.blog_table.insert.side_effect = lambda _payload: bad_insert

    ck, _ = _seed_recoverable_receipt(sb, store, task_id="task-noid", stage="audit_completed")
    gen = BlogGenerator(sb)
    gen._resolve_cover_url = AsyncMock(return_value="https://example.com/c.png")  # type: ignore[method-assign]
    mock_notify = AsyncMock()
    with patch.object(gen, "_notify_approval_card", mock_notify):
        res = await gen.recover_daily_candidate_from_checkpoint(task_id="task-noid", candidate_key=ck, consumer_id="c-noid")

    assert res["recovered"] is False and res["outcome"] == "failed" and res["reason"] == "missing_inserted_post_id"
    mock_notify.assert_not_awaited()
    assert store.receipts[("task-noid", ck)]["status"] == "failed"
    assert store.receipts[("task-noid", ck)]["has_unknown_side_effect"] is True

    # Exception carrying draft text MUST NOT leak into logs or returned error message!
    store2 = InMemoryDailyReceiptStore()
    sb2 = make_daily_blog_supabase(store=store2)
    ck2, _ = _seed_recoverable_receipt(sb2, store2, task_id="task-leak", stage="audit_completed")
    gen2 = BlogGenerator(sb2)
    gen2._resolve_cover_url = AsyncMock(side_effect=RuntimeError(f"asset fail on {_SECRET_EXC_BODY}"))  # type: ignore[method-assign]
    caplog.set_level(logging.DEBUG)
    res2 = await gen2.recover_daily_candidate_from_checkpoint(task_id="task-leak", candidate_key=ck2, consumer_id="c-leak")
    assert res2["recovered"] is False
    assert _SECRET_EXC_BODY not in caplog.text
    assert _SECRET_EXC_BODY not in json.dumps(res2, ensure_ascii=False)
    assert _SECRET_EXC_BODY not in json.dumps(store2.receipts[("task-leak", ck2)]["reasons"], ensure_ascii=False)


def test_r2_blocker3_cli_excludes_wrong_candidate_key_rejects_bad_index_and_handles_legacy_schema(tmp_path: Path) -> None:
    """Blocker 3: CLI --snapshot-json excludes wrong candidate_key on same task/index/company, flags bad index/usage, supports legacy pre-migration rows."""
    repo_root = Path(__file__).resolve().parents[4]
    cli = str(repo_root / "scripts" / "reconcile_bob_daily_report.py")

    def _run_cli(snap: dict[str, Any], name: str) -> dict[str, Any]:
        p = tmp_path / name
        p.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run([sys.executable, "-B", cli, "--snapshot-json", str(p)], capture_output=True, text=True, check=True)
        return json.loads(proc.stdout)

    # 1. Exact Codex counterexample: same task/index/company, wrong candidate_key='idx:0:wrong' -> MUST NOT match!
    out_wrong_key = _run_cli(
        {
            "task_id": "f8c7b530",
            "candidate_key": "idx:0:晨間科技",
            "candidate_index": 0,
            "lead_id": None,
            "company_name": "晨間科技",
            # Legacy pre-migration receipt row (NO draft_checkpoint / checkpoint_stage / recovery_lock_owner columns!)
            "receipt_row": {
                "task_id": "f8c7b530", "candidate_key": "idx:0:晨間科技", "candidate_index": 0,
                "lead_id": None, "company_name": "晨間科技", "status": "pending",
                "has_unknown_side_effect": True, "notification_status": "not_needed", "blog_post_id": None,
            },
            "blog_posts": [
                {
                    "id": "other",
                    "status": "draft",
                    "generation_metadata": {
                        "task_id": "f8c7b530", "candidate_index": 0, "company_name": "晨間科技",
                        "candidate_key": "idx:0:wrong",
                    },
                }
            ],
            "token_usage_rows": [
                {
                    "request_id": "req-draft-1", "run_id": "blog:f8c7b530:0", "batch_id": "draft",
                    "context_type": "blog_generation:draft", "input_tokens": 4881, "output_tokens": 1205, "cost_usd": 0.000970,
                }
            ],
        },
        "wrong_key.json",
    )
    assert out_wrong_key["matched_post_ids"] == []
    assert out_wrong_key["excluded_wrong_key_posts"] == 1
    assert out_wrong_key["schema_mode"] == "legacy_without_checkpoint_columns"
    assert out_wrong_key["reconciliation_status"] == "usage_recorded_without_post_manual_audit_required"
    assert out_wrong_key["observed_usage"]["observed_cost_usd"] == 0.00097
    assert out_wrong_key["total_cost_confirmed"] is False and out_wrong_key["confirmed_cost_usd"] is None

    # 2. Invalid candidate_index & non-compliant usage MUST be blocked_ambiguous with observed_cost_usd=None
    out_bad = _run_cli(
        {
            "task_id": "f8c7b530", "candidate_key": "idx:0:晨間科技", "candidate_index": -1,
            "company_name": "晨間科技",
            "receipt_row": {"task_id": "f8c7b530", "candidate_key": "idx:0:晨間科技", "candidate_index": 0, "status": "pending"},
            "blog_posts": [],
            "token_usage_rows": [
                {"request_id": "r1", "run_id": "blog:f8c7b530:0", "batch_id": "draft", "context_type": "unrelated", "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01}
            ],
        },
        "bad_idx.json",
    )
    assert out_bad["reconciliation_status"] == "blocked_ambiguous"
    assert "invalid_candidate_index" in out_bad["ambiguities"]
    assert out_bad["observed_usage"]["observed_cost_usd"] is None
    assert out_bad["total_cost_confirmed"] is False and out_bad["confirmed_cost_usd"] is None
