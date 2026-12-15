"""Telegram interactive lead action cards and closed-loop callback handlers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from html import escape
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import CrawlerJobConfig, NotificationConfig
from src.server.services.marketing.sales_pitch import (
    SalesPitchGenerator,
    build_linkedin_xray_url,
    is_official_company_website,
    resolve_official_website,
)
from src.server.services.shared_constants import LeadStatusEnum, LeadTrackEnum
from src.server.utils import get_supabase_client

from .telegram_formatting import reply_callback_and_message

PostApiFn = Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]]

logger = get_logger(__name__)


class TelegramLeadAction(StrEnum):
    DAVID_PITCH = "ld_d"
    ALICE_PITCH = "ld_a"
    DEEP_RESEARCH = "ld_r"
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


def _clean_opt(val: Any) -> str:
    """Return stripped value or empty string when missing/placeholder."""
    s = str(val or "").strip()
    return "" if not s or s == "未提供" else s


def build_lead_card_payload(
    lead: dict[str, Any], chat_id: str, config: NotificationConfig | None = None
) -> dict[str, Any]:
    """Build a scannable HTML dual-track Telegram card with 64-byte-safe inline buttons."""
    lead_id = str(lead.get("id") or "")
    company = str(lead.get("company_name") or "未知公司")
    job_title = str(lead.get("job_title") or "未知職缺")
    track = str(lead.get("track") or LeadTrackEnum.BOTH.value).lower()
    location = _clean_opt(lead.get("location"))
    salary = _clean_opt(lead.get("salary"))
    contact_name = _clean_opt(lead.get("contact_name"))
    job_url = str(lead.get("source_job_url") or "")
    website = str(lead.get("company_website") or "").strip()
    industry = _clean_opt(lead.get("industry"))
    employees = _clean_opt(lead.get("company_employees"))
    xray_url = build_linkedin_xray_url(company)
    score = lead.get("enrichment_score")
    snippet_limit = (config or NotificationConfig()).telegram_snippet_length
    raw_need = " ".join(str(lead.get("identified_need") or "").split())
    need_snippet = (raw_need[:snippet_limit] + "...") if len(raw_need) > snippet_limit else raw_need

    meta_parts: list[str] = []
    if score is not None:
        meta_parts.append(f"<code>{escape(str(score), quote=False)}分</code>")
    if location:
        meta_parts.append(escape(location, quote=False))
    meta_parts.append(f"<code>{escape(track, quote=False)}</code>")

    lines = [f"<b>{escape(company, quote=False)}</b> — {escape(job_title, quote=False)}", " · ".join(meta_parts)]
    extra_parts = [p for p in (industry, employees, salary, contact_name) if p]
    if extra_parts:
        lines.append(" · ".join(escape(p, quote=False) for p in extra_parts))

    from src.server.services.crawling.lead_evaluator import detect_title_inflation_warning

    inflation_warn = detect_title_inflation_warning(job_title, employees, salary)
    if inflation_warn:
        lines.append(escape(inflation_warn, quote=False))
    if need_snippet:
        lines.append(f"\n<b>切入點</b>\n{escape(need_snippet, quote=False)}")

    row_links: list[dict[str, str]] = []
    if job_url:
        row_links.append({"text": "🔗 104 職缺", "url": job_url})
    if website.startswith("http"):
        row_links.append({"text": "🌐 公司官網", "url": website})
    row_links.append({"text": "🔍 找決策者", "url": xray_url})

    row_generate: list[dict[str, str]] = []
    if track in (LeadTrackEnum.DAVID.value, LeadTrackEnum.BOTH.value):
        row_generate.append({"text": "📝 David As-To-Be", "callback_data": f"{TelegramLeadAction.DAVID_PITCH.value}:{lead_id}"})
    if track in (LeadTrackEnum.ALICE.value, LeadTrackEnum.BOTH.value):
        row_generate.append({"text": "💼 Alice 顧問結論", "callback_data": f"{TelegramLeadAction.ALICE_PITCH.value}:{lead_id}"})
    if not row_generate:
        row_generate.append({"text": "💼 Alice 顧問結論", "callback_data": f"{TelegramLeadAction.ALICE_PITCH.value}:{lead_id}"})
    research_label = "📄 David 求職亮點" if track == LeadTrackEnum.DAVID.value else "🕵️ 深度背調"
    row_generate.append({"text": research_label, "callback_data": f"{TelegramLeadAction.DEEP_RESEARCH.value}:{lead_id}"})

    return {
        "chat_id": str(chat_id),
        "text": "\n".join(lines),
        "parse_mode": "HTML",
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


def _load_crawler_config(sb: Any) -> CrawlerJobConfig:
    from src.server.services.settings_service import load_settings_model

    return load_settings_model(CrawlerJobConfig, sb)


def _get_followup_days(sb: Any) -> int:
    return max(1, _load_crawler_config(sb).lead_followup_days)


async def _render_lead_swiss_assets(
    sb: Any,
    lead: dict[str, Any],
    company: str,
    job_title: str,
    pitch_content: str,
    config: NotificationConfig,
    track: str | None = None,
) -> tuple[bytes, bytes]:
    """DRY helper: resolve optional published Bob reference (Scheme C) and render Swiss PNG + PDF."""
    from .briefing_payloads import build_swiss_deck_payload, fetch_latest_published_blog_ref
    from .briefing_renderer import BriefingTheme, render_briefing_assets

    market_ref = await asyncio.to_thread(fetch_latest_published_blog_ref, sb, config.blog_forbidden_terms)
    deck = build_swiss_deck_payload(
        company=company,
        job_title=job_title,
        industry=lead.get("industry"),
        location=lead.get("location"),
        pitch_content=pitch_content,
        market_ref=market_ref,
        track=track or str(lead.get("track") or ""),
        config=config,
    )
    return await render_briefing_assets(deck, BriefingTheme.SWISS, config=config)


async def _handle_deep_research_action(
    *,
    lead: dict[str, Any],
    lead_id: str,
    company: str,
    job_title: str,
    chat_id: str | int,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Dispatch an on-demand deep-research or David resume-highlight task via WorkflowEngine."""
    from src.server.services.scheduler.utils import normalize_agent_identity
    from src.server.services.shared_constants import AgentUUIDs

    from .telegram_command_handlers import create_inbound_task, dispatch_inbound_task

    lead_track = str(lead.get("track") or LeadTrackEnum.ALICE.value).lower()
    if lead_track == LeadTrackEnum.DAVID.value:
        instruction = (
            f"針對「{company} - {job_title}」產出 David 求職履歷亮點、技術對齊點、面試切入策略，"
            f"並附上「面試準備與 30-60-90 天上任推進時程表」（參考位置：{lead.get('location') or '雙北'}）。"
        )
        target_uuid = AgentUUIDs.SUPERVISOR
    else:
        instruction = (
            f"針對「{company}（{lead.get('industry') or '企業'}）- {job_title}」執行深度公司背調、痛點與解法分析，"
            "並務必產出「分階段導入時程與里程碑」（含 Day 1 20 分鐘架構對焦、Stage 1 單一高頻場景 PoC 與前置資料/API 條件、"
            "Stage 2 生產級整合之合理預估週期與可量化驗收指標；依公司規模與系統複雜度估算，禁止套用固定 14/30 天模板）。"
        )
        target_uuid = AgentUUIDs.MARKET_BOT
    assignee_id, assignee_name = normalize_agent_identity(target_uuid)

    task_id = await create_inbound_task(instruction, assignee_id, assignee_name)
    dispatch_inbound_task(task_id, assignee_id)
    reply = f"🕵️ 已啟動深度分析工單 `{task_id[:8]}`（{assignee_name}）：{company}｜完成後將自動回傳 Telegram。"
    await reply_callback_and_message(post_api_fn, config, chat_id, callback_id, "已啟動深度分析", reply)
    return {"status": "processed", "action": TelegramLeadAction.DEEP_RESEARCH.value, "lead_id": lead_id, "task_id": task_id}


async def _handle_pitch_generation_action(
    sb: Any, lead: dict[str, Any], action: TelegramLeadAction, lead_id: str,
    chat_id: str | int, callback_id: str, config: NotificationConfig, post_api_fn: PostApiFn,
) -> dict[str, Any]:
    """Generate David/Alice pitch, persist pitch_content, and deliver Swiss PNG + fallback text."""
    company = str(lead.get("company_name") or "目標公司")
    job_title = str(lead.get("job_title") or "職缺")
    if not lead.get("company_website") or not lead.get("industry"):
        from src.server.services.enrichment_service import EnrichmentService

        if await EnrichmentService.enrich_lead(lead_id):
            fetched_lead = await asyncio.to_thread(_fetch_lead_by_id, sb, lead_id)
            if fetched_lead:
                lead = fetched_lead

    if action == TelegramLeadAction.ALICE_PITCH:
        from src.server.services.settings_service import load_settings_model

        crawler_cfg = await asyncio.to_thread(load_settings_model, CrawlerJobConfig, sb)
        if not is_official_company_website(lead.get("company_website"), crawler_cfg):
            resolved_site = await resolve_official_website(company, lead.get("company_website"), crawler_cfg)
            if resolved_site:
                await asyncio.to_thread(_update_lead_fields, sb, lead_id, {"company_website": resolved_site}, "Resolve official website")
                lead["company_website"] = resolved_site
    track = LeadTrackEnum.DAVID.value if action == TelegramLeadAction.DAVID_PITCH else LeadTrackEnum.ALICE.value
    context = {
        k: lead.get(k)
        for k in ("location", "salary", "contact_name", "industry", "company_employees", "company_website", "identified_need")
    }
    pitch_res = await SalesPitchGenerator(sb).generate_pitch(company=company, job_title=job_title, track=track, context=context)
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
    contact_val = str(lead.get("contact_name") or "").strip().upper()
    generic_labels = {lbl.strip().upper() for lbl in _load_crawler_config(sb).generic_contact_labels.split(",") if lbl.strip()}
    dm_warn = "⚠️ 尚未鎖定決策者，建議先點「🔍 找決策者」確認對象後再寄出\n\n" if (not contact_val or contact_val in generic_labels) else ""
    reply_text = f"{header}｜{company}\n\n{dm_warn}{content[:config.telegram_reply_max_chars]}"
    reply_markup = {"inline_keyboard": [[{"text": "🔍 找決策者", "url": xray_url}], _build_status_buttons(lead_id)]}
    if callback_id:
        await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": f"已生成 {header}"}, config)

    photo_sent = False
    try:
        from .telegram_service import telegram_service

        png_bytes, _ = await _render_lead_swiss_assets(sb, lead, company, job_title, content, config, track=track)
        photo_sent = await telegram_service.send_photo(
            png_bytes, caption=reply_text, filename=f"alice_swiss_{lead_id[:8]}.png", parse_mode="", reply_markup=reply_markup
        )
        if photo_sent and len(reply_text) > 1024:
            await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply_text, "disable_web_page_preview": True}, config)
    except Exception as e:
        logger.debug(f"TelegramLeadHandlers: Swiss PNG preview fallback to text: {e}")

    if not photo_sent:
        await post_api_fn(
            "sendMessage", {"chat_id": str(chat_id), "text": reply_text, "disable_web_page_preview": True, "reply_markup": reply_markup}, config
        )
    return {"status": "processed", "action": action.value, "lead_id": lead_id, "track": track}


async def _handle_mark_contacted_action(
    sb: Any, lead: dict[str, Any], lead_id: str, chat_id: str | int,
    callback_id: str, config: NotificationConfig, post_api_fn: PostApiFn,
    message_id: int | str | None = None,
) -> dict[str, Any]:
    """Transition lead to contacted with SSOT follow-up date and send Swiss PDF briefing."""
    company, job_title = str(lead.get("company_name") or "目標公司"), str(lead.get("job_title") or "職缺")
    followup_days = await asyncio.to_thread(_get_followup_days, sb)
    now = datetime.now(UTC)
    next_followup = now + timedelta(days=followup_days)
    await asyncio.to_thread(
        _update_lead_fields, sb, lead_id,
        {"status": LeadStatusEnum.CONTACTED.value, "last_contacted_at": now.isoformat(), "next_followup_date": next_followup.isoformat()},
        "Mark lead contacted from Telegram",
    )
    reply = f"✅ 已標記聯絡：{company}（{job_title}）\n將於 {followup_days} 天後（{next_followup.strftime('%Y-%m-%d')}）提醒跟進。"
    await reply_callback_and_message(
        post_api_fn, config, chat_id, callback_id, f"✅ 已更新為 {LeadStatusEnum.CONTACTED.value}", reply,
        message_id=message_id, clear_markup=True,
    )
    try:
        from .telegram_service import telegram_service

        _, pdf_bytes = await _render_lead_swiss_assets(sb, lead, company, job_title, str(lead.get("pitch_content") or ""), config)
        await telegram_service.send_document(
            pdf_bytes, caption=f"📄 瑞士極簡顧問簡報 PDF｜{company}", filename=f"alice_briefing_{lead_id[:8]}.pdf", parse_mode=""
        )
    except Exception as e:
        logger.debug(f"TelegramLeadHandlers: Post-contact PDF skipped: {e}")
    return {"status": "processed", "action": TelegramLeadAction.MARK_CONTACTED.value, "lead_id": lead_id, "followup_days": followup_days}


async def _handle_skip_archive_action(
    sb: Any, lead: dict[str, Any], lead_id: str, chat_id: str | int,
    callback_id: str, config: NotificationConfig, post_api_fn: PostApiFn,
    message_id: int | str | None = None,
) -> dict[str, Any]:
    """Archive a skipped lead from Telegram callback."""
    company, job_title = str(lead.get("company_name") or "目標公司"), str(lead.get("job_title") or "職缺")
    await asyncio.to_thread(
        _update_lead_fields, sb, lead_id,
        {"status": LeadStatusEnum.ARCHIVED.value, "auto_archived_reason": "telegram_skipped"}, "Archive lead skipped from Telegram",
    )
    await reply_callback_and_message(
        post_api_fn, config, chat_id, callback_id, "🗑️ 已封存", f"🗑️ 已封存略過：{company}（{job_title}）",
        message_id=message_id, clear_markup=True,
    )
    return {"status": "processed", "action": TelegramLeadAction.SKIP_ARCHIVE.value, "lead_id": lead_id}


async def handle_lead_callback_query(
    action_raw: str, lead_id: str, chat_id: str | int, callback_id: str,
    config: NotificationConfig, post_api_fn: PostApiFn, supabase_client: Any = None,
    message_id: int | str | None = None,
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

    if action == TelegramLeadAction.DEEP_RESEARCH:
        return await _handle_deep_research_action(
            lead=lead, lead_id=lead_id, company=str(lead.get("company_name") or "目標公司"),
            job_title=str(lead.get("job_title") or "職缺"), chat_id=chat_id, callback_id=callback_id, config=config, post_api_fn=post_api_fn,
        )
    if action in (TelegramLeadAction.DAVID_PITCH, TelegramLeadAction.ALICE_PITCH):
        return await _handle_pitch_generation_action(sb, lead, action, lead_id, chat_id, callback_id, config, post_api_fn)
    if action == TelegramLeadAction.MARK_CONTACTED:
        return await _handle_mark_contacted_action(sb, lead, lead_id, chat_id, callback_id, config, post_api_fn, message_id=message_id)
    return await _handle_skip_archive_action(sb, lead, lead_id, chat_id, callback_id, config, post_api_fn, message_id=message_id)
