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
    BmcBlock,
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


def _format_section_text(lines: list[str], fallback: str, max_chars: int = 420) -> str:
    """Join non-empty section lines with newlines and clamp cleanly at word/sentence boundary."""
    joined = "\n".join(ln for ln in lines if ln).strip()
    if not joined:
        return fallback
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 1].rstrip() + "…"


def _split_pitch_sections(pitch_content: str) -> tuple[str, str, str]:
    """Parse semantic sections (Pain/As-Is, Solution/To-Be, Discovery) without misaligning headings."""
    buckets: dict[str, list[str]] = {"pain": [], "solution": [], "discovery": []}
    current: str | None = None
    fallback_lines: list[str] = []

    section_rules: list[tuple[str, tuple[str, ...]]] = [
        ("discovery", ("探索提問", "discovery", "對焦提問", "提問", "下一步", "action")),
        ("solution", ("目標", "to-be", "架構", "解法", "方案", "導入路徑", "切入建議")),
        ("pain", ("現況", "as-is", "痛點", "診斷", "瓶頸", "觸發點")),
    ]
    label_prefix_re = re.compile(
        r"^(?:現況\s*(?:\(As-Is\))?(?:\s*與不作為代價)?|目標\s*(?:\(To-Be\))?(?:\s*與時程)?|探索提問\s*(?:\(Discovery\))?|痛點假設|架構解法|對焦提問)\s*[：:]\s*",
        re.IGNORECASE,
    )

    for raw_line in (pitch_content or "").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        is_md_heading = stripped.startswith("#")
        cleaned = _clean_briefing_text(stripped.lstrip("#•-* "))
        if not cleaned or cleaned.startswith("【"):
            continue

        lowered = cleaned.lower()
        matched_section: str | None = None
        for sec_key, keywords in section_rules:
            if any(kw in lowered for kw in keywords) and (is_md_heading or len(cleaned) < 42 or ":" in cleaned or "：" in cleaned):
                matched_section = sec_key
                break

        if matched_section:
            current = matched_section
            stripped_body = label_prefix_re.sub("", cleaned).strip()
            if stripped_body and not (is_md_heading and len(stripped_body) < 20):
                buckets[current].append(stripped_body)
            continue

        if is_md_heading:
            continue
        if current:
            buckets[current].append(cleaned)
        else:
            fallback_lines.append(cleaned)

    if not any(buckets.values()) and fallback_lines:
        buckets["pain"] = fallback_lines[0:1]
        buckets["solution"] = fallback_lines[1:2]
        buckets["discovery"] = fallback_lines[2:4]

    first = _format_section_text(
        buckets["pain"],
        "針對貴司核心營運流程與跨系統人工彙整痛點，提供低風險診斷切入。",
    )
    second = _format_section_text(
        buckets["solution"],
        "保留既有 ERP 與資料庫架構，於外圍建立可稽核、可追溯的 AI 自動化決策流。",
    )
    third = _format_section_text(
        buckets["discovery"],
        "1. 目前跨系統整合與人工對帳的瓶頸為何？\n2. 預計何時啟動首個 PoC 驗證？",
    )
    return first, second, third


def build_swiss_deck_payload(
    *,
    company: str,
    job_title: str,
    industry: str | None = None,
    location: str | None = None,
    pitch_content: str = "",
    market_ref: str | None = None,
    track: str | None = None,
    config: NotificationConfig | None = None,
) -> BriefingDeckPayload:
    """Build a Minimalist Swiss (Alice/David) 1-on-1 SCQA executive briefing payload."""
    cfg = config or NotificationConfig()
    today = datetime.now(CST).strftime("%Y.%m.%d")
    clean_company = _clean_briefing_text(company) or company
    p1, p2, p3 = _split_pitch_sections(pitch_content)
    sector = (industry or "").strip() or "B2B 企業營運"
    area = (location or "").strip() or "雙北"
    meeting_mins = cfg.b2b_meeting_minutes
    is_david = (track or "").lower() == "david"
    p1_sentences = [s.strip() for s in re.split(r"[。\n]+", p1) if s.strip()]
    complication_text = (
        p1_sentences[1][:110]
        if len(p1_sentences) > 1
        else f"{sector}跨系統人工彙整與稽核缺口持續累積，直接拖慢交付時效與決策追蹤。"
    )
    columns: list[BriefingColumn] = [
        {
            "index_label": "COST OF INACTION",
            "title": "現況痛點拆解" if is_david else "不作為的營運代價",
            "body": p1,
            "metric_value": "ZERO",
            "metric_unit": "無需汰換既有核心系統",
        },
        {
            "index_label": "EXECUTION ROADMAP",
            "title": "分階段導入藍圖" if is_david else "外圍架構與導入時程",
            "body": p2,
            "metric_value": "分階段",
            "metric_unit": "單一場景 PoC → 生產級整合",
        },
        {
            "index_label": f"{meeting_mins}-MIN DISCOVERY",
            "title": "面試對焦提問" if is_david else f"{meeting_mins} 分鐘對焦提問",
            "body": p3,
            "metric_value": f"{meeting_mins} MIN",
            "metric_unit": "現場架構診斷與 ROI 釐清",
        },
    ]
    sources: list[BriefingSourceItem] = (
        [{"label": "MARKET REF", "text": f"引用市場研報：{market_ref}"}]
        if market_ref
        else [{"label": "ADVISORY", "text": f"依 {clean_company} 公開招募需求與 {sector} 實務整理"}]
    )
    return {
        "masthead_left": "ARCHON ADVISORY · SWISS EXECUTIVE BRIEF",
        "masthead_right": f"PREPARED FOR {clean_company} ｜ {today}",
        "kicker": f"{sector}顧問提案｜{area} · 1-ON-1 架構提案",
        "headline": f"不汰換既有系統，打通 {clean_company} AI 與核心業務整合斷層",
        "subtitle": "保留既有 ERP / 核心資料庫，於外圍建置可稽核 AI 中介層以驗證投資回報。",
        "scqa_situation": f"正招募「{job_title}」推動 {sector} 數位與 AI 應用落地。",
        "scqa_complication": complication_text,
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
    industry: str = "",
    ai_score: int | None = None,
    word_count: int | None = None,
    config: NotificationConfig | None = None,
) -> BriefingDeckPayload:
    """Build an Editorial (Bob) market briefing payload."""
    today = datetime.now(CST).strftime("%Y.%m.%d")
    clean_title = _clean_briefing_text(title) or "Archon 產業趨勢深度解析"
    clean_excerpt = _clean_briefing_text(excerpt)
    pts = [_clean_briefing_text(str(p)) for p in (key_points or []) if _clean_briefing_text(str(p))][:5]
    pull_quote = pts[0] if pts else (clean_excerpt[:140] or "企業轉型真正的關鍵，在於建立可追溯、可稽核的自動化決策閉環。")
    paragraphs = pts[1:3] if len(pts) > 3 else (pts[1:4] if len(pts) > 1 else [clean_excerpt[:300] or "本篇研報彙整近期 B2B 招募與產業數位轉型訊號，拆解實際落地切入點。"])
    refs_list = [_clean_briefing_text(str(ref))[:80] for ref in (used_references or []) if _clean_briefing_text(str(ref))]
    cfg = config or NotificationConfig()
    meeting_mins = cfg.b2b_meeting_minutes
    if industry.strip():
        focus_title, focus_value = "關鍵剖析產業", industry.strip()
    elif refs_list:
        focus_title = "關鍵剖析對象"
        focus_value = refs_list[0] if len(refs_list[0]) <= 14 else f"{len(refs_list)} 家企業"
    else:
        focus_title, focus_value = "關鍵剖析對象", "B2B 企業"
    metrics: list[BriefingColumn] = [
        {
            "index_label": "INDUSTRY FOCUS",
            "title": focus_title,
            "body": "",
            "metric_value": focus_value,
        },
        {
            "index_label": "NEXT STEP",
            "title": "顧問架構對焦",
            "body": "",
            "metric_value": f"{meeting_mins} 分鐘",
        },
    ]
    why_now_body = (pts[3][:110] if len(pts) > 3 else clean_excerpt[:110]) or "從跨部門人工彙整與既有系統整合斷層切入，無需汰換核心架構。"
    sidebar_callouts: list[BriefingColumn] = [
        {
            "index_label": "01 / WHY NOW",
            "title": "切入時機",
            "body": why_now_body,
        },
        {
            "index_label": "02 / ROADMAP",
            "title": "導入節奏",
            "body": f"{meeting_mins} 分鐘對焦 → 單一場景 PoC → 可稽核生產級落地。",
        },
    ]
    sources: list[BriefingSourceItem] = [
        {"label": f"[{idx + 1}]", "text": ref_text}
        for idx, ref_text in enumerate(refs_list[:3])
    ] or [{"label": "[1]", "text": "Archon 雙北 B2B 市場情報與公開職缺趨勢彙整"}]
    return {
        "masthead_left": "ARCHON INSIGHTS · INDUSTRY RESEARCH NOTE",
        "masthead_right": f"B2B 產業轉型快報 ｜ {today}",
        "kicker": "MARKET BRIEFING · 產業趨勢深度拆解",
        "headline": clean_title[:60],
        "subtitle": (clean_excerpt[:150] or "從市場真實需求出發，提煉具可信來源的 B2B 轉型洞察與落地路徑。"),
        "columns": [],
        "pull_quote": pull_quote[:130],
        "paragraphs": [p[:320] for p in paragraphs[:3]],
        "metrics": metrics,
        "sidebar_callouts": sidebar_callouts,
        "sources": sources,
        "footer_left": "Archon Insights · B2B Research Briefing",
        "footer_right": f"預約 {meeting_mins} 分鐘產業架構診斷 →",
    }


def build_bmc_deck_payload(
    *,
    target_title: str,
    references: list[str] | None = None,
    key_points: list[str] | None = None,
    roi_summary: str = "",
    industry: str = "",
    config: NotificationConfig | None = None,
) -> BriefingDeckPayload:
    """Build an Internal 9-block Strategyzer Deal Qualification BMC payload for approval review."""
    cfg = config or NotificationConfig()
    today = datetime.now(CST).strftime("%Y.%m.%d")
    refs = [_clean_briefing_text(r) for r in (references or []) if _clean_briefing_text(r)]
    pts = [_clean_briefing_text(p) for p in (key_points or []) if _clean_briefing_text(p)]
    lead_company = refs[0][:28] if refs else "本期鎖定企業"
    sector_label = industry.strip() or "目標產業"
    vp_primary = pts[0][:85] if pts else f"針對 {lead_company} 保留既有核心系統，於外圍建置可稽核 AI 中介層"
    vp_secondary = pts[1][:85] if len(pts) > 1 else "先以單一高頻人工流程驗證 ROI，降低跨部門導入風險"
    from src.server.schemas.blog_quality_settings import BlogQualityConfig

    min_gate_score = BlogQualityConfig().blog_min_send_score
    bmc_blocks: dict[str, BmcBlock] = {
        "kp": {"tag": "KP · 關鍵合作夥伴", "title": "情報與技術支撐", "items": ["公開招募訊號、官網技術線索、LinkedIn X-Ray", "Alice（探勘）／Bob（研報）／David（架構）"]},
        "ka": {"tag": "KA · 關鍵活動", "title": "本案專屬交付動作", "items": [f"對 {lead_company} 既有系統邊界進行 {cfg.b2b_meeting_minutes} 分鐘架構盤點", "階段一：單一高頻流程 PoC 驗證與資料權限隔離"]},
        "kr": {"tag": "KR · 關鍵資源與待驗證假設", "title": "護城河與紅燈假設", "items": [f"RAG 案例庫與產業護欄規則（>= {min_gate_score} 分門檻）", "待驗證假設：對方既有系統 API 開放程度與資安規範"]},
        "vp": {"tag": "VP · 價值主張", "title": "為何此客戶願意買單？", "items": [vp_primary, vp_secondary, f"不汰換核心架構，貼合 {sector_label} 稽核與人工覆核要求"]},
        "cr": {"tag": "CR · 顧客關係", "title": "買方委員會互動", "items": [f"{cfg.b2b_meeting_minutes} 分鐘技術架構診斷（IT/營運雙窗口）", "SCQA One-Pager 助窗口對內爭取預算核准"]},
        "ch": {"tag": "CH · 通路", "title": "觸達決策者路徑", "items": ["Telegram 雷達互動卡一鍵啟動提案", "LinkedIn X-Ray 鎖定研發/資訊/營運主管"]},
        "cs": {"tag": "CS · 目標客群", "title": "本案鎖定對象", "items": [f"鎖定企業：{lead_company}（{sector_label}）", f"實證依據：共引用 {max(1, len(refs))} 筆招募與官網訊號"]},
        "cost": {"tag": "COST · 成本結構", "title": "獲客與交付成本", "items": [_clean_briefing_text(roi_summary)[:85] or "依 token_usage 實測分層計算單家獲客成本", f"顧問投入：{cfg.b2b_meeting_minutes} 分鐘對焦 + 依系統盤點評估整合工時"]},
        "rev": {"tag": "REVENUE · 收入來源", "title": "分期定價與擴張", "items": ["階段一：單一高頻流程 PoC 驗證專案費", "階段二：生產級系統整合導入費 ＋ 護欄維運月費"]},
    }
    return {
        "masthead_left": "INTERNAL BMC · 內部商業模式圖",
        "masthead_right": f"{today} ｜ 內部審批與打單策略對齊用",
        "kicker": "INTERNAL DECISION CANVAS",
        "headline": _clean_briefing_text(target_title)[:44] or lead_company,
        "subtitle": "",
        "columns": [],
        "bmc_blocks": bmc_blocks,
        "footer_left": "Archon 內部商業模式圖（Internal Use Only — 用於審批是否投入顧問資源）",
        "footer_right": "核准後對外請改用 SCQA One-Pager / 產業快報 →",
    }
