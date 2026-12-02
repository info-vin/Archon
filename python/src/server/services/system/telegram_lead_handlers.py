"""Telegram interactive lead action cards and closed-loop callback handlers."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import httpx

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import CrawlerJobConfig, NotificationConfig
from src.server.services.marketing.sales_pitch import SalesPitchGenerator, build_linkedin_xray_url
from src.server.services.settings_service import SettingsService
from src.server.services.shared_constants import LeadStatusEnum, LeadTrackEnum
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


class TelegramLeadAction(StrEnum):
    DAVID_PITCH = "ld_d"
    ALICE_PITCH = "ld_a"
    MARK_CONTACTED = "ld_s"
    SKIP_ARCHIVE = "ld_x"


_LEAD_PREFIXES = frozenset(action.value for action in TelegramLeadAction)


def is_lead_callback(data: str) -> bool:
    """Return True if callback_data targets the lead closed-loop state machine."""
    if ":" not in data:
        return False
    prefix, lead_id = data.split(":", 1)
    return prefix in _LEAD_PREFIXES and bool(lead_id.strip())


def _build_status_buttons(lead_id: str) -> list[dict[str, str]]:
    """Shared inline keyboard status row for lead cards and pitch replies."""
    return [
        {"text": "✅ 已聯絡", "callback_data": f"{TelegramLeadAction.MARK_CONTACTED.value}:{lead_id}"},
        {"text": "🗑️ 略過封存", "callback_data": f"{TelegramLeadAction.SKIP_ARCHIVE.value}:{lead_id}"},
    ]


def build_lead_card_payload(lead: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Build a concise dual-track Telegram card with 64-byte-safe inline buttons."""
    lead_id = str(lead.get("id") or "")
    company = str(lead.get("company_name") or "未知公司")
    job_title = str(lead.get("job_title") or "未知職缺")
    track = str(lead.get("track") or LeadTrackEnum.BOTH.value).lower()
    location = str(lead.get("location") or "未提供")
    salary = str(lead.get("salary") or "未提供")
    contact_name = str(lead.get("contact_name") or "未提供")
    job_url = str(lead.get("source_job_url") or "")
    xray_url = build_linkedin_xray_url(company)
    score = lead.get("enrichment_score")
    raw_need = " ".join(str(lead.get("identified_need") or "").split())
    need_snippet = (raw_need[:100] + "...") if len(raw_need) > 100 else raw_need

    lines = [
        f"🎯 {company} | {job_title}",
        f"軌道：{track} | 地點：{location}" + (f" | 評分：{score}" if score is not None else ""),
        f"薪資：{salary} | 窗口：{contact_name}",
    ]
    if need_snippet:
        lines.append(f"切入點：{need_snippet}")

    row_links: list[dict[str, str]] = []
    if job_url:
        row_links.append({"text": "🔗 104 職缺", "url": job_url})
    row_links.append({"text": "🔍 找決策者", "url": xray_url})

    row_generate: list[dict[str, str]] = []
    if track in (LeadTrackEnum.DAVID.value, LeadTrackEnum.BOTH.value):
        row_generate.append({"text": "📝 David As-To-Be", "callback_data": f"{TelegramLeadAction.DAVID_PITCH.value}:{lead_id}"})
    if track in (LeadTrackEnum.ALICE.value, LeadTrackEnum.BOTH.value):
        row_generate.append({"text": "💼 Alice 顧問結論", "callback_data": f"{TelegramLeadAction.ALICE_PITCH.value}:{lead_id}"})
    if not row_generate:
        row_generate.append({"text": "💼 Alice 顧問結論", "callback_data": f"{TelegramLeadAction.ALICE_PITCH.value}:{lead_id}"})

    return {
        "chat_id": str(chat_id),
        "text": "\n".join(lines),
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [row_generate, row_links, _build_status_buttons(lead_id)]},
    }


def _fetch_lead_by_id(sb: Any, lead_id: str) -> dict[str, Any] | None:
    repo = BaseRepository(sb)
    ok, res = repo.execute_query(sb.table("leads").select("*").eq("id", lead_id).limit(1), "Fetch lead for Telegram callback")
    rows = res.get("data", []) if ok else []
    return rows[0] if rows else None


def _update_lead_fields(sb: Any, lead_id: str, fields: dict[str, Any], context: str) -> bool:
    repo = BaseRepository(sb)
    ok, _ = repo.execute_query(sb.table("leads").update(fields).eq("id", lead_id), context)
    return ok


def _get_followup_days(sb: Any) -> int:
    try:
        cfg = CrawlerJobConfig.model_validate(SettingsService(sb).get_all_settings())
        return max(1, cfg.lead_followup_days)
    except Exception:
        return CrawlerJobConfig().lead_followup_days


async def handle_lead_callback_query(
    action_raw: str,
    lead_id: str,
    chat_id: str | int,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
    supabase_client: Any = None,
) -> dict[str, Any]:
    """Execute lead pitch generation, contacted state transition, or archive skip."""
    action = TelegramLeadAction(action_raw)
    sb = supabase_client or await asyncio.to_thread(get_supabase_client)
    lead = await asyncio.to_thread(_fetch_lead_by_id, sb, lead_id)
    if not lead:
        msg = f"⚠️ 找不到該潛客 ({lead_id[:8]})。"
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": msg}, config)
        return {"status": "not_found", "lead_id": lead_id}

    company = str(lead.get("company_name") or "目標公司")
    job_title = str(lead.get("job_title") or "職缺")

    if action in (TelegramLeadAction.DAVID_PITCH, TelegramLeadAction.ALICE_PITCH):
        track = LeadTrackEnum.DAVID.value if action == TelegramLeadAction.DAVID_PITCH else LeadTrackEnum.ALICE.value
        context = {
            "location": lead.get("location"),
            "salary": lead.get("salary"),
            "contact_name": lead.get("contact_name"),
            "industry": lead.get("industry"),
            "identified_need": lead.get("identified_need"),
        }
        pitch_res = await SalesPitchGenerator(sb).generate_pitch(
            company=company,
            job_title=job_title,
            track=track,
            context=context,
        )
        content = str(pitch_res.get("content") or "").strip()
        if not content or pitch_res.get("error_code"):
            err_msg = str(pitch_res.get("message") or "草稿生成失敗")
            if callback_id:
                await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": "❌ 生成失敗"}, config)
            await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": f"❌ {company} 草稿生成失敗：{err_msg[:300]}"}, config)
            return {"status": "error", "action": action.value, "lead_id": lead_id, "error": err_msg}

        await asyncio.to_thread(_update_lead_fields, sb, lead_id, {"pitch_content": content}, "Save lead pitch_content")
        xray_url = str(pitch_res.get("linkedin_xray_url") or build_linkedin_xray_url(company))
        header = "📝 David As-To-Be" if track == LeadTrackEnum.DAVID.value else "💼 Alice 顧問結論"
        reply_text = f"{header}｜{company}\n\n{content[:3200]}"
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"已生成 {header}"}, config)
        await post_api_fn(
            "sendMessage",
            {
                "chat_id": str(chat_id),
                "text": reply_text,
                "disable_web_page_preview": True,
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "🔍 找決策者", "url": xray_url}],
                        _build_status_buttons(lead_id),
                    ]
                },
            },
            config,
        )
        return {"status": "processed", "action": action.value, "lead_id": lead_id, "track": track}

    if action == TelegramLeadAction.MARK_CONTACTED:
        followup_days = await asyncio.to_thread(_get_followup_days, sb)
        now = datetime.now(UTC)
        next_followup = now + timedelta(days=followup_days)
        await asyncio.to_thread(
            _update_lead_fields,
            sb,
            lead_id,
            {
                "status": LeadStatusEnum.CONTACTED.value,
                "last_contacted_at": now.isoformat(),
                "next_followup_date": next_followup.isoformat(),
            },
            "Mark lead contacted from Telegram",
        )
        reply = f"✅ 已標記聯絡：{company}（{job_title}）\n將於 {followup_days} 天後（{next_followup.strftime('%Y-%m-%d')}）提醒跟進。"
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"✅ 已更新為 {LeadStatusEnum.CONTACTED.value}"}, config)
        await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply}, config)
        return {"status": "processed", "action": action.value, "lead_id": lead_id, "followup_days": followup_days}

    await asyncio.to_thread(
        _update_lead_fields,
        sb,
        lead_id,
        {"status": LeadStatusEnum.ARCHIVED.value, "auto_archived_reason": "telegram_skipped"},
        "Archive lead skipped from Telegram",
    )
    reply = f"🗑️ 已封存略過：{company}（{job_title}）"
    if callback_id:
        await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": "🗑️ 已封存"}, config)
    await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply}, config)
    return {"status": "processed", "action": action.value, "lead_id": lead_id}


class TelegramBlogAction(StrEnum):
    APPROVE = "bg_ok"
    REJECT = "bg_no"
    EXPAND = "bg_exp"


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

    nodes = [{"tag": "p", "children": [line.strip()]} for line in content.splitlines() if line.strip()]
    if not nodes:
        return None
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{api_url}/createPage",
                data={
                    "access_token": token,
                    "title": title[:256],
                    "author_name": "Archon Bob",
                    "content": json.dumps(nodes[:200], ensure_ascii=False),
                    "return_content": "false",
                },
            )
        data = resp.json() if resp.status_code == 200 else {}
        if isinstance(data, dict) and data.get("ok") and isinstance(data.get("result"), dict):
            return str(data["result"].get("url") or "") or None
    except Exception as e:
        logger.warning(f"TelegramLeadHandlers: Telegraph preview failed (degrading cleanly): {e}")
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
) -> dict[str, Any]:
    """Build an A+B hybrid Telegram approval card with key points, red-flag audit, and Instant View."""
    meta_parts = ["受眾：B2B 決策者"]
    if ai_score is not None:
        meta_parts.append(f"AI 評分：{ai_score}")
    if word_count is not None:
        meta_parts.append(f"字數：{word_count}")

    lines = ["📝 【Bob 每日文章待審核】", f"標題：{title}", " ｜ ".join(meta_parts)]
    if red_flags:
        lines.append(f"🚩 紅旗警示：偵測到異常詞（{', '.join(red_flags)}），建議退回重寫")
    else:
        lines.append("✅ 紅旗檢查通過（0 項內部詞／受眾偏移）")

    cleaned_points = [str(p).strip() for p in (key_points or []) if str(p).strip()][:3]
    if cleaned_points:
        lines.append("📌 核心論點：")
        lines.extend(f" • {pt[:120]}" for pt in cleaned_points)
    elif (excerpt or "").strip():
        lines.append(f"摘要：{excerpt.strip()[:180]}")

    refs = [str(r).strip() for r in (used_references or []) if str(r).strip()][:5]
    if refs:
        lines.append(f"引用來源：{'、'.join(refs)}")
    if preview_url:
        lines.append(f"⚡ Instant View 全文預覽：{preview_url}")

    row_read: list[dict[str, str]] = [
        {"text": "📄 展開全文 (TG內)", "callback_data": f"{TelegramBlogAction.EXPAND.value}:{post_id}"}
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
        "disable_web_page_preview": not bool(preview_url),
        "reply_markup": {"inline_keyboard": [row_read, row_actions]},
    }


async def handle_blog_callback_query(
    *,
    action_raw: str,
    post_id: str,
    chat_id: int | str,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Handle Bob blog approval/rejection/expand callbacks via shared ApprovalManager & chunking SSOT."""
    action = TelegramBlogAction(action_raw)
    sb = get_supabase_client()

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

        from .telegram_service import telegram_service

        post_row = rows[0]
        header = f"📄 【全文檢視】{post_row.get('title') or ''}\n\n"
        chunks = telegram_service.split_message_chunks(f"{header}{post_row.get('content') or ''}")
        if callback_id:
            await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"📄 展開全文（共 {len(chunks)} 則）"}, config)
        for chunk in chunks:
            await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": chunk, "disable_web_page_preview": True}, config)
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
    if callback_id:
        await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": reply}, config)
    await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply}, config)
    return {"status": "processed" if ok else "failed", "action": action.value, "post_id": post_id}
