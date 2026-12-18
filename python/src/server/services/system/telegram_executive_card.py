"""Executive KPI PNG card renderer and Telegram decision callback closed-loop."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from typing import Any, NotRequired, TypedDict
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NotificationConfig
from src.server.services.projects.task_service import task_service
from src.server.services.scheduler.utils import get_default_project_id
from src.server.services.settings_service import SettingsService
from src.server.services.shared_constants import AgentUUIDs
from src.server.utils import get_supabase_client

logger = get_logger(__name__)
CST = ZoneInfo("Asia/Taipei")

_CJK_FONT_PATHS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
)


class ExecutiveDecisionAction(StrEnum):
    APPROVE_FOLLOWUP = "ed_f"
    APPROVE_BUDGET = "ed_b"
    APPROVE_GENERIC = "ed_a"
    REPUSH_STALLED_LEADS = "ed_rl"
    REVISE_STUCK_BLOGS = "ed_rb"


_DECISION_PREFIXES = frozenset(action.value for action in ExecutiveDecisionAction)


class ExecutiveKpiItem(TypedDict):
    label: str
    value: str
    delta: str
    favorable: NotRequired[bool | None]


class MonthlyBarPoint(TypedDict):
    label: str
    value: float
    display_value: NotRequired[str]
    highlight: NotRequired[bool]
    missing: NotRequired[bool]


class ExecutiveDecisionItem(TypedDict):
    id: str
    action: str
    button_label: str
    summary: str
    assignee_id: NotRequired[str]
    setting_key: NotRequired[str]
    setting_value: NotRequired[str]


class ExecutiveCardPayload(TypedDict):
    title: str
    period: str
    kpis: list[ExecutiveKpiItem]
    chart_title: str
    bars: list[MonthlyBarPoint]
    decisions: list[ExecutiveDecisionItem]
    dashboard_url: NotRequired[str | None]


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _CJK_FONT_PATHS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _delta_color(favorable: bool | None) -> str:
    if favorable is True:
        return "#059669"
    if favorable is False:
        return "#DC2626"
    return "#475569"


def render_executive_card_png(payload: ExecutiveCardPayload) -> bytes:
    """Render a 1200x720 IBCS-style executive KPI card + focal bar chart as PNG bytes."""
    width, height = 1200, 720
    img = Image.new("RGB", (width, height), "#F8FAFC")
    draw = ImageDraw.Draw(img)

    font_title = _load_cjk_font(30)
    font_period = _load_cjk_font(20)
    font_label = _load_cjk_font(19)
    font_kpi = _load_cjk_font(46)
    font_delta = _load_cjk_font(20)
    font_chart_title = _load_cjk_font(24)
    font_bar = _load_cjk_font(18)

    # Header bar
    draw.rectangle([(0, 0), (width, 96)], fill="#0F172A")
    draw.text((40, 28), payload["title"][:42], fill="#FFFFFF", font=font_title)
    draw.text((width - 290, 34), payload["period"][:28], fill="#38BDF8", font=font_period)

    # Top 3 KPI cards
    kpis = payload["kpis"][:3]
    card_w, card_gap, start_x, top_y, card_h = 356, 26, 40, 120, 176
    for idx, kpi in enumerate(kpis):
        x0 = start_x + idx * (card_w + card_gap)
        x1 = x0 + card_w
        draw.rounded_rectangle([(x0, top_y), (x1, top_y + card_h)], radius=14, fill="#FFFFFF", outline="#E2E8F0", width=2)
        draw.text((x0 + 24, top_y + 20), kpi["label"][:24], fill="#64748B", font=font_label)
        draw.text((x0 + 24, top_y + 56), kpi["value"][:14], fill="#0F172A", font=font_kpi)
        delta_color = _delta_color(kpi.get("favorable"))
        draw.text((x0 + 24, top_y + 128), kpi["delta"][:26], fill=delta_color, font=font_delta)

    # Bottom focal chart panel
    panel_x0, panel_y0, panel_x1, panel_y1 = 40, 320, width - 40, height - 32
    draw.rounded_rectangle([(panel_x0, panel_y0), (panel_x1, panel_y1)], radius=14, fill="#FFFFFF", outline="#E2E8F0", width=2)
    draw.text((panel_x0 + 28, panel_y0 + 22), payload["chart_title"][:50], fill="#0F172A", font=font_chart_title)

    bars = payload["bars"][:8]
    if bars:
        max_val = max((b["value"] for b in bars if not b.get("missing")), default=1.0) or 1.0
        chart_left, chart_right = panel_x0 + 48, panel_x1 - 48
        baseline_y, max_bar_h = panel_y1 - 54, 195
        slot_w = (chart_right - chart_left) / len(bars)
        bar_w = min(84, int(slot_w * 0.58))
        for idx, bar in enumerate(bars):
            cx = int(chart_left + slot_w * (idx + 0.5))
            bx0, bx1 = cx - bar_w // 2, cx + bar_w // 2
            val_text = bar.get("display_value") or f"{int(bar['value'])}"
            if bar.get("missing"):
                box_top = baseline_y - 90
                for dy in range(box_top, baseline_y, 12):
                    draw.line([(bx0, dy), (bx0, min(dy + 6, baseline_y))], fill="#DC2626", width=2)
                    draw.line([(bx1, dy), (bx1, min(dy + 6, baseline_y))], fill="#DC2626", width=2)
                draw.line([(bx0, box_top), (bx1, box_top)], fill="#DC2626", width=2)
                draw.text((bx0 + 4, box_top - 26), val_text[:10], fill="#DC2626", font=font_bar)
            else:
                bar_h = max(6, int((bar["value"] / max_val) * max_bar_h)) if bar["value"] > 0 else 4
                by0 = baseline_y - bar_h
                fill_color = "#2563EB" if bar.get("highlight") else "#CBD5E1"
                text_color = "#1D4ED8" if bar.get("highlight") else "#475569"
                draw.rounded_rectangle([(bx0, by0), (bx1, baseline_y)], radius=6, fill=fill_color)
                draw.text((bx0 + 4, by0 - 26), val_text[:10], fill=text_color, font=font_bar)
            draw.text((bx0, baseline_y + 12), bar["label"][:8], fill="#475569", font=font_bar)
        draw.line([(chart_left - 12, baseline_y), (chart_right + 12, baseline_y)], fill="#CBD5E1", width=2)

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_executive_card_caption(payload: ExecutiveCardPayload) -> str:
    """Build a concise BLUF caption (decision-first, zero engineering prose)."""
    lines = [f"📊 *{payload['title']}*（{payload['period']}）", "", "🎯 *待拍板決策*"]
    for idx, dec in enumerate(payload["decisions"][:3], 1):
        lines.append(f"{idx}. {dec['summary']}")
    return "\n".join(lines)[:1024]


def build_executive_decision_markup(
    decisions: list[ExecutiveDecisionItem],
    dashboard_url: str | None = None,
) -> dict[str, Any]:
    """Build 64-byte-safe Telegram inline keyboard for one-tap executive decisions."""
    rows: list[list[dict[str, str]]] = []
    for dec in decisions[:3]:
        cb_data = f"{dec['action']}:{dec['id']}"
        if len(cb_data.encode("utf-8")) > 64:
            cb_data = cb_data.encode("utf-8")[:64].decode("utf-8", errors="ignore")
        rows.append([{"text": dec["button_label"], "callback_data": cb_data}])
    if dashboard_url:
        rows.append([{"text": "📊 開啟完整圖表與明細", "url": dashboard_url}])
    return {"inline_keyboard": rows}


def is_executive_decision_callback(data: str) -> bool:
    """Return True if callback_data targets the executive decision closed loop."""
    if ":" not in data:
        return False
    prefix, decision_id = data.split(":", 1)
    return prefix in _DECISION_PREFIXES and bool(decision_id.strip())


def _record_steering_decision(
    sb: Any,
    note: str,
    setting_key: str | None = None,
    setting_value: str | None = None,
) -> None:
    svc = SettingsService(sb)
    if setting_key and setting_value is not None:
        svc.set_setting(setting_key, setting_value)
    existing = str(svc.get_setting("MANAGEMENT_STEERING_FOCUS") or "").strip()
    stamp = datetime.now(CST).strftime("%Y-%m-%d %H:%M")
    entry = f"- [{stamp} Telegram 拍板] {note}"
    updated = f"{existing}\n{entry}".strip() if existing else entry
    svc.set_setting("MANAGEMENT_STEERING_FOCUS", updated[-2000:])


async def handle_executive_decision_callback(
    action_raw: str,
    decision_id: str,
    chat_id: str | int,
    callback_id: str,
    config: NotificationConfig,
    post_api_fn: Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]],
    supabase_client: Any = None,
) -> dict[str, Any]:
    """Close the executive loop: create task / update SSOT setting / update steering focus."""
    action = ExecutiveDecisionAction(action_raw)
    sb = supabase_client or await asyncio.to_thread(get_supabase_client)
    created_task_id: str | None = None

    if action == ExecutiveDecisionAction.REPUSH_STALLED_LEADS:
        from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
        from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway

        _, stale_leads = await asyncio.to_thread(LeadLifecycleService(sb).fetch_stale_leads, limit=3)
        pushed = 0
        for lead in stale_leads:
            if await telegram_bot_gateway.send_lead_action_card(lead):
                pushed += 1
        toast = f"📌 已重推 {pushed} 家滯留潛客" if pushed else "目前無滯留潛客"
        msg = f"📌 已重新推送 {pushed} 家滯留潛客行動卡供 Alice 推進。" if pushed else "目前沒有待推進的滯留潛客。"
    elif action == ExecutiveDecisionAction.REVISE_STUCK_BLOGS:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.marketing.blog_research_audit import revise_rejected_blog_post
        from src.server.services.shared_constants import BlogStatusEnum

        ok_b, b_res = await asyncio.to_thread(
            BaseRepository(sb).execute_query,
            sb.table("blog_posts").select("id, review_notes").eq("status", BlogStatusEnum.CHANGES_REQUESTED.value).limit(2),  # 合法
            "Fetch stuck blog posts for revision",
        )
        rows = b_res.get("data", []) if ok_b and isinstance(b_res, dict) else []
        triggered = 0
        for row in rows:
            if isinstance(row, dict) and row.get("id"):
                asyncio.create_task(revise_rejected_blog_post(sb, str(row["id"]), str(row.get("review_notes") or "Daily 觸發重寫")))
                triggered += 1
        toast = f"🔄 已啟動 {triggered} 篇重寫" if triggered else "目前無待修文章"
        msg = f"🔄 已背景啟動 {triggered} 篇待修改文章的自動重寫閉環。" if triggered else "目前沒有狀態為待修改的文章。"
    elif action in (ExecutiveDecisionAction.APPROVE_FOLLOWUP, ExecutiveDecisionAction.APPROVE_GENERIC):
        project_id = await asyncio.to_thread(get_default_project_id, sb, "Executive decision task")
        if project_id:
            title = (
                f"[總經理拍板] 啟動高意向製造業名單跟進 ({decision_id})"
                if action == ExecutiveDecisionAction.APPROVE_FOLLOWUP
                else f"[總經理拍板] 執行月報核准項目 ({decision_id})"
            )
            from src.server.services.shared_constants import TaskFeatureEnum

            ok, task_res = await task_service.create_task(
                project_id=project_id,
                title=title,
                description=f"由總經理於 Telegram ({chat_id}) 一鍵拍板核准，需追蹤聯繫→會議→報價→成交進度。",
                assignee_id=AgentUUIDs.MARKET_BOT if action == ExecutiveDecisionAction.APPROVE_FOLLOWUP else AgentUUIDs.SUPERVISOR,
                feature=(
                    TaskFeatureEnum.SALES_FOLLOWUP.value
                    if action == ExecutiveDecisionAction.APPROVE_FOLLOWUP
                    else TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value
                ),
            )
            if ok and isinstance(task_res, dict):
                created_task_id = str(task_res.get("task", {}).get("id") or "")

        focus_note = (
            f"已核准派發高意向名單跟進 ({decision_id})，下期報告須對帳聯繫與會議轉換數。"
            if action == ExecutiveDecisionAction.APPROVE_FOLLOWUP
            else f"已核准執行項目 ({decision_id})。"
        )
        await asyncio.to_thread(_record_steering_decision, sb, focus_note)
        toast = "✅ 已派工並寫入戰略追蹤"
        msg = f"✅ 已核准：{focus_note}" + (f"\n📌 工單 ID：`{created_task_id[:8]}`" if created_task_id else "")
    else:
        await asyncio.to_thread(
            _record_steering_decision,
            sb,
            f"核准改以單筆合格商機成本上限 $0.05 USD 控管算力預算 ({decision_id})。",
            "BUDGET_UNIT_LEAD_LIMIT_USD",
            "0.05",
        )
        toast = "✅ 預算規則已寫入 SSOT"
        msg = f"✅ 已核准（{decision_id}）：算力控管已更新為「單筆合格商機 ≤ $0.05 USD」，並寫入下期戰略對帳焦點。"

    if callback_id:
        await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": toast}, config)
    await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": msg}, config)
    return {
        "status": "processed",
        "action": action.value,
        "decision_id": decision_id,
        "task_id": created_task_id,
    }


async def dispatch_daily_action_bar(sb: Any) -> bool:
    """Send a compact actionable button bar after Daily when stalled leads or stuck blogs exist."""
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
        from src.server.services.shared_constants import BlogStatusEnum
        from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway

        _, stale_leads = await asyncio.to_thread(LeadLifecycleService(sb).fetch_stale_leads, limit=3)
        ok_b, b_res = await asyncio.to_thread(
            BaseRepository(sb).execute_query,
            sb.table("blog_posts").select("id").eq("status", BlogStatusEnum.CHANGES_REQUESTED.value).limit(3),  # 合法
            "Count stuck blog posts for Daily actions",
        )
        stuck_blogs = b_res.get("data", []) if ok_b and isinstance(b_res, dict) else []
        buttons: list[dict[str, str]] = []
        if stale_leads:
            buttons.append({"text": f"📌 重推滯留潛客 ({len(stale_leads)})", "callback_data": f"{ExecutiveDecisionAction.REPUSH_STALLED_LEADS.value}:daily"})
        if stuck_blogs:
            buttons.append({"text": f"🔄 重寫待修文章 ({len(stuck_blogs)})", "callback_data": f"{ExecutiveDecisionAction.REVISE_STUCK_BLOGS.value}:daily"})
        if not buttons:
            return False
        cfg = await telegram_bot_gateway.get_config()
        if not cfg.telegram_chat_id:
            return False
        res = await telegram_bot_gateway._post_telegram_api(
            "sendMessage",
            {
                "chat_id": str(cfg.telegram_chat_id),
                "text": "⚡ <b>Daily 閉環快捷行動</b>（一鍵驅動狀態機）",
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": [buttons]},
            },
            cfg,
        )
        return bool(res.get("ok"))
    except Exception as exc:
        logger.debug(f"ExecutiveCard: Daily action bar skipped: {exc}")
        return False
