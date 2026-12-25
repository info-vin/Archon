"""Unit and real-render tests for BriefingRenderer, BriefingPayloads (Scheme C), and Telegram send_document."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.settings import NotificationConfig
from src.server.services.system.briefing_payloads import (
    build_editorial_deck_payload,
    build_swiss_deck_payload,
    fetch_latest_published_blog_ref,
)
from src.server.services.system.briefing_renderer import (
    BriefingTheme,
    render_briefing_assets,
    render_briefing_html,
)
from src.server.services.system.telegram_blog_handlers import (
    handle_blog_callback_query,
    send_editorial_approval_photo,
)
from src.server.services.system.telegram_lead_handlers import TelegramLeadAction, handle_lead_callback_query
from src.server.services.system.telegram_service import TelegramService, telegram_service


def test_render_briefing_html_uses_pingfang_and_escapes_xss() -> None:
    swiss_payload = build_swiss_deck_payload(
        company="台萬<script>alert(1)</script>工業",
        job_title="AI 整合專員",
        pitch_content="1. 解決 ERP 斷鏈痛點\n2. 建立輕量 API 中介層\n3. 提升 3x 效率",
        market_ref="《雙北 AI 轉型研報》（Archon Insights）",
    )
    swiss_html = render_briefing_html(swiss_payload, BriefingTheme.SWISS)
    assert "PingFang TC" in swiss_html
    assert "Songti" not in swiss_html
    assert "#FFFFFF" in swiss_html
    assert "<script>" not in swiss_html
    assert "&lt;script&gt;" in swiss_html
    assert "MARKET REF" in swiss_html

    editorial_payload = build_editorial_deck_payload(
        title="傳統製造業 AI 決策系統觀察",
        excerpt="雙北製造業加速導入決策自動化。",
        key_points=["企業痛點在跨系統斷鏈", "從單點工具走向稽核閉環"],
        used_references=["MARWI GROUP 台萬工業 (Score 95)"],
        ai_score=92,
        word_count=1500,
    )
    editorial_html = render_briefing_html(editorial_payload, BriefingTheme.EDITORIAL)
    assert "PingFang TC" in editorial_html
    assert "Songti" not in editorial_html
    assert "#FAF8F5" in editorial_html
    assert "關鍵剖析對象" in editorial_html
    assert "20 分鐘" in editorial_html


def test_fetch_latest_published_blog_ref_is_non_blocking() -> None:
    mock_sb = MagicMock()
    mock_sb.table.side_effect = RuntimeError("DB offline")
    assert fetch_latest_published_blog_ref(mock_sb) is None

    ok_sb = MagicMock()
    exec_mock = ok_sb.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute
    exec_mock.return_value = MagicMock(data=[{"title": "2026 雙北製造業 AI 洞察"}])
    ref = fetch_latest_published_blog_ref(ok_sb)
    assert ref == "《2026 雙北製造業 AI 洞察》（Archon Insights）"


@pytest.mark.asyncio
async def test_render_briefing_assets_produces_real_png_and_pdf() -> None:
    payload = build_swiss_deck_payload(
        company="台萬工業",
        job_title="AI 應用整合專員",
        pitch_content="1. 串接 ERP\n2. 自動化異常稽核\n3. 提升 3 倍回應效率",
    )
    png_bytes, pdf_bytes = await render_briefing_assets(payload, BriefingTheme.SWISS)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png_bytes) > 10_000
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5_000


@pytest.mark.asyncio
async def test_telegram_service_send_document_uses_pdf_endpoint() -> None:
    svc = TelegramService()
    with patch.object(svc, "_send_media", new_callable=AsyncMock, return_value=True) as mock_media:
        ok = await svc.send_document(b"%PDF-1.4", caption="test pdf", filename="deck.pdf")
    assert ok is True
    mock_media.assert_awaited_once()
    kwargs = mock_media.await_args.kwargs
    assert kwargs["endpoint"] == "sendDocument"
    assert kwargs["field_name"] == "document"
    assert kwargs["proxy_b64_key"] == "document_base64"
    assert kwargs["mime_type"] == "application/pdf"


def test_payload_builders_do_not_fabricate_default_metrics() -> None:
    ed = build_editorial_deck_payload(title="無評分測試")
    assert ed["metrics"][0]["index_label"] == "INDUSTRY FOCUS"
    assert ed["metrics"][0]["metric_value"] == "B2B 企業"
    assert ed["metrics"][1]["index_label"] == "NEXT STEP"
    assert ed["metrics"][1]["metric_value"] == f"{NotificationConfig().b2b_meeting_minutes} 分鐘"

    cfg = NotificationConfig()
    sw_empty = build_swiss_deck_payload(company="測試_公司", job_title="工程師", config=cfg)
    assert [c["metric_value"] for c in sw_empty["columns"]] == ["待驗證", "待驗證", "待驗證"]
    sw_empty_str = str(sw_empty)
    for banned in ("ZERO", "雙北", "B2B 企業營運", "不汰換既有系統", "保留既有 ERP"):
        assert banned not in sw_empty_str
    assert "_" not in sw_empty["headline"]
    assert sw_empty["scqa_complication"] != sw_empty["columns"][0]["body"]
    assert sw_empty.get("scqa_situation") and sw_empty.get("scqa_complication")

    sw_real = build_swiss_deck_payload(
        company="台萬工業",
        job_title="AI 工程師",
        trigger_event="新增 3 個自動化職缺",
        benchmark_metric="停機平均 US$300K/hr",
        proof_point="git-case-2e942564 隔離修復",
        config=cfg,
    )
    assert [c["metric_value"] for c in sw_real["columns"]] == ["觸發訊號", "已附基準", "實戰佐證"]
    assert "新增 3 個自動化職缺" in sw_real["headline"]
    assert "停機平均 US$300K/hr" in sw_real["scqa_complication"]
    assert "git-case-2e942564 隔離修復" in sw_real["subtitle"]

    from src.server.services.system.briefing_payloads import build_bmc_deck_payload

    bmc = build_bmc_deck_payload(target_title="測試潛客", references=["衛利生物科技"], industry="生醫", config=cfg)
    assert set((bmc.get("bmc_blocks") or {}).keys()) == {"kp", "ka", "kr", "vp", "cr", "ch", "cs", "cost", "rev"}
    bmc_html = render_briefing_html(bmc, BriefingTheme.BMC, config=cfg)
    assert "衛利生物科技" in bmc_html and "INTERNAL BMC" in bmc_html
    for banned in ("Alice（探勘）", "LinkedIn X-Ray", "招募與官網訊號", "醫療/製造合規", "14 天", "30 天"):
        assert banned not in bmc_html
    assert "待驗證" in bmc_html


@pytest.mark.asyncio
async def test_bob_editorial_approval_sends_png_and_post_approve_pdf() -> None:
    cfg = NotificationConfig()
    long_text = "A" * 1100
    with (
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", new_callable=AsyncMock, return_value=(b"PNG", b"PDF")),
        patch.object(telegram_service, "send_photo", new_callable=AsyncMock, return_value=True) as mock_photo,
        patch.object(telegram_service, "send_message", new_callable=AsyncMock, return_value=True) as mock_msg,
    ):
        sent = await send_editorial_approval_photo(
            post_id="12345678-aaaa-bbbb-cccc-1234567890ab",
            title="社論測試",
            excerpt="摘要",
            content="正文",
            ai_score=90,
            key_points=["重點一"],
            used_references=["來源一"],
            payload={"text": long_text, "parse_mode": "HTML", "reply_markup": {"inline_keyboard": []}},
            config=cfg,
        )
    assert sent is True
    mock_photo.assert_awaited_once()
    assert mock_photo.await_args.kwargs["parse_mode"] == "HTML"
    mock_msg.assert_awaited_once_with(long_text, parse_mode="HTML")

    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"title": "社論測試", "content": "正文", "ai_score": 90}]
    )
    post_api_fn = AsyncMock(return_value={"ok": True})
    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=mock_sb),
        patch("src.server.services.marketing.content_handler.ApprovalManager") as mock_mgr_cls,
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", new_callable=AsyncMock, return_value=(b"PNG", b"PDF")),
        patch.object(telegram_service, "send_document", new_callable=AsyncMock, return_value=True) as mock_doc,
    ):
        mock_mgr_cls.return_value.process_approval = AsyncMock(return_value=True)
        res = await handle_blog_callback_query(
            action_raw="bg_ok",
            post_id="12345678-aaaa-bbbb-cccc-1234567890ab",
            chat_id="100",
            callback_id="cb1",
            config=cfg,
            post_api_fn=post_api_fn,
        )
    assert res["status"] == "processed"
    mock_doc.assert_awaited_once()
    assert mock_doc.await_args.kwargs["filename"] == "bob_editorial_12345678.pdf"
    assert mock_doc.await_args.kwargs["reply_markup"] is None


@pytest.mark.asyncio
async def test_bob_editorial_approval_prefers_public_hero_png_over_bmc() -> None:
    cfg = NotificationConfig()
    fake_png = b"\x89PNG\r\n\x1a\nfakehero"

    async def _aiter() -> Any:
        yield fake_png

    mock_resp = MagicMock(status_code=200, headers={"content-length": str(len(fake_png))})
    mock_resp.aiter_bytes = _aiter
    mock_stream_cm = AsyncMock()
    mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_stream_cm.__aexit__ = AsyncMock(return_value=False)
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_stream_cm
    mock_client_cm = AsyncMock()
    mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client_cm.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("src.server.services.system.telegram_blog_handlers.httpx.AsyncClient", return_value=mock_client_cm),
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", new_callable=AsyncMock) as mock_bmc,
        patch.object(telegram_service, "send_photo", new_callable=AsyncMock, return_value=True) as mock_photo,
    ):
        sent = await send_editorial_approval_photo(
            post_id="12345678-aaaa-bbbb-cccc-1234567890ab",
            title="編輯風測試",
            excerpt="摘要",
            content="正文",
            ai_score=88,
            key_points=["重點一"],
            used_references=["來源一"],
            image_url="https://example.supabase.co/storage/v1/object/public/blog_assets/editorial/test.png",
            payload={"text": "<b>測試</b>", "parse_mode": "HTML", "reply_markup": {"inline_keyboard": []}},
            config=cfg,
        )
    assert sent is True
    mock_bmc.assert_not_awaited()
    mock_photo.assert_awaited_once()
    assert mock_photo.await_args.args[0] == fake_png
    assert mock_photo.await_args.kwargs["parse_mode"] == "HTML"
    assert mock_photo.await_args.kwargs["filename"] == "blog_hero_12345678.png"


@pytest.mark.asyncio
async def test_fetch_public_hero_image_rejects_oversized_payload() -> None:
    from src.server.services.system.telegram_blog_handlers import _fetch_public_hero_image

    mock_resp = MagicMock(status_code=200, headers={"content-length": str(6 * 1024 * 1024)})
    mock_stream_cm = AsyncMock()
    mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_stream_cm.__aexit__ = AsyncMock(return_value=False)
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_stream_cm
    mock_client_cm = AsyncMock()
    mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client_cm.__aexit__ = AsyncMock(return_value=False)
    with patch("src.server.services.system.telegram_blog_handlers.httpx.AsyncClient", return_value=mock_client_cm):
        assert await _fetch_public_hero_image("https://example.com/big.png", "12345678") is None


def test_markdown_to_telegraph_nodes_renders_structured_blocks() -> None:
    from src.server.services.system.telegram_formatting import markdown_to_telegraph_nodes

    md = (
        "# 標題\n\n"
        "> **重點**：單起平均 **US\\$4.99M**\n"
        "> 第二行\n\n"
        "![說明](https://example.com/a.png)\n\n"
        "## 章節\n\n"
        "- 項目 [來源](https://example.com)\n"
        "- 項目二\n\n"
        "1. 步驟一\n\n"
        "---\n"
        "段落與 *斜體*"
    )
    nodes = markdown_to_telegraph_nodes(md, skip_title="標題")
    tags = [n["tag"] for n in nodes]
    assert tags == ["blockquote", "figure", "h3", "ul", "ol", "hr", "p"]
    assert nodes[1]["children"][0]["tag"] == "img"
    assert nodes[1]["children"][0]["attrs"]["src"] == "https://example.com/a.png"
    assert "US$4.99M" in str(nodes[0])
    assert "\\$" not in str(nodes[0])
    assert nodes[3]["children"][0]["children"][1]["tag"] == "a"


@pytest.mark.asyncio
async def test_alice_swiss_png_preview_and_post_contact_pdf() -> None:
    cfg = NotificationConfig()
    lead_row = {
        "id": "abcdef12-0000-0000-0000-000000000000",
        "company_name": "台萬工業",
        "job_title": "AI 整合專員",
        "industry": "製造業",
        "location": "台北市",
        "contact_name": "王經理",
        "company_website": "https://example.com",
        "pitch_content": "1. 痛點\n2. 架構\n3. 效益",
    }
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[lead_row]
    )
    post_api_fn = AsyncMock(return_value={"ok": True})

    with (
        patch(
            "src.server.services.enrichment_service.EnrichmentService.verify_and_enrich_contact",
            new_callable=AsyncMock,
            return_value={"company_website": "https://example.com", "contact_phone": None, "contact_email": None},
        ),
        patch("src.server.services.system.telegram_lead_handlers.SalesPitchGenerator") as mock_pitch_cls,
        patch("src.server.services.system.briefing_payloads.fetch_latest_published_blog_ref", return_value="《市場研報》"),
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", new_callable=AsyncMock, return_value=(b"PNG", b"PDF")),
        patch.object(telegram_service, "send_photo", new_callable=AsyncMock, return_value=True) as mock_photo,
    ):
        mock_pitch_cls.return_value.generate_pitch = AsyncMock(return_value={"content": "1. 痛點\n2. 架構\n3. 效益"})
        res_pitch = await handle_lead_callback_query(
            action_raw=TelegramLeadAction.ALICE_PITCH.value,
            lead_id=lead_row["id"],
            chat_id="100",
            callback_id="cb2",
            config=cfg,
            post_api_fn=post_api_fn,
            supabase_client=mock_sb,
        )
    assert res_pitch["status"] == "processed"
    mock_photo.assert_awaited_once()
    assert mock_photo.await_args.kwargs["filename"] == "alice_swiss_abcdef12.png"

    with (
        patch("src.server.services.system.telegram_lead_handlers._get_followup_days", return_value=7),
        patch("src.server.services.system.briefing_payloads.fetch_latest_published_blog_ref", return_value="《市場研報》"),
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", new_callable=AsyncMock, return_value=(b"PNG", b"PDF")),
        patch.object(telegram_service, "send_document", new_callable=AsyncMock, return_value=True) as mock_doc,
    ):
        res_contact = await handle_lead_callback_query(
            action_raw=TelegramLeadAction.MARK_CONTACTED.value,
            lead_id=lead_row["id"],
            chat_id="100",
            callback_id="cb3",
            config=cfg,
            post_api_fn=post_api_fn,
            supabase_client=mock_sb,
        )
    assert res_contact["status"] == "processed"
    mock_doc.assert_awaited_once()
    assert mock_doc.await_args.kwargs["filename"] == "alice_briefing_abcdef12.pdf"


def test_briefing_payloads_strips_markdown_emoji_and_filters_red_flag_blog_ref() -> None:
    from src.server.services.system.briefing_payloads import (
        _split_pitch_sections,
        fetch_latest_published_blog_ref,
    )

    p1, p2, p3 = _split_pitch_sections("- **As-Is**：系統斷鏈 🚀\n- **To-Be**：API 串接\n- **Action**：討論")
    assert "**" not in p1 and "🚀" not in p1
    assert p1.startswith("As-Is：系統斷鏈")
    assert p2.startswith("To-Be：")
    assert p3.startswith("Action：")

    fake_sb = MagicMock()
    with patch("src.server.services.system.briefing_payloads.BaseRepository.execute_query") as mock_exec:
        mock_exec.return_value = (
            True,
            {
                "data": [
                    {"title": "AI 應用成今日求職市場最強黑馬 🔥"},
                    {"title": "製造業系統整合實戰解析 🚀"},
                ]
            },
        )
        ref = fetch_latest_published_blog_ref(fake_sb, forbidden_terms="求職,Test Corp")
    assert ref == "《製造業系統整合實戰解析》（Archon Insights）"

    from src.server.services.system.briefing_payloads import build_editorial_deck_payload, build_swiss_deck_payload

    swiss = build_swiss_deck_payload(company="口袋證券", job_title="Python", pitch_content="1. 假設\n2. 邊界\n3. 提問")
    assert "DISCOVERY" in swiss["columns"][2]["index_label"]
    assert "20 分鐘" in swiss["footer_right"]
    editorial = build_editorial_deck_payload(title="趨勢", used_references=["耐特科技", "幸瑋科技"])
    assert editorial["metrics"][0]["metric_value"] == "耐特科技"
    assert editorial["metrics"][1]["metric_value"] == "20 分鐘"

    # Regression: heading + multi-line discovery questions must not misalign columns
    alice_raw = (
        "### 衛利生物科技：AI 整合架構診斷備忘\n"
        "現況假設\n"
        "衛利生技正推動 AI 平台開發，面臨跨系統整合瓶頸。\n"
        "系統邊界與架構建議\n"
        "保留既有 ERP，於外圍建立可稽核 API 中介層。\n"
        "探索提問 (Discovery)：\n"
        "1. 目前 RAG 幻覺控制的檢核點為何？\n"
        "2. 預計何時啟動首個 PoC？"
    )
    a1, a2, a3 = _split_pitch_sections(alice_raw)
    assert "跨系統整合瓶頸" in a1
    assert "API 中介層" in a2
    assert "1. 目前 RAG" in a3 and "2. 預計何時" in a3

    # Regression: Phase 6.6 grounded SALES_PITCH format maps cleanly into Swiss SCQA columns
    scqa_pitch = (
        "- 現況 (As-Is) 與不作為代價：醫療數據庫直連 LLM 缺乏稽核層。試錯成本持續擴大。\n"
        "- 目標 (To-Be) 與時程：不換核心系統，20 分鐘對焦 → 單一場景 PoC（需提供唯讀 API 與測試資料）→ 生產級落地。\n"
        "- 探索提問 (Discovery)：1. 目前幻覺檢核點為何？ 2. 哪段資料交換最拖慢交付？"
    )
    scqa_deck = build_swiss_deck_payload(company="衛利生物科技", job_title="全端工程師", pitch_content=scqa_pitch)
    assert "試錯成本持續擴大" in scqa_deck["columns"][0]["body"]
    assert "單一場景 PoC" in scqa_deck["columns"][1]["body"]
    assert scqa_deck["columns"][1]["metric_value"] == "待驗證"
    assert scqa_deck["scqa_complication"] == "試錯成本持續擴大"
    assert "1. 目前幻覺檢核點為何" in scqa_deck["columns"][2]["body"]


@pytest.mark.asyncio
async def test_sales_pitch_enables_search_grounding_and_eeat_gate() -> None:
    from types import SimpleNamespace

    from src.server.services.marketing.sales_pitch import SalesPitchGenerator

    draft_resp = SimpleNamespace(
        text="- 現況 (As-Is)：整合斷點。\n- 目標 (To-Be) 與時程：單一場景 PoC。\n- 探索提問 (Discovery)：1. 瓶頸為何？",
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )
    low_judge = SimpleNamespace(
        text='{"expertise": 2, "trust": 2, "experience": 2, "actionability": 2, "authority": 2, "weaknesses": ["缺少前置條件"]}',
        usage_metadata=None,
    )
    rewrite_resp = SimpleNamespace(
        text="- 現況 (As-Is) 與不作為代價：跨系統人工轉檔。\n- 目標 (To-Be) 與時程：需先取得唯讀 API 與樣本資料再啟動 PoC。\n- 探索提問 (Discovery)：1. 權限控管節點為何？",
        usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=25),
    )
    high_judge = SimpleNamespace(
        text='{"expertise": 5, "trust": 5, "experience": 4, "actionability": 5, "authority": 4, "weaknesses": []}',
        usage_metadata=None,
    )
    with (
        patch("src.server.services.marketing.sales_pitch.get_gemini_api_keys", new_callable=AsyncMock, return_value=["k1"]),
        patch("src.server.services.credential_service.credential_service.get_credentials_by_category", new_callable=AsyncMock, return_value={}),
        patch("src.server.services.settings_service.load_settings_model", side_effect=lambda cls, _sb: cls()),
        patch("src.server.services.marketing.sales_pitch._fetch_rag_case_evidence", new_callable=AsyncMock, return_value=""),
        patch("src.server.services.marketing.sales_pitch._fetch_company_website_snippet", new_callable=AsyncMock, return_value=""),
        patch(
            "src.server.services.marketing.sales_pitch.generate_content_with_fallback",
            new_callable=AsyncMock,
            side_effect=[draft_resp, low_judge, rewrite_resp, high_judge],
        ) as mock_gen,
    ):
        res = await SalesPitchGenerator(MagicMock()).generate_pitch("士盟集團", "AI應用專案工程師")

    assert "唯讀 API" in res["content"]
    assert res["ai_score"] >= 85
    gen_cfg = mock_gen.await_args_list[0].kwargs["config"]
    assert gen_cfg.tools and any(getattr(t, "google_search", None) is not None for t in gen_cfg.tools)
