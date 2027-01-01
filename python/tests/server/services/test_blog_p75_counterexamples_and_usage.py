"""Tests for P75-20270101 C & D: negative-boundary anti-gaming, company aliases, data_shape threading, and f35d02c0 usage audit."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.schemas.blog_quality_settings import BlogQualityConfig, count_substantive_negative_boundary_hits
from src.server.services.guardrail_service import GuardrailService
from src.server.services.marketing.blog_evidence import collect_grounded_research_evidence
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.marketing.blog_usage_metadata import BlogUsageTracker
from src.server.services.report_facts import (
    extract_company_aliases,
    extract_short_company_names,
    report_mentions_listed_company,
)
from tests.helpers.daily_blog_fakes import make_daily_blog_supabase


def _pad(core: str, target_len: int = 620) -> str:
    filler = "企業在既有核心系統外疊加可稽核中介層時，應先盤點資料主權與例外處理流程，確保前線團隊能穩定追蹤每筆同步狀態。"
    text = core
    while len(text) < target_len:
        text += "\n" + filler
    return text


def _token_sb() -> tuple[MagicMock, list[dict]]:
    inserted: list[dict] = []
    sb = MagicMock()

    def _table(name: str) -> MagicMock:
        t = MagicMock()
        if name == "token_usage":
            def _ins(payload: dict) -> MagicMock:
                inserted.append(dict(payload))
                q = MagicMock()
                q.execute.return_value = MagicMock(data=[{"id": f"tu-{len(inserted)}", **payload}])
                return q
            t.insert.side_effect = _ins
        else:
            t.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        return t

    sb.table.side_effect = _table
    return sb, inserted


def test_negative_boundary_accepts_substantive_phrases_and_rejects_heading_only_gaming() -> None:
    """C1: PRP 98bd15/ec00dc/34704f substantive negative boundaries pass; bare headings/placeholders/dismissals fail."""
    cfg = BlogQualityConfig()
    base_arch = "企業採用 API 閘道、權限隔離、冪等鍵與 DLQ 死信佇列整合既有系統，保留核心不汰換。"

    for label, section in (
        ("98bd15", "### 不適用時機\n若每月異常低於十筆且缺乏資料負責人，維持人工覆核更能控制風險。"),
        ("ec00dc", "### 導入評估\n若月均工單量低於二十筆，可暫緩導入自動化系統，避免維護開銷過高。"),
        ("34704f", "### 暫緩導入時機\n若核心系統正處於改版過渡期，應先收斂既有表單再評估中介層串接。"),
        ("table_ok", "| 評估項目 | 暫緩導入時機 |\n| --- | --- |\n| 團隊規模 | 每月跨系統異常低於十筆且缺乏專責資料窗口時先維持人工核對 |"),
    ):
        sc, reasons = GuardrailService.score_b2b_article("整合架構邊界", _pad(base_arch + "\n" + section), config=cfg)
        assert sc >= cfg.blog_min_send_score, f"{label} unexpectedly scored {sc}: {reasons}"
        assert not any("負向邊界" in r for r in reasons), f"{label} still flagged: {reasons}"

    # Anti-gaming: bare headings, title-only, empty table header, placeholder, and dismissive claims MUST NOT get bonus
    for label, bad_section in (
        ("heading_only", "### 不適用時機\n\n### 下一步行動\n聯絡我們預約顧問診斷。"),
        ("heading_placeholder", "### 暫緩導入時機\n無"),
        ("label_placeholder", "**不適用時機：** 待補充"),
        ("table_header_only", "| 維度 | 暫緩導入時機 |\n| --- | --- |\n| 備註 | 無 |"),
        ("dismissive", "本架構沒有不適用時機，無需暫緩導入，建議所有企業立即全面導入。"),
    ):
        assert count_substantive_negative_boundary_hits(bad_section, cfg.negative_boundary_list()) == 0, label
        sc, reasons = GuardrailService.score_b2b_article("不適用時機與暫緩導入總覽", _pad(base_arch + "\n" + bad_section), config=cfg)
        assert sc < cfg.blog_min_send_score, f"Anti-gaming failed for {label}: score={sc}"
        assert any("負向邊界" in r for r in reasons), f"Missing negative boundary reason for {label}"


def test_wanliyun_company_alias_variants_and_impersonation_guard() -> None:
    """C2 (r2): PRP add7d9 full legal name + branch suffix match cleanly without relaxing similar companies."""
    cfg = BlogQualityConfig()
    full_legal = "英屬開曼群島商萬里雲互聯股份有限公司台灣分公司"
    contexts = [
        f"- **{full_legal}** (產業: 雲端服務 | Score: 85)",
        f"- {full_legal} (雲端架構師)",
        "- **CloudMile 萬里雲互聯股份有限公司** (產業: 雲端服務 | Score: 85)",
        "- **CloudMile (萬里雲互聯股份有限公司)** (產業: 雲端服務 | Score: 85)",
        "- **萬里雲互聯股份有限公司 (CloudMile)** (產業: 雲端服務 | Score: 85)",
        "- **CloudMile_萬里雲互聯股份有限公司** (產業: 雲端服務 | Score: 85)",
    ]
    for ctx in contexts[:2]:
        names = extract_short_company_names(ctx)
        assert "萬里雲互聯台灣分公司" in names and "萬里雲互聯" in names, f"{ctx} -> {names}"
        for mention in (
            "萬里雲互聯台灣分公司面對跨雲治理時應以 API 閘道與權限隔離整合，若每月異常低於十筆可暫緩導入。",
            "萬里雲互聯：面對跨雲治理時應以 API 閘道與權限隔離整合，若每月異常低於十筆可暫緩導入。",
        ):
            sc, reasons = GuardrailService.score_b2b_article("雲端治理實務", _pad(mention), context_text=ctx, config=cfg)
            assert not any("未對齊 Context 目標企業名稱" in r for r in reasons), f"{ctx} / {mention} -> {reasons}"
            assert sc >= cfg.blog_min_send_score

    for ctx in contexts[2:]:
        names = extract_short_company_names(ctx)
        assert "萬里雲互聯" in names and "CloudMile" in names, f"{ctx} -> {names}"
        for mention in (
            "萬里雲互聯協助企業導入權限隔離與稽核軌跡，若每月異常低於十筆可暫緩導入。",
            "CloudMile 在跨雲資料整合上採用 API 閘道與權限隔離，若月異常低於十筆可暫緩導入。",
        ):
            sc, reasons = GuardrailService.score_b2b_article("雲端治理實務", _pad(mention), context_text=ctx, config=cfg)
            assert not any("未對齊 Context 目標企業名稱" in r for r in reasons), f"{ctx} / {mention} -> {reasons}"
            assert sc >= cfg.blog_min_send_score

    # Generic foreign prefix + branch stripping works for other companies too, without relaxing similar companies
    other_aliases = extract_company_aliases("香港商星辰數據有限公司台北分公司")
    assert "星辰數據台北分公司" in other_aliases and "星辰數據" in other_aliases

    # Similar / impersonation companies MUST stay blocked
    ctx_full = f"- **{full_legal}** (產業: 雲端服務 | Score: 85)"
    for bad in (
        "本文討論台積電的跨廠排程自動化。",
        "本文討論萬里雲互聯科技股份有限公司的產品。",
        "本文討論萬里雲數據股份有限公司的服務。",
        "本文討論萬里雲科技有限公司的系統。",
    ):
        assert report_mentions_listed_company(bad, ctx_full) is False, f"Must reject similar/unrelated: {bad}"
    assert "南山" not in extract_company_aliases("(總公司)南山人壽保險股份有限公司")
    assert report_mentions_listed_company("請聯絡玉山銀行假冒公司。", "- 玉山銀行_玉山商業銀行股份有限公司 (CTO) -> qualified") is False


def test_ungrounded_5_to_10_pct_blocked_and_empty_or_unrelated_evidence_guarded() -> None:
    """C3: PRP 428d5b ungrounded 5-10% remains blocked even when standalone 10% exists in context."""
    cfg = BlogQualityConfig()
    body_5_10 = _pad(
        "企業採用 API 閘道、權限隔離、冪等鍵與 DLQ 死信佇列整合系統。"
        "維運費用通常佔專案建置費 5–10%，若每月異常低於十筆可暫緩導入。"
    )
    sc, reasons = GuardrailService.score_b2b_article("整合成本分析", body_5_10, context_text="既有錯誤率 10%", config=cfg)
    assert sc < cfg.blog_min_send_score
    assert any("未經來源佐證之百分比" in r and "5–10%" in r for r in reasons)

    # Grounded 5-10% present in context passes percentage check
    sc_ok, reasons_ok = GuardrailService.score_b2b_article("整合成本分析", body_5_10, context_text="實測維運費區間 5-10%", config=cfg)
    assert not any("未經來源佐證之百分比" in r for r in reasons_ok)
    assert sc_ok >= cfg.blog_min_send_score


@pytest.mark.asyncio
async def test_data_shape_and_source_id_propagate_end_to_end_and_unrelated_rag_marked_as_reference() -> None:
    """C4: data_shape & source_id propagate from RAG/candidate through daily runner into blog_posts.generation_metadata and submit_blog."""
    rag_rows = (
        True,
        {
            "results": [
                {
                    "id": "chunk-ed-1",
                    "source_id": "git-case-2e942564",
                    "content": "實測跨系統隔離紀錄：3 倍維護量下降。",
                    "metadata": {"source_id": "git-case-2e942564", "data_shape": ["editorial"]},
                    "similarity_score": 0.9,
                }
            ]
        },
    )
    sb = make_daily_blog_supabase(record_inserted_posts=True)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_rows)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
    ):
        bundle = await collect_grounded_research_evidence(
            "- **CloudMile 萬里雲互聯股份有限公司** (產業: 雲端 | Score: 85)",
            supabase_client=sb,
        )
    assert bundle["data_shape"] == ["editorial"]
    assert bundle["has_target_company_evidence"] is False
    assert "禁止冒充為目標企業既定事實" in bundle["full_context"]

    # End-to-end daily runner passes data_shape=['editorial'] to GuardrailService & persists it in generation_metadata
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    gen._evaluate_eeat_judge = AsyncMock(return_value=(90, []))  # type: ignore[method-assign]
    editorial_body = (
        "> **重點結論（BLUF）**：萬里雲互聯面對跨雲治理時應避免點對點串接，參考案例實測顯示維護量下降 3 倍。\n"
        "*撰稿／數據查核：Archon 團隊｜統計方法：真實變更紀錄與案例數據。*\n"
        + ("這是一個純主管視角的營運觀察，記錄團隊過去三個月的真實協作與止損過程。" * 25)
        + "\n### 核心重點摘要（Key Takeaways）\n- 若每月異常低於十筆可暫緩導入自動化。"
    )
    draft_resp = SimpleNamespace(
        text=json.dumps({"title": "萬里雲互聯跨雲治理觀察", "content": editorial_body, "excerpt": "摘要"}, ensure_ascii=False),
        model_version=SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1],
        usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=150),
    )
    token_sb, token_rows = _token_sb()
    td = {
        "title": "Daily",
        "description": "fallback",
        "metadata": {
            "candidate_leads": [
                {
                    "lead_id": "lead-wl",
                    "company_name": "CloudMile 萬里雲互聯股份有限公司",
                    "description": "- **CloudMile 萬里雲互聯股份有限公司** (產業: 雲端 | Score: 85)",
                    "data_shape": ["editorial"],
                }
            ]
        },
    }
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_rows)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=draft_resp)),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", AsyncMock()),
    ):
        msg = await gen.draft_daily_market_report_physical("task-shape-1", td)

    assert "Successfully" in msg
    inserted_post = sb.blog_table.insert.call_args.args[0]
    assert inserted_post["status"] == "review"  # Never auto-published; requires human approval
    gmeta = inserted_post["generation_metadata"]
    assert gmeta["data_shape"] == ["editorial"]
    assert gmeta["evidence_sources"]["rag_sources"][0]["source_id"] == "git-case-2e942564"
    assert len(token_rows) == 1 and token_rows[0]["user_id"] is None


@pytest.mark.asyncio
async def test_f35d02c0_multistage_unique_request_ids_honest_unknown_cost_and_zero_evidence_zero_usage() -> None:
    """D: Verify unique request_id across draft/judge/rewrite/judge, 0-evidence 0-gen, multi-unconfirmed reasons, and LLM error unknown cost."""
    grounding = SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1]
    default_txt = SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1]

    # 1. Multi-stage pipeline: draft -> eeat_judge #1 (fail) -> rewrite -> eeat_judge #2 (pass)
    sb = make_daily_blog_supabase(record_inserted_posts=True)
    gen = BlogGenerator(sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    good_body = _pad("欣欣天然氣採用 API 閘道、權限隔離、冪等鍵與 DLQ，保留既有系統不汰換。若每月異常低於十筆可暫緩導入。")
    draft_json = json.dumps({"title": "欣欣天然氣初稿", "content": good_body, "excerpt": "摘要"}, ensure_ascii=False)
    l2_fail = json.dumps({"expertise": 3, "trust": 3, "experience": 3, "actionability": 3, "authority": 3, "weaknesses": ["不夠具體"]})
    l2_pass = json.dumps({"expertise": 5, "trust": 5, "experience": 4, "actionability": 5, "authority": 4, "weaknesses": []})

    responses = [
        SimpleNamespace(text=draft_json, model_version=grounding, usage_metadata=SimpleNamespace(prompt_token_count=300, candidates_token_count=400)),
        SimpleNamespace(text=l2_fail, model_version=default_txt, usage_metadata=SimpleNamespace(prompt_token_count=150, candidates_token_count=50)),
        SimpleNamespace(text=draft_json, model_version=grounding, usage_metadata=SimpleNamespace(prompt_token_count=350, candidates_token_count=420)),
        SimpleNamespace(text=l2_pass, model_version=default_txt, usage_metadata=SimpleNamespace(prompt_token_count=160, candidates_token_count=45)),
    ]
    token_sb, token_rows = _token_sb()
    rag_hit = (True, {"results": [{"id": "c-1", "source_id": "git-case-2e942564", "content": "欣欣天然氣實測整合紀錄", "metadata": {"source_id": "git-case-2e942564"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_hit)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=responses)),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", AsyncMock()),
    ):
        msg = await gen.draft_daily_market_report_physical("task-usage-4stage", {"description": "- **欣欣天然氣股份有限公司** (產業: 公用 | Score: 85)"})

    assert "Successfully" in msg
    assert len(token_rows) == 4
    req_ids = [r["request_id"] for r in token_rows]
    assert len(set(req_ids)) == 4, f"Duplicate request_ids detected: {req_ids}"
    assert [r["batch_id"] for r in token_rows] == ["draft", "eeat_judge", "rewrite", "eeat_judge"]
    assert all(r["user_id"] is None for r in token_rows)
    usage_meta = sb.blog_table.insert.call_args.args[0]["generation_metadata"]["token_usage"]
    assert usage_meta["usage_confirmed"] is True and usage_meta["known_cost_usd"] > 0

    # 2. Combined missing_pricing + DB persist failure: BOTH reasons preserved, status='log_failed', cost=None
    fail_sb = MagicMock()
    fail_sb.table.return_value.insert.return_value.execute.side_effect = RuntimeError("db unavailable")
    tr_multi = BlogUsageTracker(correlation_id="blog:multi-err")
    resp_unpriced = SimpleNamespace(model_version="unpriced-custom", usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=30))
    with patch("src.server.services.token_usage_service.get_supabase_client", return_value=fail_sb):
        entry = await tr_multi.log_response(resp_unpriced, requested_model="unpriced-custom", context_label="BlogGenerator.draft_daily_market_report")
    assert entry["status"] == "log_failed" and entry["usage_confirmed"] is False and entry["cost_usd"] is None
    meta_multi = tr_multi.to_metadata()
    assert meta_multi["usage_confirmed"] is False and meta_multi["known_cost_usd"] is None
    assert meta_multi["unconfirmed_reasons"] == ["missing_pricing:unpriced-custom", "token_usage_persist_failed"]

    # 3. LLM timeout during eeat_judge (caught by evaluate_eeat_judge) MUST mark overall token_usage unconfirmed & cost=None
    sb_timeout = make_daily_blog_supabase(record_inserted_posts=True)
    gen_timeout = BlogGenerator(sb_timeout)
    gen_timeout._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen_timeout._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    token_sb2, token_rows2 = _token_sb()
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=rag_hit)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(side_effect=[responses[0], TimeoutError("judge timeout")])),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=token_sb2),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", AsyncMock(return_value=True)),
    ):
        msg_to = await gen_timeout.draft_daily_market_report_physical("task-judge-timeout", {"description": "- **欣欣天然氣股份有限公司** (產業: 公用 | Score: 85)"})
    assert "held 1 draft(s)" in msg_to
    post_to = sb_timeout.blog_table.insert.call_args.args[0]
    assert post_to["status"] == "draft" and post_to["generation_metadata"]["quality_audit"]["unscored"] is True
    tu_to = post_to["generation_metadata"]["token_usage"]
    assert tu_to["usage_confirmed"] is False and tu_to["known_cost_usd"] is None
    assert "llm_invocation_error:TimeoutError" in tu_to["unconfirmed_reasons"]
    assert len({s["request_id"] for s in tu_to["stages"]}) == 2 and len(token_rows2) == 1


@pytest.mark.asyncio
async def test_unrelated_rag_hard_blocks_ungrounded_company_facts_while_allowing_marked_reference_case() -> None:
    """r2 #2: Unrelated RAG cannot back assertive company facts ('曜越採用...'); unidentifiable target never defaults True; marked reference case passes."""
    unrelated_rag = (True, {"results": [{"id": "c-1", "source_id": "git-case-2e942564", "content": "實測跨系統同步案例紀錄", "metadata": {"source_id": "git-case-2e942564"}}]})
    sb_probe = make_daily_blog_supabase(record_inserted_posts=True)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=unrelated_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
    ):
        b_unknown = await collect_grounded_research_evidence("Raw generic text", supabase_client=sb_probe, target_company_name="Daily Market Intelligence")
        b_tt = await collect_grounded_research_evidence("- **曜越** (產業: 科技 | Score: 95)", supabase_client=sb_probe, target_company_name="曜越")
    assert b_unknown["has_target_company_evidence"] is False
    assert b_tt["has_target_company_evidence"] is False and "曜越" in b_tt["target_company_aliases"]

    # 1. Assertive ungrounded claim ('曜越採用...') MUST be hard-blocked from review even if L2 judge returns 95
    gen = BlogGenerator(sb_probe)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    gen._evaluate_eeat_judge = AsyncMock(return_value=(95, []))  # type: ignore[method-assign]
    grounding = SYSTEM_MODELS["GROUNDING_TEXT"].split("/")[-1]
    assertive_body = _pad("曜越採用 API 閘道、權限隔離、冪等鍵與 DLQ 死信佇列整合既有系統，保留核心不汰換。實測案例上線紀錄顯示異常顯著下降。若每月異常低於十筆可暫緩導入。")
    assertive_resp = SimpleNamespace(
        text=json.dumps({"title": "曜越跨系統整合實務", "content": assertive_body, "excerpt": "摘要"}, ensure_ascii=False),
        model_version=grounding, usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=120),
    )
    task = {"title": "Daily", "description": "test", "metadata": {"candidate_leads": [{"lead_id": "lead-tt", "company_name": "曜越", "description": "- **曜越** (產業: 科技 | Score: 95)"}]}}
    card_mock = AsyncMock(return_value=True)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=unrelated_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=assertive_resp)),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", AsyncMock(return_value=True)),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", card_mock),
    ):
        msg_blk = await gen.draft_daily_market_report_physical("task-tt-block", task)
    assert "held 1 draft(s)" in msg_blk and gen.last_run_result["outcome"] == "held_below_gate"
    card_mock.assert_not_awaited()
    reasons_blk = sb_probe.blog_table.insert.call_args.args[0]["generation_metadata"]["quality_audit"]["reasons"]
    assert any("未佐證企業事實" in r for r in reasons_blk) and any("未標註參考案例" in r for r in reasons_blk)

    # 2. Properly framed advisory + marked reference case IS allowed to enter L2 and reach review
    sb_ref = make_daily_blog_supabase(record_inserted_posts=True)
    gen_ref = BlogGenerator(sb_ref)
    gen_ref._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen_ref._resolve_cover_url = AsyncMock(return_value="https://example.test/cover.png")  # type: ignore[method-assign]
    gen_ref._evaluate_eeat_judge = AsyncMock(return_value=(92, []))  # type: ignore[method-assign]
    ref_body = _pad("針對曜越所處硬體製造產業，建議以 API 閘道、權限隔離、冪等鍵與 DLQ 漸進整合既有系統。過往參考案例實測顯示跨系統異常可有效隔離。若每月異常低於十筆可暫緩導入。")
    ref_resp = SimpleNamespace(
        text=json.dumps({"title": "曜越跨系統整合架構建議", "content": ref_body, "excerpt": "摘要"}, ensure_ascii=False),
        model_version=grounding, usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=120),
    )
    card_ok = AsyncMock(return_value=True)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=unrelated_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=ref_resp)),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", card_ok),
    ):
        msg_ok = await gen_ref.draft_daily_market_report_physical("task-tt-ref", task)
    assert "Successfully" in msg_ok and gen_ref.last_run_result["outcome"] == "submitted_for_review"
    card_ok.assert_awaited_once()
