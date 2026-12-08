"""Payload builders and Scheme-C loose-coupled market reference loader for Alice & Bob briefings."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import NotificationConfig
from src.server.services.guardrail_service import GuardrailService
from src.server.services.system.briefing_renderer import (
    BriefingColumn,
    BriefingDeckPayload,
    BriefingSourceItem,
)

logger = get_logger(__name__)
CST = ZoneInfo("Asia/Taipei")
_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]+")


def _clean_briefing_text(text: str) -> str:
    """Strip inline markdown wrappers (e.g. **As-Is**) and unsupported emoji glyphs for PDF/PNG."""
    cleaned = re.sub(r"[*_`]+", "", text or "")
    cleaned = _EMOJI_RE.sub("", cleaned)
    return " ".join(cleaned.split()).strip()


def fetch_latest_published_blog_ref(supabase_client: Any, forbidden_terms: str | None = None) -> str | None:
    """Scheme-C loose coupling: read latest clean published Bob report without blocking Alice."""
    try:
        if forbidden_terms is not None:
            terms = forbidden_terms
        else:
            from src.server.services.settings_service import load_settings_model

            terms = load_settings_model(NotificationConfig, supabase_client).blog_forbidden_terms
        repo = BaseRepository(supabase_client)
        ok, res = repo.execute_query(
            supabase_client.table("blog_posts")
            .select("title, publish_date")
            .eq("status", "published")
            .order("publish_date", desc=True)
            .limit(10),
            "Fetch latest published blog ref for Alice briefing",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_title = _clean_briefing_text(str(row.get("title") or ""))
            if raw_title and not GuardrailService.find_red_flags(raw_title, terms):
                return f"《{raw_title}》（Archon Insights）"
    except Exception as e:
        logger.debug(f"BriefingPayloads: Optional published blog ref skipped: {e}")
    return None


def _split_pitch_sections(pitch_content: str) -> tuple[str, str, str]:
    """Extract 3 concise advisory blocks from pitch text while staying resilient to freeform output."""
    lines = [_clean_briefing_text(ln.strip().lstrip("•-*0123456789. ")) for ln in (pitch_content or "").splitlines() if ln.strip()]
    filtered = [ln for ln in lines if ln and not ln.startswith("【")]
    first = filtered[0][:110] if len(filtered) > 0 else "針對貴司核心營運流程與跨系統人工彙整痛點，提供低風險診斷切入。"
    second = filtered[1][:110] if len(filtered) > 1 else "保留既有 ERP 與資料庫架構，於外圍建立可稽核、可追溯的 AI 自動化決策流。"
    third = filtered[2][:110] if len(filtered) > 2 else "快速完成首個流程驗證，釋放內部工程與營運團隊高價值產能。"
    return first, second, third


def build_swiss_deck_payload(
    *,
    company: str,
    job_title: str,
    industry: str | None = None,
    location: str | None = None,
    pitch_content: str = "",
    market_ref: str | None = None,
    config: NotificationConfig | None = None,
) -> BriefingDeckPayload:
    """Build a Minimalist Swiss (Alice) 1-on-1 advisory briefing payload."""
    today = datetime.now(CST).strftime("%Y.%m.%d")
    p1, p2, p3 = _split_pitch_sections(pitch_content)
    sector = (industry or "").strip() or "B2B 企業營運"
    area = (location or "").strip() or "雙北"
    columns: list[BriefingColumn] = [
        {"index_label": "01 / PAIN POINT", "title": "現況假設診斷", "body": p1, "metric_value": "STEP 01", "metric_unit": "現況與觸發點驗證"},
        {"index_label": "02 / ARCHITECTURE", "title": "系統邊界與整合", "body": p2, "metric_value": "STEP 02", "metric_unit": "權限與低維護債設計"},
        {"index_label": "03 / DISCOVERY", "title": "20 分鐘對焦提問", "body": p3, "metric_value": "STEP 03", "metric_unit": "現場診斷與決策釐清"},
    ]
    sources: list[BriefingSourceItem] = (
        [{"label": "MARKET REF", "text": f"引用市場研報：{market_ref}"}]
        if market_ref
        else [{"label": "ADVISORY", "text": f"依 {company} 公開招募需求與 {sector} 實務整理"}]
    )
    meeting_mins = (config or NotificationConfig()).b2b_meeting_minutes
    return {
        "masthead_left": "ARCHON ADVISORY · SWISS BRIEFING",
        "masthead_right": f"PREPARED FOR {company} ｜ {today}",
        "kicker": f"{sector}顧問提案｜{area} · 1-ON-1 BRIEF",
        "headline": f"{company} AI 決策自動化導入路徑：{job_title}痛點解法",
        "subtitle": "無需汰換既有核心系統，以可稽核的雙軌工作流快速驗證投資回報。",
        "columns": columns,
        "sources": sources,
        "footer_left": "Archon B2B Advisory",
        "footer_right": f"NEXT STEP：預約 {meeting_mins} 分鐘技術架構對焦 →",
    }


def build_editorial_deck_payload(
    *,
    title: str,
    excerpt: str = "",
    key_points: list[str] | None = None,
    used_references: list[str] | None = None,
    ai_score: int | None = None,
    word_count: int | None = None,
    config: NotificationConfig | None = None,
) -> BriefingDeckPayload:
    """Build an Editorial (Bob) market briefing payload."""
    today = datetime.now(CST).strftime("%Y.%m.%d")
    clean_title = _clean_briefing_text(title) or "Archon 產業趨勢深度解析"
    clean_excerpt = _clean_briefing_text(excerpt)
    pts = [_clean_briefing_text(str(p)) for p in (key_points or []) if _clean_briefing_text(str(p))][:3]
    pull_quote = pts[0] if pts else (clean_excerpt[:100] or "企業轉型真正的關鍵，在於建立可追溯、可稽核的自動化決策閉環。")
    paragraphs = pts[1:3] if len(pts) > 1 else [clean_excerpt[:180] or "本篇研報彙整近期 B2B 招募與產業數位轉型訊號，拆解實際落地切入點。"]
    refs_list = [_clean_briefing_text(str(ref))[:80] for ref in (used_references or []) if _clean_briefing_text(str(ref))]
    meeting_mins = (config or NotificationConfig()).b2b_meeting_minutes
    metrics: list[BriefingColumn] = [
        {
            "index_label": "INDUSTRY FOCUS",
            "title": "關鍵剖析對象",
            "body": "",
            "metric_value": refs_list[0][:14] if refs_list else "B2B 企業",
        },
        {
            "index_label": "NEXT STEP",
            "title": "顧問架構對焦",
            "body": "",
            "metric_value": f"{meeting_mins} 分鐘",
        },
    ]
    sources: list[BriefingSourceItem] = [
        {"label": f"[{idx + 1}]", "text": ref_text}
        for idx, ref_text in enumerate(refs_list[:3])
    ] or [{"label": "[1]", "text": "Archon 雙北 B2B 市場情報與公開職缺趨勢彙整"}]
    return {
        "masthead_left": "ARCHON INSIGHTS · MARKET EDITORIAL",
        "masthead_right": f"B2B 產業轉型觀察 ｜ {today}",
        "kicker": "MARKET BRIEFING · 產業趨勢深度拆解",
        "headline": clean_title[:60],
        "subtitle": (clean_excerpt[:110] or "從市場真實需求出發，提煉具可信來源的 B2B 轉型洞察。"),
        "columns": [],
        "pull_quote": pull_quote[:90],
        "paragraphs": [p[:160] for p in paragraphs],
        "metrics": metrics,
        "sources": sources,
        "footer_left": "撰稿編輯：Bob（Senior Marketing Strategist）",
        "footer_right": "Archon Insights · Grounded Briefing",
    }
