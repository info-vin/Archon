"""Phase 7.1 Wave 3 tests: Actionable Daily buttons, L5 Feedback Memory, and Branded Editorial Covers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.settings import NotificationConfig
from src.server.services.marketing.blog_lifecycle_service import (
    fetch_recent_blog_feedback_rules,
    generate_branded_cover_url,
)
from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
from src.server.services.system.telegram_executive_card import (
    ExecutiveDecisionAction,
    dispatch_daily_action_bar,
    handle_executive_decision_callback,
)


def _make_query_sb(table_rows: dict[str, list[dict]]) -> MagicMock:
    sb = MagicMock()

    def _table(name: str) -> MagicMock:
        tbl = MagicMock()
        sel = MagicMock()
        for attr in ("eq", "in_", "lt", "order", "limit"):
            getattr(sel, attr).return_value = sel
        sel.not_ = sel
        sel.execute.return_value = SimpleNamespace(data=table_rows.get(name, []))
        tbl.select.return_value = sel
        return tbl

    sb.table.side_effect = _table
    return sb


def test_l5_blog_and_lead_feedback_rules_extract_clean_avoidance_lists() -> None:
    sb = _make_query_sb(
        {
            "blog_posts": [
                {"review_notes": "Rejected via Telegram"},
                {"review_notes": "樣板套話過多，缺乏實證數據"},
                {"review_notes": "樣板套話過多，缺乏實證數據"},
                {"review_notes": "標題過長且未點出 ROI"},
            ],
            "leads": [
                {"company_name": "補教機構 A", "auto_archived_reason": "education_x_class"},
                {"company_name": "微型行號 B", "lost_reason": "budget_mismatch"},
            ],
        }
    )
    blog_rules = fetch_recent_blog_feedback_rules(sb, limit=5)
    assert blog_rules == ["樣板套話過多，缺乏實證數據", "標題過長且未點出 ROI"]

    lead_rules = LeadLifecycleService(sb).fetch_recent_negative_rules(limit=5)
    assert lead_rules == ["補教機構 A: education_x_class", "微型行號 B: budget_mismatch"]


@pytest.mark.asyncio
async def test_dispatch_daily_action_bar_sends_valid_inline_buttons() -> None:
    sb = _make_query_sb(
        {
            "leads": [{"id": "l1", "company_name": "靜安健康", "enrichment_score": 88}],
            "blog_posts": [{"id": "b1"}],
        }
    )
    posted: list[tuple[str, dict]] = []

    async def _fake_post(method: str, payload: dict, _cfg: NotificationConfig) -> dict:
        posted.append((method, payload))
        return {"ok": True}

    with (
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.get_config", new=AsyncMock(return_value=NotificationConfig(TELEGRAM_TO="12345"))),
        patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway._post_telegram_api", side_effect=_fake_post),
    ):
        sent = await dispatch_daily_action_bar(sb)

    assert sent is True
    assert len(posted) == 1
    buttons = posted[0][1]["reply_markup"]["inline_keyboard"][0]
    assert len(buttons) == 2
    for btn in buttons:
        assert len(btn["callback_data"].encode("utf-8")) <= 64


@pytest.mark.asyncio
async def test_executive_callback_repush_stalled_leads_closes_loop() -> None:
    sb = _make_query_sb({"leads": [{"id": "l1", "company_name": "福又達", "enrichment_score": 90}]})
    post_api = AsyncMock(return_value={"ok": True})

    with patch("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway.send_lead_action_card", new=AsyncMock(return_value=True)) as mock_push:
        res = await handle_executive_decision_callback(
            ExecutiveDecisionAction.REPUSH_STALLED_LEADS.value,
            "daily",
            "12345",
            "cb-1",
            NotificationConfig(),
            post_api,
            supabase_client=sb,
        )

    assert res["action"] == ExecutiveDecisionAction.REPUSH_STALLED_LEADS.value
    mock_push.assert_awaited_once()


@pytest.mark.asyncio
async def test_generate_branded_cover_url_uploads_editorial_png_and_returns_public_url() -> None:
    sb = MagicMock()
    bucket = MagicMock()
    bucket.upload.return_value = {"Key": "blog_covers/cover_123.png"}
    bucket.get_public_url.return_value = "https://example.supabase.co/storage/v1/object/public/archon_documents/blog_covers/cover_123.png"
    sb.storage.from_.return_value = bucket

    with patch("src.server.services.system.briefing_renderer.render_briefing_assets", new=AsyncMock(return_value=(b"\x89PNGfake", b"%PDF"))):
        url = await generate_branded_cover_url(sb, "台灣製造業 AI 落地", "摘要", fallback_url="https://fallback.test/img.png")

    assert url.startswith("https://example.supabase.co/")
    bucket.upload.assert_called_once()
