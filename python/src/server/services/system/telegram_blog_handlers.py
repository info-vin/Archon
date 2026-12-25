"""Telegram Bob blog approval cards, Telegraph Instant View previews, and closed-loop callbacks."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from enum import StrEnum
from html import escape
from typing import Any

import httpx

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import NotificationConfig
from src.server.utils import get_supabase_client

from .telegram_formatting import markdown_to_telegraph_nodes, reply_callback_and_message, send_photo_with_overflow_text

logger = get_logger(__name__)


class TelegramBlogAction(StrEnum):
    APPROVE = "bg_ok"
    REJECT = "bg_no"
    EXPAND = "bg_exp"
    PROMO_VIDEO = "bg_vid"


_BLOG_PREFIXES = frozenset(action.value for action in TelegramBlogAction)


def is_blog_callback(data: str) -> bool:
    """Return True if callback_data targets Bob's blog approval closed loop."""
    if ":" not in data:
        return False
    prefix, post_id = data.split(":", 1)
    return prefix in _BLOG_PREFIXES and bool(post_id.strip())


async def create_telegraph_preview(title: str, content: str, config: NotificationConfig) -> str | None:
    """Create a Telegraph Instant View preview page; return None cleanly if unconfigured or failed."""
    token = (config.telegraph_access_token or "").strip()
    api_url = (config.telegraph_api_url or "").strip().rstrip("/")
    if not token or not api_url or not content.strip():
        return None

    nodes = markdown_to_telegraph_nodes(content, skip_title=title)
    if not nodes:
        return None
    try:
        async with httpx.AsyncClient(timeout=config.telegraph_timeout) as client:
            resp = await client.post(
                f"{api_url}/createPage",
                data={
                    "access_token": token,
                    "title": title[:256],
                    "author_name": config.telegraph_author_name,
                    "content": json.dumps(nodes[:200], ensure_ascii=False),
                    "return_content": "false",
                },
            )
        data = resp.json() if resp.status_code == 200 else {}
        if isinstance(data, dict) and data.get("ok") and isinstance(data.get("result"), dict):
            return str(data["result"].get("url") or "") or None
    except Exception as e:
        logger.warning(f"TelegramBlogHandlers: Telegraph preview failed (degrading cleanly): {e}")
    return None


def build_blog_card_payload(
    post_id: str,
    title: str,
    excerpt: str,
    chat_id: str,
    *,
    ai_score: int | None = None,
    word_count: int | None = None,
    key_points: list[str] | None = None,
    used_references: list[str] | None = None,
    red_flags: list[str] | None = None,
    preview_url: str | None = None,
    edit_url: str | None = None,
    config: NotificationConfig | None = None,
) -> dict[str, Any]:
    """Build a scannable HTML Telegram blog approval card with blockquote summary & Instant View button."""
    score_badge = f" · <code>{ai_score}分</code>" if ai_score is not None else ""
    words_badge = f" · <code>{word_count}字</code>" if word_count is not None else ""
    lines = [
        f"<b>每日文章待審核</b>{score_badge}{words_badge}",
        f"<b>{escape(title, quote=False)}</b>",
    ]
    snippet_limit = (config or NotificationConfig()).telegram_snippet_length
    cleaned_points = [str(p).strip() for p in (key_points or []) if str(p).strip()][:3]
    if cleaned_points:
        quoted = "\n".join(f"• {escape(pt[:snippet_limit], quote=False)}" for pt in cleaned_points)
        lines.append(f"\n<blockquote>{quoted}</blockquote>")
    elif (excerpt or "").strip():
        lines.append(f"\n<blockquote>{escape(excerpt.strip()[:snippet_limit], quote=False)}</blockquote>")

    refs = [str(r).strip() for r in (used_references or []) if str(r).strip()][:5]
    flag_txt = f"🚩 異常詞（{escape(', '.join(red_flags), quote=False)}）" if red_flags else "通過"
    meta_tail = [f"紅旗檢查：{flag_txt}"]
    if refs:
        meta_tail.insert(0, f"來源：{escape('、'.join(refs), quote=False)}")
    lines.append(" ｜ ".join(meta_tail))

    row_read: list[dict[str, str]] = [
        {"text": "📖 閱讀全文", "url": preview_url}
        if preview_url
        else {"text": "📄 展開全文", "callback_data": f"{TelegramBlogAction.EXPAND.value}:{post_id}"}
    ]
    if edit_url:
        row_read.append({"text": "📖 後台編輯 ↗", "url": edit_url})
    row_actions = [
        {"text": "✅ 核准發布", "callback_data": f"{TelegramBlogAction.APPROVE.value}:{post_id}"},
        {"text": "❌ 退回重寫", "callback_data": f"{TelegramBlogAction.REJECT.value}:{post_id}"},
    ]
    return {
        "chat_id": str(chat_id),
        "text": "\n".join(lines),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [row_read, row_actions]},
    }


_MAX_HERO_IMAGE_BYTES = 5 * 1024 * 1024


async def _fetch_public_hero_image(image_url: str | None, post_id: str) -> tuple[bytes, str] | None:
    """Download a verified https:// hero image (<= 5MB, no redirects) for Telegram cards; None on fallback."""
    url = (image_url or "").strip()
    if not url.startswith("https://"):
        return None
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                raw_len = resp.headers.get("content-length")
                if raw_len and raw_len.isdigit() and int(raw_len) > _MAX_HERO_IMAGE_BYTES:
                    return None
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > _MAX_HERO_IMAGE_BYTES:
                        return None
        data = bytes(buf)
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data, f"blog_hero_{post_id[:8]}.png"
        if data[:3] == b"\xff\xd8\xff":
            return data, f"blog_hero_{post_id[:8]}.jpg"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return data, f"blog_hero_{post_id[:8]}.webp"
        return None
    except Exception as err:
        logger.debug(f"TelegramBlogHandlers: hero image fetch failed, fallback to BMC: {err}")
        return None


async def send_editorial_approval_photo(
    *,
    post_id: str,
    title: str,
    excerpt: str,
    content: str,
    ai_score: int | None,
    key_points: list[str] | None,
    used_references: list[str] | None,
    payload: dict[str, Any],
    config: NotificationConfig,
    image_url: str | None = None,
) -> bool:
    """Send the article's public hero PNG when available, falling back to Internal BMC preview."""
    try:
        from datetime import UTC, datetime, timedelta

        from src.server.schemas.settings import SchedulerConfig
        from src.server.services.scheduler.jobs.leads_patrol import build_daily_roi_summary
        from src.server.services.settings_service import load_settings_model

        from .briefing_payloads import build_bmc_deck_payload
        from .briefing_renderer import BriefingTheme, render_briefing_assets
        from .telegram_service import telegram_service

        hero = await _fetch_public_hero_image(image_url, post_id)
        if hero is not None:
            png_bytes, filename = hero
        else:
            roi_summary = ""
            min_gate_score: int | None = None
            try:
                from src.server.schemas.blog_quality_settings import BlogQualityConfig

                sb = get_supabase_client()
                min_gate_score = load_settings_model(BlogQualityConfig, sb).blog_min_send_score
                lookback_hours = load_settings_model(SchedulerConfig, sb).market_report_fallback_hours
                since_iso = (datetime.now(UTC) - timedelta(hours=lookback_hours)).isoformat()
                roi_summary = build_daily_roi_summary(sb, since_iso, max(1, len(used_references or []))).strip()
            except Exception:
                roi_summary = ""

            deck = build_bmc_deck_payload(
                target_title=title,
                references=used_references,
                key_points=key_points,
                roi_summary=roi_summary,
                min_gate_score=min_gate_score,
                config=config,
            )
            png_bytes, _ = await render_briefing_assets(deck, BriefingTheme.BMC, config=config)
            filename = f"bob_bmc_{post_id[:8]}.png"
        sent = await send_photo_with_overflow_text(
            telegram_service,
            png_bytes,
            caption=str(payload.get("text") or ""),
            filename=filename,
            parse_mode=str(payload.get("parse_mode") or ""),
            reply_markup=payload.get("reply_markup"),
            config=config,
        )
        msg_id = getattr(telegram_service, "last_sent_message_id", None)
        if sent and msg_id is not None and config.telegram_chat_id:
            from src.server.services.marketing.blog_lifecycle_service import record_telegram_card_safe

            await record_telegram_card_safe(post_id, config.telegram_chat_id, msg_id)
        return sent
    except Exception as e:
        logger.debug(f"TelegramBlogHandlers: Internal BMC PNG preview fallback to text: {e}")
        return False


async def _handle_promo_video_callback(
    *,
    sb: Any,
    post_id: str,
    chat_id: int | str,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Generate a 15s promo video on demand from an approved blog post and send via Telegram."""
    repo = BaseRepository(sb)
    q_ok, q_res = await asyncio.to_thread(
        repo.execute_query,
        sb.table("blog_posts").select("title, content").eq("id", post_id).limit(1),
        "Fetch blog post for 15s promo video",
    )
    rows = q_res.get("data", []) if q_ok and isinstance(q_res, dict) else []
    if not rows:
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"⚠️ 找不到文章（{post_id[:8]}）"}, config)
        return {"status": "not_found", "action": TelegramBlogAction.PROMO_VIDEO.value, "post_id": post_id}

    if callback_id:
        await post_api_fn(
            "answerCallbackQuery",
            {"callback_query_id": callback_id, "text": "🎬 正在產出 B2B 行銷短片，請稍候..."},
            config,
        )
    from .youtube_upload_service import execute_promo_video_callback

    post_row = rows[0]
    post_title = str(post_row.get("title") or f"Archon Promo {post_id[:8]}")
    return await execute_promo_video_callback(
        sb=sb,
        post_id=post_id,
        post_title=post_title,
        post_content=str(post_row.get("content") or ""),
        chat_id=chat_id,
        config=config,
        post_api_fn=post_api_fn,
    )


async def handle_blog_callback_query(
    *,
    action_raw: str,
    post_id: str,
    chat_id: int | str,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
    message_id: int | str | None = None,
) -> dict[str, Any]:
    """Handle Bob blog approval/rejection/expand callbacks via shared ApprovalManager & chunking SSOT."""
    action = TelegramBlogAction(action_raw)
    sb = get_supabase_client()

    if action == TelegramBlogAction.PROMO_VIDEO:
        return await _handle_promo_video_callback(
            sb=sb, post_id=post_id, chat_id=chat_id, callback_id=callback_id, config=config, post_api_fn=post_api_fn
        )

    if action == TelegramBlogAction.EXPAND:
        repo = BaseRepository(sb)
        ok, res = await asyncio.to_thread(
            repo.execute_query,
            sb.table("blog_posts").select("title, content").eq("id", post_id).limit(1),
            "Fetch blog post for Telegram expand",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        if not rows:
            msg = f"⚠️ 找不到文章（{post_id[:8]}）"
            if callback_id:
                await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": msg}, config)
            return {"status": "not_found", "action": action.value, "post_id": post_id}

        from .telegram_formatting import markdown_report_to_telegram_html
        from .telegram_service import telegram_service

        post_row = rows[0]
        header = f"### 【全文檢視】{post_row.get('title') or ''}\n\n"
        html_body = markdown_report_to_telegram_html(f"{header}{post_row.get('content') or ''}")
        chunks = telegram_service.split_message_chunks(html_body)
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"📄 展開全文（共 {len(chunks)} 則）"}, config)
        for chunk in chunks:
            await post_api_fn(
                "sendMessage",
                {"chat_id": str(chat_id), "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True},
                config,
            )
        return {"status": "processed", "action": action.value, "post_id": post_id, "chunks": len(chunks)}

    from src.server.services.marketing.content_handler import ApprovalManager

    approved = action == TelegramBlogAction.APPROVE
    ok = await ApprovalManager(sb).process_approval(
        item_type="blog",
        item_id=post_id,
        action="approve" if approved else "reject",
        notes="Approved via Telegram" if approved else "Rejected via Telegram",
    )
    reply = (
        f"✅ 已核准發布文章（{post_id[:8]}）"
        if (ok and approved)
        else f"📝 已退回文章重寫（{post_id[:8]}）"
        if ok
        else f"⚠️ 找不到或無法更新文章（{post_id[:8]}）"
    )
    await reply_callback_and_message(
        post_api_fn, config, chat_id, callback_id, reply, reply, message_id=message_id, clear_markup=ok, edit_in_place=ok
    )
    if ok and approved:
        btn_label = "🎬 產片並上 YouTube Shorts" if config.youtube_upload_enabled else "🎬 產出 B2B 行銷短片"
        promo_markup = (
            {"inline_keyboard": [[{"text": btn_label, "callback_data": f"{TelegramBlogAction.PROMO_VIDEO.value}:{post_id}"}]]}
            if config.promo_video_enabled
            else None
        )
        try:
            from .briefing_payloads import build_editorial_deck_payload
            from .briefing_renderer import BriefingTheme, render_briefing_assets
            from .telegram_service import telegram_service

            repo = BaseRepository(sb)
            q_ok, q_res = await asyncio.to_thread(
                repo.execute_query,
                sb.table("blog_posts").select("title, content, ai_score").eq("id", post_id).limit(1),
                "Fetch approved blog post for PDF export",
            )
            rows = q_res.get("data", []) if q_ok and isinstance(q_res, dict) else []
            post_row = rows[0] if rows else {}
            post_title = str(post_row.get("title") or f"Archon Editorial {post_id[:8]}")
            post_content = str(post_row.get("content") or "")
            extracted_points = [p.strip() for p in post_content.split("\n\n") if p.strip()][:4]
            deck = build_editorial_deck_payload(
                title=post_title,
                excerpt=post_content[: config.telegram_snippet_length],
                key_points=extracted_points,
                ai_score=post_row.get("ai_score"),
                word_count=len(post_content) if post_content else None,
                config=config,
            )
            _, pdf_bytes = await render_briefing_assets(deck, BriefingTheme.EDITORIAL, config=config)
            await telegram_service.send_document(
                pdf_bytes,
                caption=f"📄 對外產業快報 PDF｜{post_title}",
                filename=f"bob_editorial_{post_id[:8]}.pdf",
                parse_mode="",
                reply_markup=promo_markup,
            )
        except Exception as e:
            logger.warning(f"TelegramBlogHandlers: Post-approval PDF skipped: {e}")
            if promo_markup:
                await post_api_fn(
                    "sendMessage",
                    {
                        "chat_id": str(chat_id),
                        "text": f"🎬 文章已核准發布（{post_id[:8]}），可點擊下方按鈕產出 15s 行銷短片：",
                        "reply_markup": promo_markup,
                    },
                    config,
                )
    return {"status": "processed" if ok else "failed", "action": action.value, "post_id": post_id}
