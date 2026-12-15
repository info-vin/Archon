#!/usr/bin/env python3
"""Telegram & B2B content preflight rehearsal (L1 dry-run, L2 live-llm, L3 staging chat)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from dotenv import load_dotenv  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / "python"))

from src.server.schemas.settings import NotificationConfig  # noqa: E402
from src.server.services.guardrail_service import GuardrailService  # noqa: E402
from src.server.services.system.briefing_payloads import (  # noqa: E402
    build_editorial_deck_payload,
    build_swiss_deck_payload,
)
from src.server.services.system.briefing_renderer import BriefingTheme, render_briefing_assets  # noqa: E402
from src.server.services.system.telegram_blog_handlers import build_blog_card_payload  # noqa: E402
from src.server.services.system.telegram_command_handlers import send_task_completion_notification  # noqa: E402
from src.server.services.system.telegram_formatting import markdown_report_to_telegram_html  # noqa: E402
from src.server.services.system.telegram_lead_handlers import build_lead_card_payload  # noqa: E402
from src.server.services.system.telegram_service import telegram_service  # noqa: E402

TELEGRAM_ALLOWED_TAGS: frozenset[str] = frozenset(
    {"b", "strong", "i", "em", "u", "s", "strike", "del", "code", "pre", "a", "blockquote", "span"}
)


class _TelegramHTMLValidator(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in TELEGRAM_ALLOWED_TAGS:
            self.errors.append(f"Unsupported Telegram HTML tag <{tag}>")
        self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"Mismatched closing tag </{tag}> (stack={self.stack})")
            return
        self.stack.pop()


def validate_telegram_html(html_text: str) -> list[str]:
    validator = _TelegramHTMLValidator()
    validator.feed(html_text)
    validator.close()
    if validator.stack:
        validator.errors.append(f"Unclosed Telegram HTML tags: {validator.stack}")
    for leaked in ("**", "###", "___"):
        if leaked in html_text:
            validator.errors.append(f"Leaked raw Markdown token '{leaked}' in HTML output")
    return validator.errors


def validate_inline_keyboard(markup: dict[str, Any], max_bytes: int) -> list[str]:
    errors: list[str] = []
    for row in markup.get("inline_keyboard", []):
        for btn in row:
            cb = btn.get("callback_data")
            if cb is not None and len(cb.encode("utf-8")) > max_bytes:
                errors.append(f"callback_data exceeds {max_bytes} bytes: {cb}")
    return errors


async def run_l1_dry_run(cfg: NotificationConfig) -> tuple[list[str], str, bytes, bytes]:
    errors: list[str] = []
    sent_messages: list[dict[str, Any]] = []

    async def _capture_api(method: str, payload: dict[str, Any], _cfg: NotificationConfig) -> dict[str, Any]:
        if method == "sendMessage":
            sent_messages.append(payload)
        return {"ok": True, "result": {"message_id": 1}}

    sample_md = "## 現況假設\n- 客戶：口袋證券\n- **重點**：建立可稽核 API 中介層\n\n---\n\n### 探索提問\n1. 目前對帳哪一段最耗時？"
    html_text = markdown_report_to_telegram_html(sample_md)
    errors.extend(validate_telegram_html(html_text))
    chunks = telegram_service.split_message_chunks(html_text)
    for chunk in chunks:
        if len(chunk) > cfg.telegram_max_message_chars:
            errors.append(f"Chunk exceeds {cfg.telegram_max_message_chars} chars ({len(chunk)})")

    from unittest.mock import patch

    with patch("src.server.services.system.telegram_command_handlers._claim_completion_notification_slot", return_value=True):
        ok1 = await send_task_completion_notification(
            task_id="preflight-task-0001",
            task_title="[Telegram] Preflight 預演工單",
            content='{"summary": "## 結論\\n**已完成**系統邊界盤點\\n___\\n1. 建議 20 分鐘對焦"}',
            success=True,
            config=cfg.model_copy(update={"telegram_chat_id": "staging-check"}),
            post_api_fn=_capture_api,
        )
        ok2 = await send_task_completion_notification(
            task_id="preflight-task-0001",
            task_title="[Telegram] Preflight 預演工單",
            content="duplicate",
            success=True,
            config=cfg.model_copy(update={"telegram_chat_id": "staging-check"}),
            post_api_fn=_capture_api,
        )
    if not (ok1 and ok2) or len(sent_messages) != 1:
        errors.append(f"Completion dedup failed (sent={len(sent_messages)}, expected=1)")
    for msg in sent_messages:
        errors.extend(validate_telegram_html(str(msg.get("text") or "")))

    blog_card = build_blog_card_payload(
        post_id="00f7c7ee-1111-2222-3333-444455556666",
        title="製造業數位轉型盲點分析",
        excerpt="手動 Excel 串接導致除錯成本居高不下。",
        key_points=["問題與代價", "外圍 API 稽核解法", "20 分鐘對焦"],
        used_references=["耐特科技材料"],
        ai_score=90,
        word_count=900,
        red_flags=GuardrailService.find_red_flags("合法內容", cfg.blog_forbidden_terms),
        chat_id="staging-check",
        config=cfg,
    )
    errors.extend(validate_inline_keyboard(blog_card["reply_markup"], cfg.telegram_callback_max_bytes))

    lead_card = build_lead_card_payload(
        {
            "id": "20d5b96f-1111-2222-3333-444455556666",
            "company_name": "範例製造公司",
            "job_title": "AI 營運自動化架構師",
            "track": "both",
            "location": "新北市三重區",
            "salary": "月薪45,000元",
            "company_employees": "15人",
            "source_job_url": "https://www.104.com.tw/job/949sm",
        },
        chat_id="staging-check",
        config=cfg,
    )
    errors.extend(validate_inline_keyboard(lead_card["reply_markup"], cfg.telegram_callback_max_bytes))
    if "落差警示" not in lead_card["text"]:
        errors.append("Title-inflation warning missing from lead card")

    swiss_payload = build_swiss_deck_payload(
        company="範例製造公司",
        job_title="AI 應用整合專員",
        pitch_content="- 現況假設：ERP 與產線報表手動對帳\n- 系統邊界：外圍唯讀 API 層\n- 探索提問：目前誰負責最終簽核？",
    )
    png_bytes, pdf_bytes = await render_briefing_assets(swiss_payload, BriefingTheme.SWISS)
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n") or not pdf_bytes.startswith(b"%PDF-"):
        errors.append("Rendered Swiss PNG/PDF failed binary header check")

    editorial_payload = build_editorial_deck_payload(
        title="製造業數位轉型盲點分析",
        excerpt="手動 Excel 串接導致除錯成本居高不下。",
        key_points=["跨系統手動轉置耗損產能", "建立可稽核外圍層"],
        used_references=["範例製造公司"],
    )
    ed_png, ed_pdf = await render_briefing_assets(editorial_payload, BriefingTheme.EDITORIAL)
    if not ed_png.startswith(b"\x89PNG\r\n\x1a\n") or not ed_pdf.startswith(b"%PDF-"):
        errors.append("Rendered Editorial PNG/PDF failed binary header check")

    print(
        f"L1 dry-run rendered: html_chunks={len(chunks)}, swiss_png={len(png_bytes)}B, "
        f"swiss_pdf={len(pdf_bytes)}B, editorial_png={len(ed_png)}B"
    )
    return errors, html_text, png_bytes, pdf_bytes


async def run_l2_live_llm(cfg: NotificationConfig) -> list[str]:
    from src.server.services.marketing.sales_pitch import SalesPitchGenerator
    from src.server.utils import get_supabase_client

    res = await SalesPitchGenerator(get_supabase_client()).generate_pitch(
        "口袋證券股份有限公司",
        "Python後端工程師-1",
        track="alice",
        context={"industry": "證券及期貨業", "identified_need": "交易對帳與自動化測試流程優化"},
    )
    content = str(res.get("content") or "")
    issues = GuardrailService.find_b2b_quality_issues(
        content, context_text="交易對帳與自動化測試流程優化", max_chars=cfg.pitch_max_chars
    )
    print(f"L2 live-llm pitch ({len(content)} chars): {content[:160]}...")
    return [f"L2 live-llm quality issue: {i}" for i in issues]


async def run_l3_staging(cfg: NotificationConfig, html_text: str, png_bytes: bytes, pdf_bytes: bytes) -> list[str]:
    staging_id = (cfg.telegram_staging_chat_id or "").strip()
    if not staging_id:
        return ["TELEGRAM_STAGING_CHAT_ID is not set; refusing to hit production chat."]
    staging_svc = telegram_service.__class__()
    staging_cfg = cfg.model_copy(update={"telegram_chat_id": staging_id})
    ok_msg = await staging_svc.send_message(f"🧪 <b>[Telegram Preflight Staging]</b>\n{html_text}", config=staging_cfg)
    ok_png = await staging_svc.send_photo(png_bytes, caption="🧪 Preflight Swiss PNG", config=staging_cfg)
    ok_pdf = await staging_svc.send_document(
        pdf_bytes, caption="🧪 Preflight Swiss PDF", filename="preflight.pdf", config=staging_cfg
    )
    if not (ok_msg and ok_png and ok_pdf):
        return [f"Staging delivery partial failure (msg={ok_msg}, png={ok_png}, pdf={ok_pdf})"]
    print(f"✅ L3 staging delivery succeeded to chat {staging_id}")
    return []


async def _async_main(args: argparse.Namespace) -> int:
    cfg = NotificationConfig()
    errors, html_text, png_bytes, pdf_bytes = await run_l1_dry_run(cfg)
    if args.live_llm:
        errors.extend(await run_l2_live_llm(cfg))
    if args.staging:
        errors.extend(await run_l3_staging(cfg, html_text, png_bytes, pdf_bytes))
    if errors:
        print("❌ Telegram preflight FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("✅ Telegram preflight passed!")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Archon Telegram & B2B content preflight")
    parser.add_argument("--dry-run", action="store_true", default=True, help="Run L1 deterministic dry-run (default)")
    parser.add_argument("--live-llm", action="store_true", help="Also run L2 single-sample live LLM quality check")
    parser.add_argument("--staging", action="store_true", help="Also send L3 preview to TELEGRAM_STAGING_CHAT_ID")
    return asyncio.run(_async_main(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
