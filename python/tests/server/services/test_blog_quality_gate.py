"""Unit tests for B2B blog quality scoring (45/70/85/100 tiers) and Telegram approval gating."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.blog_quality_settings import BlogQualityConfig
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


@pytest.mark.asyncio
async def test_draft_daily_market_report_gates_low_score_and_self_heals_on_rewrite() -> None:
    """Verify < 85 triggers targeted rewrite and still blocks Telegram if rewrite stays < 85."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    mock_sb.table.return_value.insert.return_value.execute.return_value.data = [{"id": "post-1"}]

    gen = BlogGenerator(mock_sb)
    gen._find_existing_daily_blog_post_id = MagicMock(return_value=None)  # type: ignore[method-assign]
    gen._get_expert_style_context = AsyncMock(return_value="")  # type: ignore[method-assign]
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
    with (
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            AsyncMock(side_effect=[MagicMock(text=low_json), MagicMock(text=high_json)]),
        ),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_blog_approval_card", mock_tg),
    ):
        msg = await gen.draft_daily_market_report_physical("task-1", {"description": "衛利生技"})
        assert "Successfully" in msg
        mock_tg.assert_awaited_once()
        assert mock_tg.await_args.kwargs["ai_score"] >= 85

    # Now verify: if rewrite STILL fails < 85, status is 'draft' and Telegram is NOT called
    mock_tg_blocked = AsyncMock()
    with (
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
