"""Unit tests for B2B blog quality scoring (45/70/85/100 tiers) and Telegram approval gating."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.blog_quality_settings import BlogQualityConfig, extract_lead_rag_query_and_website
from src.server.services.guardrail_service import GuardrailService
from src.server.services.marketing.blog_generator import BlogGenerator


def _pad_body(core: str, target_len: int = 620) -> str:
    filler = "企業在既有核心系統外疊加可稽核中介層時，應先盤點資料主權與例外處理流程，確保前線團隊能穩定追蹤每筆同步狀態。"
    text = core
    while len(text) < target_len:
        text += "\n" + filler
    return text


def test_score_b2b_article_four_tier_differentiation() -> None:
    """Verify strict 45 / 70 / 85 / 100 tier separation without hardcoded Archon bypass."""
    cfg = BlogQualityConfig()

    # 1. Stub / Red-flag (< 55)
    stub_score, _ = GuardrailService.score_b2b_article("短文", "Archon 很棒。", config=cfg)
    assert stub_score == 30

    slop_body = _pad_body("企業正積極打破孤島，Archon AI 賦能團隊提升 40% 效率。")
    slop_score, slop_reasons = GuardrailService.score_b2b_article("AI 賦能轉型", slop_body, config=cfg)
    assert slop_score < 55
    assert any("禁用詞" in r or "未經來源佐證之百分比" in r for r in slop_reasons)

    # 2. Generic Advisory (~60-72, < 85 gate)
    generic_body = _pad_body(
        "福又達生物科技在擴展生技電商業務時，同時維運多個平台與內部系統。"
        "團隊每天需要人工整理訂單與客戶資料，拉高維運成本並容易造成資料延遲。"
        "建議建立標準化 API 串接流程，讓銷售與行銷資料即時同步，進而提升團隊決策效率。"
    )
    generic_score, generic_reasons = GuardrailService.score_b2b_article(
        "生技電商如何打通跨系統資料斷層", generic_body, config=cfg
    )
    assert 55 <= generic_score < cfg.blog_min_send_score
    assert any("負向邊界" in r for r in generic_reasons)

    # 3. Grounded Architecture + Negative Boundary (85-88, passes gate without fabricated metrics)
    arch_body = _pad_body(
        "多數生技電商在擴張期同時維運 Cyberbiz 與 Salesforce，最常見的踩坑做法是點對點 Cron 互寫，"
        "一旦退貨或改電話就會出現雙寫衝突與靜默失敗。\n"
        "建議採取單一事實來源（SSOT）劃分與事件驅動中介層，每個 Webhook 事件強制帶入冪等鍵（idempotency_key）"
        "與死信佇列（DLQ）重試機制，確保不汰換既有核心系統即可安全整合。\n"
        "負向邊界：若每月跨系統異常少於十筆、或尚未釐清客戶主檔寫入權限，團隊不該急著導入自動化，應先用人工規則收斂。"
    )
    arch_score, arch_reasons = GuardrailService.score_b2b_article(
        "保留 Cyberbiz 與 Salesforce：生技電商打通跨系統同步的架構邊界", arch_body, config=cfg
    )
    assert cfg.blog_min_send_score <= arch_score <= cfg.blog_max_ungrounded_score
    assert arch_reasons == []

    # 4. Tier 1 Grounded Case Study (95-100, requires real context metrics + evidence terms)
    rag_context = "來源 [RAG] 實測專案案例紀錄：導入 Webhook 與 DLQ 後，429 錯誤從每週 47次 降為 0次，對帳工時從 6小時 降為 20分鐘。"
    tier1_body = _pad_body(
        arch_body + "\n實測專案案例紀錄顯示，改用 Webhook 與 DLQ 後，API 限流錯誤從每週 47次 降為 0次，對帳工時降為 20分鐘。"
    )
    tier1_score, _ = GuardrailService.score_b2b_article(
        "生技電商事件驅動整合實測案例", tier1_body, context_text=rag_context, config=cfg
    )
    assert tier1_score >= 95


def test_score_b2b_article_blocks_template_leak_and_ungrounded_company() -> None:
    """Option B: block template-parroting ('負面邊界條件') and context-company omission below 85."""
    cfg = BlogQualityConfig()
    leaked_body = _pad_body(
        "傳統能源公用事業在推進數位轉型時，常依賴點對點 API 呼叫與 RAG 知識庫查詢，"
        "導致權限控管混亂與 Schema 驗證失敗。\n"
        "建議建立中間層統一身分驗證與來源標記，無須更動核心資料庫。\n"
        "然而，團隊在導入此架構時必須注意負面邊界條件：若基礎網路環境尚未穩定，則不宜過早全面自動化部署，以免系統限制放大錯誤率。"
    )
    leaked_score, leaked_reasons = GuardrailService.score_b2b_article(
        "突破欣欣天然氣地端 AI 落地瓶頸",
        leaked_body,
        context_text="- 欣欣天然氣股份有限公司 (App工程師)",
        config=cfg,
    )
    assert leaked_score < cfg.blog_min_send_score
    assert any("樣板詞" in r for r in leaked_reasons)

    unaligned_score, unaligned_reasons = GuardrailService.score_b2b_article(
        "通用產業 AI 落地架構建議",
        arch_body := _pad_body(
            "企業常以 API 閘道與中介層搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列隔離寫入失敗，"
            "若每月異常低於十筆則不建議急著自動化。"
        ),
        context_text="- 欣欣天然氣股份有限公司 (App工程師)",
        config=cfg,
    )
    assert unaligned_score < cfg.blog_min_send_score
    assert any("未對齊 Context 目標企業名稱" in r for r in unaligned_reasons)
    assert len(arch_body) >= cfg.blog_min_length


def test_find_visual_structure_gaps_advisory_check() -> None:
    """Verify advisory visual B2B check flags text walls and passes visual post-2 structure."""
    gaps_text_wall = GuardrailService.find_visual_structure_gaps("這是一篇純文字長文，沒有圖也沒有表。")
    assert len(gaps_text_wall) == 4

    visual_post = (
        "```mermaid\nflowchart LR\nA-->B\n```\n"
        "| 項目 | As-Is | To-Be |\n| :--- | :--- | :--- |\n| 查詢 | 人工 | RAG |\n"
        "ROI 試算表：每月淨效益 +13,000\n"
    )
    assert GuardrailService.find_visual_structure_gaps(visual_post) == []


def test_eeat_weights_and_rag_intent_isolation() -> None:
    """Verify 30/25/20/15/10 E-E-A-T weights sum to 1.0 and RAG query strips English prompt boilerplate."""
    cfg = BlogQualityConfig()
    total_weight = (
        cfg.blog_eeat_weight_expertise
        + cfg.blog_eeat_weight_trust
        + cfg.blog_eeat_weight_experience
        + cfg.blog_eeat_weight_actionability
        + cfg.blog_eeat_weight_authority
    )
    assert total_weight == pytest.approx(1.0)
    assert cfg.compute_eeat_score({"expertise": 5, "trust": 5, "experience": 5, "actionability": 5, "authority": 5}) == 100
    assert cfg.compute_eeat_score({"expertise": 4, "trust": 4, "experience": 4, "actionability": 4, "authority": 4}) == 80

    polluted_desc = (
        "Please write an engaging 650-850 character Taiwan B2B executive marketing brief.\n\n"
        "- **欣欣天然氣股份有限公司** (產業: 公用事業 | Score: 82)\n"
        "  職缺: App工程師\n"
        "  痛點需求: 外勤回報與內部系統同步斷層\n"
        "  官網/連結: https://www.shinshingas.com.tw"
    )
    rag_query, site_url = extract_lead_rag_query_and_website(polluted_desc)
    assert "Please write an engaging" not in rag_query
    assert "欣欣天然氣股份有限公司" in rag_query
    assert site_url == "https://www.shinshingas.com.tw"


@pytest.mark.asyncio
async def test_layer2_eeat_judge_blocks_dry_tech_spec_and_approves_marketing_rewrite() -> None:
    """Layer 1 pass -> Layer 2 E-E-A-T judge rejects dry tech jargon (<85) -> rewrite passes (>=85)."""
    mock_sb = MagicMock()
    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="")  # type: ignore[method-assign]
    gen.execute_query = MagicMock(return_value=(True, {"data": [{"id": "post-eeat-1"}]}))  # type: ignore[method-assign]

    tech_draft = json.dumps(
        {
            "title": "欣欣天然氣系統架構設計",
            "content": _pad_body(
                "欣欣天然氣應導入中介層、冪等鍵與 DLQ 佇列，保留既有資料庫不汰換。若每月異常低於十筆則先別自動化。"
            ),
            "excerpt": "技術摘要",
            "key_points": ["a", "b", "c"],
            "used_references": ["欣欣天然氣"],
        },
        ensure_ascii=False,
    )
    l2_fail_judge = json.dumps(
        {"expertise": 4, "trust": 4, "experience": 3, "actionability": 2, "authority": 4, "weaknesses": ["過於工程教科書化，改用營運風險與白話價值"]},
        ensure_ascii=False,
    )
    marketing_rewrite = json.dumps(
        {
            "title": "欣欣天然氣如何不拆舊系統就補齊外勤對帳斷層？",
            "content": _pad_body(
                "欣欣天然氣的外勤回報與內部帳務系統若各自獨立，人工核對與稽核軌跡風險將成倍放大。"
                "建議保留既有地端系統不汰換，在外層加一道權限隔離與異常攔截機制。若每月異常低於十筆，先收斂表單即可先別自動化。"
            ),
            "excerpt": "營運顧問摘要",
            "key_points": ["a", "b", "c"],
            "used_references": ["欣欣天然氣"],
        },
        ensure_ascii=False,
    )
    l2_pass_judge = json.dumps(
        {"expertise": 5, "trust": 5, "experience": 4, "actionability": 5, "authority": 4, "weaknesses": []},
        ensure_ascii=False,
    )

    mock_tg = AsyncMock()
    with (
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(
                side_effect=[
                    MagicMock(text=tech_draft),
                    MagicMock(text=l2_fail_judge),
                    MagicMock(text=marketing_rewrite),
                    MagicMock(text=l2_pass_judge),
                ]
            ),
        ),
        patch("src.server.services.marketing.sales_pitch._fetch_company_website_snippet", AsyncMock(return_value="天然氣供應服務")),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-eeat", {"description": "- **欣欣天然氣股份有限公司**\n  官網/連結: https://example.com"})
        assert "Successfully" in msg
        mock_tg.assert_awaited_once()
        assert mock_tg.await_args.kwargs["ai_score"] >= 85
        eeat_inserted = mock_sb.table.return_value.insert.call_args.args[0]
        eeat_audit = eeat_inserted["generation_metadata"]["quality_audit"]
        assert eeat_audit["layer2_used"] is True
        assert eeat_audit["rewritten"] is True
        assert eeat_audit["kept_rewrite"] is True
        assert eeat_audit["passed"] is True
        assert eeat_audit["initial_score"] < 85
        assert eeat_audit["final_score"] >= 85


@pytest.mark.asyncio
async def test_draft_daily_market_report_gates_low_score_and_self_heals_on_rewrite() -> None:
    """Verify < 85 triggers targeted rewrite and still blocks Telegram if rewrite stays < 85."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    mock_sb.table.return_value.insert.return_value.execute.return_value.data = [{"id": "post-1"}]

    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="\n[RAG]: 衛利生技跨系統實測紀錄\n")  # type: ignore[method-assign]
    gen.execute_query = MagicMock(return_value=(True, {"data": [{"id": "post-1"}]}))  # type: ignore[method-assign]

    low_json = json.dumps(
        {
            "title": "一般產業趨勢觀察",
            "content": _pad_body("企業面臨數位斷層，建議整合系統與自動化流程以提升效率。"),
            "excerpt": "摘要",
            "key_points": ["a", "b", "c"],
            "used_references": ["衛利生技"],
        },
        ensure_ascii=False,
    )
    high_json = json.dumps(
        {
            "title": "生技電商跨系統整合架構邊界",
            "content": _pad_body(
                "面對 Cyberbiz 與 Salesforce 雙寫衝突，應以 SSOT 主從劃分搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列。"
                "若團隊尚未釐清主檔寫入權限，則不建議急著導入自動化。"
            ),
            "excerpt": "架構摘要",
            "key_points": ["a", "b", "c"],
            "used_references": ["衛利生技"],
        },
        ensure_ascii=False,
    )

    mock_tg = AsyncMock()
    weili_rag = (True, {"results": [{"id": "c-weili", "content": "衛利生技跨系統實測紀錄", "metadata": {"source_id": "git-case-weili01"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=weili_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(side_effect=[MagicMock(text=low_json), MagicMock(text=high_json)]),
        ),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-1", {"description": "衛利生技"})
        assert "held 1 draft(s)" in msg
        mock_tg.assert_not_awaited()
        eeat_inserted = mock_sb.table.return_value.insert.call_args.args[0]
        assert eeat_inserted["status"] == "draft"
        eeat_audit = eeat_inserted["generation_metadata"]["quality_audit"]
        assert eeat_audit["layer2_used"] is False
        assert eeat_audit["unscored"] is True
        assert eeat_audit["rewritten"] is True
        assert eeat_audit["kept_rewrite"] is True
        assert eeat_audit["passed"] is False
        assert eeat_audit["initial_score"] < 85
        assert eeat_audit["final_score"] >= 85

    # Now verify: if rewrite STILL fails < 85, status is 'draft' and Telegram is NOT called
    mock_tg_blocked = AsyncMock()
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=weili_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(side_effect=[MagicMock(text=low_json), MagicMock(text=low_json)]),
        ),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg_blocked),
    ):
        await gen.draft_daily_market_report_physical("task-2", {"description": "衛利生技"})
        mock_tg_blocked.assert_not_awaited()
        inserted_payload = mock_sb.table.return_value.insert.call_args.args[0]
        assert inserted_payload["status"] == "draft"
        assert inserted_payload["ai_score"] < 85
        audit = inserted_payload["generation_metadata"]["quality_audit"]
        assert audit["final_score"] == inserted_payload["ai_score"]
        assert audit["initial_score"] < 85
        assert audit["passed"] is False
        assert audit["rewritten"] is True
        assert audit["kept_rewrite"] is False
        assert audit["layer2_used"] is False
        assert audit["unscored"] is True
        assert audit["min_score"] == 85
        assert isinstance(audit["reasons"], list) and audit["reasons"]
        assert isinstance(audit["git_sha"], str) and audit["git_sha"]
        assert isinstance(audit["evaluated_at"], str) and audit["evaluated_at"]


def test_generic_terms_capped_below_100() -> None:
    """Phase 5.44: generic terms ('專案', '經驗', '來源') must NOT grant full evidence bonus to reach 100."""
    cfg = BlogQualityConfig()
    template_body = _pad_body(
        "我是 Archon。企業在推動跨部門專案時，常因過去經驗與系統整合斷層導致人工覆核負擔增加，"
        "建議建立權限隔離與稽核軌跡中介層。\n"
        "然而，若每月例外異常案件極少，現階段則不需急著投入自動化開發。"
    )
    score, _ = GuardrailService.score_b2b_article(
        "告別跨系統人工搬磚", template_body, context_text="來源：專案經驗整理", config=cfg
    )
    assert score <= cfg.blog_max_ungrounded_score
    assert score < 100


@pytest.mark.asyncio
async def test_submit_blog_uses_ssot_min_send_score() -> None:
    """Phase 5.44: submit_blog must enforce BlogQualityConfig.blog_min_send_score (85) instead of hardcoded < 50."""
    from src.server.services.marketing.blog_generator import BlogGenerator

    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "post-1", "title": "一般產業文章", "content": _pad_body("企業流程需要人工覆核與權限隔離。")}]
    )
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[{}])
    mock_sb.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])

    gen = BlogGenerator(mock_sb)
    ok, res = await gen.submit_blog("post-1")
    assert ok is True
    assert 50 <= res["ai_score"] < 85
    assert res["status"] == "changes_requested"
    assert gen._resolve_post_status(84) == "draft"
    assert gen._resolve_post_status(85) == "review"


@pytest.mark.asyncio
async def test_daily_market_report_candidate_fallback_and_short_circuit() -> None:
    """Phase 6.5: if candidate #1 scores < 85, fall back to candidate #2 and short-circuit on pass."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])
    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="\n[RAG]: 物流跨系統整合實測紀錄\n")  # type: ignore[method-assign]
    gen._evaluate_eeat_judge = AsyncMock(return_value=(90, []))  # type: ignore[method-assign]
    gen.execute_query = MagicMock(return_value=(True, {"data": [{"id": "post-fallback-2"}]}))  # type: ignore[method-assign]

    low_json = json.dumps(
        {"title": "一般觀察", "content": _pad_body("企業面臨斷層，建議整合流程。"), "excerpt": "摘要"},
        ensure_ascii=False,
    )
    high_json = json.dumps(
        {
            "title": "士盟集團國際通運跨系統整合架構邊界",
            "content": _pad_body(
                "士盟集團面對多系統雙寫衝突，應以 SSOT 主從劃分搭配 Webhook、冪等鍵（idempotency）與 DLQ 死信佇列，"
                "實測案例上線紀錄顯示異常攔截與人工覆核數據顯著改善。"
                "若團隊尚未釐清主檔寫入權限，則不建議急著導入自動化。"
            ),
            "excerpt": "架構摘要",
        },
        ensure_ascii=False,
    )
    task_data = {
        "title": "Daily Market Intelligence",
        "description": "窩客商務中心",
        "metadata": {
            "candidate_leads": [
                {"company_name": "窩客商務中心", "description": "窩客商務中心"},
                {"company_name": "士盟集團", "description": "士盟集團"},
                {"company_name": "第三家", "description": "第三家"},
            ]
        },
    }
    mock_tg_card = AsyncMock()
    logistics_rag = (True, {"results": [{"id": "c-logi", "content": "物流跨系統整合實測紀錄", "metadata": {"source_id": "git-case-logi01"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=logistics_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(side_effect=[MagicMock(text=low_json), MagicMock(text=low_json), MagicMock(text=high_json)]),
        ),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg_card),
    ):
        msg = await gen.draft_daily_market_report_physical("task-fb", task_data)
    assert "Successfully" in msg
    mock_tg_card.assert_awaited_once()
    assert mock_sb.table.return_value.insert.call_count == 2


@pytest.mark.asyncio
async def test_daily_market_report_all_candidates_fail_sends_telegram_summary() -> None:
    """Phase 6.5: if all candidates fail < 85, send a closed-loop Telegram HTML escalation summary."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])
    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="")  # type: ignore[method-assign]
    gen._evaluate_eeat_judge = AsyncMock(return_value=(90, []))  # type: ignore[method-assign]
    gen.execute_query = MagicMock(return_value=(True, {"data": [{"id": "post-draft"}]}))  # type: ignore[method-assign]

    low_json = json.dumps(
        {"title": "一般觀察", "content": _pad_body("企業面臨斷層，建議整合流程。"), "excerpt": "摘要"},
        ensure_ascii=False,
    )
    task_data = {
        "title": "Daily Market Intelligence",
        "description": "窩客商務中心",
        "metadata": {
            "candidate_leads": [
                {"company_name": "窩客商務中心", "description": "窩客商務中心"},
                {"company_name": "士盟集團", "description": "士盟集團"},
            ]
        },
    }
    mock_tg_card = AsyncMock()
    mock_tg_msg = AsyncMock(return_value=True)
    grounded_rag = (True, {"results": [{"id": "c-fail-case", "content": "跨系統同步實測紀錄", "metadata": {"source_id": "git-case-fail01"}}]})
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=grounded_rag)),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(side_effect=[MagicMock(text=low_json), MagicMock(text=low_json), MagicMock(text=low_json), MagicMock(text=low_json)]),
        ),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg_card),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg_msg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-all-fail", task_data)
    assert "held 2 draft(s)" in msg
    mock_tg_card.assert_not_awaited()
    mock_tg_msg.assert_awaited_once()
    sent_html = mock_tg_msg.await_args.args[0]
    assert "窩客商務中心" in sent_html and "士盟集團" in sent_html
    assert mock_tg_msg.await_args.kwargs["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_keep_better_preserves_initial_draft_when_rewrite_regresses() -> None:
    """When rewrite scores lower than initial draft (e.g. 73 -> 50), keep initial draft with kept_rewrite=False."""
    from src.server.services.marketing.blog_research_audit import score_and_rewrite_draft

    cfg = BlogQualityConfig()
    initial_obj = {
        "title": "測試公司系統隔離",
        "content": _pad_body("測試公司採用 API 閘道與權限隔離，保留舊系統不汰換。"),
    }
    worse_rewrite = {
        "title": "一般觀察",
        "content": "過短的退步草稿。",
    }
    audit_out: dict[str, object] = {}

    async def _gen_json(prompt: str, sys_prompt: str, label: str) -> tuple[str, dict[str, object]]:
        return json.dumps(worse_rewrite, ensure_ascii=False), worse_rewrite

    async def _judge(title: str, content: str, ctx: str, bcfg: object) -> tuple[int, list[str]] | None:
        return None

    best_obj, best_t, _, best_s, _ = await score_and_rewrite_draft(
        initial_obj,
        json.dumps(initial_obj, ensure_ascii=False),
        "測試公司",
        "sys",
        "預設標題",
        cfg,
        generate_json_fn=_gen_json,
        evaluate_judge_fn=_judge,
        audit_out=audit_out,
    )
    assert best_obj is initial_obj
    assert best_t == "測試公司系統隔離"
    assert best_s == audit_out["initial_score"]
    assert audit_out["rewritten"] is True
    assert audit_out["kept_rewrite"] is False
    assert audit_out["layer2_used"] is False
    assert audit_out["unscored"] is True
    assert audit_out["passed"] is False


def test_find_visual_structure_gaps_accepts_https_image_and_respects_text_only() -> None:
    """Valid HTTP(S) image links satisfy visual check; text_only skips forced charts/ROI."""
    with_png = (
        "![架構對比](https://example.com/arch.png)\n\n"
        "| 維度 | As-Is | To-Be |\n| --- | --- | --- |\n| 狀態 | 舊 | 新 |\n\n"
        "ROI 試算公式如下。"
    )
    assert GuardrailService.find_visual_structure_gaps(with_png) == []

    no_visual = (
        "| 維度 | As-Is | To-Be |\n| --- | --- | --- |\n| 狀態 | 舊 | 新 |\n"
    )
    gaps_default = GuardrailService.find_visual_structure_gaps(no_visual)
    assert any("圖片連結" in g for g in gaps_default)
    assert any("ROI" in g for g in gaps_default)

    gaps_text_only = GuardrailService.find_visual_structure_gaps(no_visual, data_shape=["text_only"])
    assert gaps_text_only == []


def test_find_visual_structure_gaps_editorial_mode_uses_ssot_markers() -> None:
    """Editorial mode requires BLUF, attribution, takeaways, and visual link instead of rigid table."""
    editorial_ok = (
        "> **重點結論（BLUF）**：月度統計顯示問題集中於隔離與契約。\n\n"
        "*撰稿／數據查核：Archon 團隊｜統計方法：近 3 個月真實紀錄。*\n\n"
        "![月度數據](https://example.com/editorial.png)\n\n"
        "### 核心重點摘要（Key Takeaways）\n- 重點一"
    )
    assert GuardrailService.find_visual_structure_gaps(editorial_ok, data_shape=["editorial"]) == []

    missing_all = "一段沒有結論、沒有署名、沒有摘要、也沒有圖的普通文字。"
    gaps = GuardrailService.find_visual_structure_gaps(missing_all, data_shape=["editorial"])
    assert len(gaps) == 4


def test_score_b2b_article_separates_technical_and_editorial_modes() -> None:
    """Editorial mode scores BLUF/attribution/takeaways instead of requiring backend arch terms."""
    cfg = BlogQualityConfig()
    plain_filler = "這是一個純主管視角的營運觀察，記錄團隊過去三個月的真實協作與止損過程。" * 25
    editorial_body = (
        "> **重點結論（BLUF）**：過去三個月實測顯示維護量上升 3 倍，實測案例與數據紀錄如下。\n"
        "*撰稿／數據查核：Archon 團隊｜統計方法：真實變更紀錄。*\n"
        f"{plain_filler}\n"
        "### 核心重點摘要（Key Takeaways）\n- 若異常次數為零則不需要重構。"
    )
    tech_score, tech_reasons = GuardrailService.score_b2b_article(
        "月度營運觀察", editorial_body, context_text="3 倍 實測", config=cfg
    )
    ed_score, ed_reasons = GuardrailService.score_b2b_article(
        "月度營運觀察", editorial_body, context_text="3 倍 實測", config=cfg, data_shape=["editorial"]
    )
    assert ed_score > tech_score
    assert ed_score == 88
    assert tech_score == 85
    assert ed_reasons == []
    assert any("工程實作機制" in r for r in tech_reasons)

    # Reverse proof 1: missing 1 of 3 editorial elements (2/3) must NOT earn full editorial bonus
    two_of_three = (
        "> **重點結論（BLUF）**：過去三個月實測顯示維護量上升 3 倍，實測案例與數據紀錄如下。\n"
        f"{plain_filler}\n"
        "### 核心重點摘要（Key Takeaways）\n- 若異常次數為零則不需要重構。"
    )
    partial_score, partial_reasons = GuardrailService.score_b2b_article(
        "月度營運觀察", two_of_three, context_text="3 倍 實測", config=cfg, data_shape=["editorial"]
    )
    assert partial_score < ed_score
    assert any("僅命中 2 項" in r for r in partial_reasons)

    # Reverse proof 2: editorial article missing BLUF/attribution/takeaways loses the editorial bonus
    plain_body = f"過去三個月維護量上升 3 倍，實測案例與數據紀錄顯示異常為零則不需要重構。\n{plain_filler}"
    plain_score, plain_reasons = GuardrailService.score_b2b_article(
        "月度營運觀察", plain_body, context_text="3 倍 實測", config=cfg, data_shape=["editorial"]
    )
    assert plain_score <= partial_score < ed_score
    assert any("編輯結構要素" in r for r in plain_reasons)

    # Reverse proof 3: missing negative boundary applies half-bonus penalty so it stays strictly < 85
    no_neg_body = (
        "> **重點結論（BLUF）**：過去三個月實測顯示維護量上升 3 倍，實測案例與數據紀錄如下。\n"
        "*撰稿／數據查核：Archon 團隊｜統計方法：真實變更紀錄。*\n"
        f"{plain_filler}\n"
        "### 核心重點摘要（Key Takeaways）\n- 建議立即全面導入。"
    )
    no_neg_score, no_neg_reasons = GuardrailService.score_b2b_article(
        "月度營運觀察", no_neg_body, context_text="3 倍 實測", config=cfg, data_shape=["editorial"]
    )
    assert no_neg_score == 78
    assert no_neg_score < cfg.blog_min_send_score
    assert any("負向邊界" in r for r in no_neg_reasons)


def test_has_grounded_evidence_pack_blocks_empty_and_allows_verified_sources() -> None:
    """Evidence gate stops ungrounded cold-drafting and allows only verified DB/RAG/official-site evidence."""
    from src.server.services.marketing.blog_research_audit import has_grounded_evidence_pack

    assert has_grounded_evidence_pack({}, "陌生公司簡介") is False and has_grounded_evidence_pack({"metadata": {}}, "") is False
    assert has_grounded_evidence_pack({"metadata": {"source_id": "git-case-2e942564"}}, "") is False
    assert has_grounded_evidence_pack({"metadata": {"evidence_pack": {"sha": "abc"}}}, "") is False
    assert has_grounded_evidence_pack({}, "公司背景\n[RAG]: 實測紀錄") is False
    assert has_grounded_evidence_pack({}, "公司背景\n[官網實證摘要]: 官方資訊") is False
    assert has_grounded_evidence_pack({}, "", evidence_bundle={"rag_sources": [{"source_id": "git-case-2e942564", "content": "實測紀錄"}]}) is True
    assert has_grounded_evidence_pack({}, "", evidence_bundle={"website_summary": {"url": "https://example.com", "snippet": "官方產品與服務資訊"}}) is True


@pytest.mark.asyncio
async def test_score_and_rewrite_draft_threads_data_shape_editorial() -> None:
    """score_and_rewrite_draft must forward data_shape=['editorial'] to GuardrailService."""
    from src.server.services.marketing.blog_research_audit import score_and_rewrite_draft

    cfg = BlogQualityConfig()
    plain_filler = "這是一個純主管視角的營運觀察，記錄團隊過去三個月的真實協作與止損過程。" * 25
    ed_obj = {
        "title": "月度營運觀察",
        "content": (
            "> **重點結論（BLUF）**：過去三個月實測顯示維護量上升 3 倍，實測案例與數據紀錄如下。\n"
            "*撰稿／數據查核：Archon 團隊｜統計方法：真實變更紀錄。*\n"
            f"{plain_filler}\n"
            "### 核心重點摘要（Key Takeaways）\n- 若異常次數為零則不需要重構。"
        ),
    }
    audit_out: dict[str, object] = {}

    async def _gen_json(p: str, s: str, lbl: str) -> tuple[str, dict[str, object]]:
        return json.dumps(ed_obj, ensure_ascii=False), ed_obj

    async def _judge(t: str, c: str, ctx: str, bcfg: object) -> tuple[int, list[str]] | None:
        return (91, [])

    _, _, _, fs, _ = await score_and_rewrite_draft(
        ed_obj,
        json.dumps(ed_obj, ensure_ascii=False),
        "3 倍 實測",
        "sys",
        "預設標題",
        cfg,
        generate_json_fn=_gen_json,
        evaluate_judge_fn=_judge,
        audit_out=audit_out,
        data_shape=["editorial"],
    )
    assert audit_out["initial_score"] == 91
    assert fs == 91
    assert audit_out["passed"] is True
    assert audit_out["layer2_used"] is True


@pytest.mark.asyncio
async def test_draft_daily_market_report_skips_llm_when_no_evidence_pack() -> None:
    """When candidate has zero grounded evidence, BlogGenerator must NOT call LLM or insert draft."""
    mock_sb = MagicMock()
    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="")  # type: ignore[method-assign]

    mock_llm = AsyncMock()
    mock_tg_msg = AsyncMock(return_value=True)
    with (
        patch("src.server.services.search.rag_service.RAGService.perform_rag_query", AsyncMock(return_value=(True, {"results": []}))),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="Rule: keep concise")),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", mock_llm),
        patch("src.server.services.system.telegram_service.telegram_service.send_message", mock_tg_msg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-no-ev", {"description": "陌生公司名稱"})
    assert "Skipped Daily Market Intelligence" in msg
    assert len(gen.last_skip_reasons) == 1
    assert gen.last_skip_reasons[0]["reason"] == "no_verified_rag_source_or_official_website_summary"
    mock_llm.assert_not_awaited()
    mock_sb.table.return_value.insert.assert_not_called()
