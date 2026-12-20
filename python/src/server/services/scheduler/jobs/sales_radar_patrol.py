"""Alice Sales Radar & Follow-up Patrol Job (decomposed from leads_patrol in Phase 6.2)."""

from datetime import UTC, datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from src.server.config.logfire_config import get_logger
from src.server.services.scheduler.utils import get_default_project_id, load_scheduler_config, log_patrol_event
from src.server.services.shared_constants import AgentUUIDs, LeadTrackEnum
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


async def build_lead_outreach_draft(lead: dict, supabase_client: Any = None) -> str:
    """Generate a personalized B2B outreach draft via SalesPitchGenerator SSOT (no hardcoded templates)."""
    from src.server.services.marketing.sales_pitch import SalesPitchGenerator

    company = str(lead.get("company_name") or "目標企業")
    title = str(lead.get("job_title") or "關鍵職缺")
    track = str(lead.get("track") or LeadTrackEnum.ALICE.value)
    clean_need = str(lead.get("identified_need") or "").strip()

    try:
        sb = supabase_client or get_supabase_client()
        pitch_res = await SalesPitchGenerator(sb).generate_pitch(
            company=company,
            job_title=title,
            track=track,
            context={
                "location": lead.get("location"),
                "salary": lead.get("salary"),
                "contact_name": lead.get("contact_name"),
                "identified_need": clean_need or None,
            },
        )
        content = str(pitch_res.get("content") or "").strip() if isinstance(pitch_res, dict) else ""
        if content and not pitch_res.get("error_code"):
            return f"🏢 **【{company} — {title}】**\n{content[:700]}"
    except Exception as err:
        logger.warning(f"Clockwork: SalesPitchGenerator fallback for {company}: {type(err).__name__}")

    snippet = clean_need[:180] + ("..." if len(clean_need) > 180 else "") if clean_need else "待補充具體業務痛點分析"
    return f"🏢 **【{company} — {title}】**\n切入摘要：{snippet}"


def _format_token_count(total_tokens: int) -> str:
    """Format token count concisely (e.g. 25.4 萬 or 8,400)."""
    if total_tokens >= 10_000:
        return f"{total_tokens / 10_000:.1f} 萬"
    return f"{total_tokens:,}"


def build_daily_roi_summary(supabase: Any, since_iso: str, qualified_count: int) -> str:
    """Build a concise 1-line ROI summary (screened count, token volume/cost, cost per qualified lead)."""
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.schemas.settings import NotificationConfig
        from src.server.services.settings_service import load_settings_model

        notif_cfg = load_settings_model(NotificationConfig, supabase)
        twd_rate = notif_cfg.usd_to_twd_rate

        repo = BaseRepository(supabase)
        ok_leads, res_leads = repo.execute_query(
            supabase.table("leads").select("id").gt("created_at", since_iso),
            "Fetch screened lead count for ROI summary",
        )
        screened_count = len(res_leads.get("data", [])) if ok_leads and isinstance(res_leads, dict) else qualified_count
        screened_count = max(screened_count, qualified_count)

        ok_tok, res_tok = repo.execute_query(
            supabase.table("token_usage").select("cost_usd, input_tokens, output_tokens").gt("created_at", since_iso),
            "Fetch token cost for ROI summary",
        )
        rows_tok = res_tok.get("data", []) if ok_tok and isinstance(res_tok, dict) else []
        total_usd = sum(float(r.get("cost_usd") or 0.0) for r in rows_tok if isinstance(r, dict))
        total_tokens = sum(
            int(r.get("input_tokens") or 0) + int(r.get("output_tokens") or 0)
            for r in rows_tok
            if isinstance(r, dict)
        )
        total_twd = total_usd * twd_rate
        cpl_usd = total_usd / max(1, qualified_count)
        cpl_twd = cpl_usd * twd_rate
        return (
            f"\n💰 ROI 摘要：新入庫 {screened_count} → 高意向 {qualified_count} 家｜"
            f"Token {_format_token_count(total_tokens)}（${total_usd:.4f} / 約 NT${total_twd:.1f}）｜"
            f"單家獲客成本 ${cpl_usd:.4f}（約 NT${cpl_twd:.1f}）"
        )
    except Exception as roi_err:
        logger.debug(f"Clockwork: Daily ROI summary skipped: {roi_err}")
        return ""


async def run_lead_followup_reminders(supabase_client: Any = None) -> int:
    """Push Telegram follow-up cards for contacted leads whose next_followup_date is due."""
    from src.server.repositories.base_repository import BaseRepository
    from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway

    try:
        supabase = supabase_client or get_supabase_client()
        repo = BaseRepository(supabase)
        now_iso = datetime.now(UTC).isoformat()
        ok, res = repo.execute_query(
            supabase.table("leads")
            .select("id, company_name, job_title, track, location, salary, contact_name, source_job_url")
            .eq("status", "contacted")
            .lte("next_followup_date", now_iso)
            .order("next_followup_date")
            .limit(5),
            "Fetch due follow-ups",
        )
        raw_due = res.get("data", []) if ok and isinstance(res, dict) else []
        due_leads = raw_due if isinstance(raw_due, list) else []
        sent = 0
        for lead in due_leads:
            if isinstance(lead, dict) and lead.get("id") and await telegram_bot_gateway.send_lead_action_card(lead):
                sent += 1
        return sent
    except Exception as e:
        logger.warning("Clockwork: Lead follow-up reminder check failed (%s)", type(e).__name__)
        return 0


def format_lead_summary(leads: list[dict[str, Any]]) -> str:
    """Format qualified leads into a structured Markdown summary block."""
    return "\n".join(
        f"- **{lead['company_name']}** (產業: {lead.get('industry') or '未標註'} | Score: {lead.get('enrichment_score', 0)})\n"
        f"  職缺: {lead['job_title']}\n"
        f"  痛點需求: {lead.get('identified_need', '無詳細需求')}\n"
        f"  官網/連結: {lead.get('company_website') or lead.get('source_job_url', '無')}"
        for lead in leads
    )


async def run_alice_sales_radar() -> bool:
    """Alice sales pipeline: follow-up reminders, TG radar + interactive cards, and follow-up task."""
    logger.info("🎯 Clockwork: Triggering Alice's Sales Radar...")
    log_patrol_event("alice_sales_radar", "start", "Alice sales radar started.")
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.enrichment_service import EnrichmentService
        from src.server.services.projects.task_service import task_service
        from src.server.services.scheduler.jobs.leads_patrol import fetch_qualified_leads_since, resolve_job_since_iso
        from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway
        from src.server.services.system.telegram_service import telegram_service

        supabase = get_supabase_client()
        scheduler_config = load_scheduler_config(supabase)
        last_run_time = await resolve_job_since_iso("alice_sales_radar", supabase=supabase, config=scheduler_config)

        await run_lead_followup_reminders(supabase_client=supabase)
        leads = fetch_qualified_leads_since(supabase, last_run_time, limit=5)
        if not leads:
            log_patrol_event(
                "alice_sales_radar",
                "completed",
                "Alice sales radar completed (no new qualified leads).",
                details={"leads_count": 0},
            )
            logger.info("🎯 Clockwork: No new qualified leads for sales radar.")
            return False

        outreach_drafts = [await build_lead_outreach_draft(lead, supabase_client=supabase) for lead in leads[:2]]
        outreach_section = "\n\n".join(outreach_drafts)
        cst = ZoneInfo(scheduler_config.system_timezone)
        base_repo = BaseRepository(supabase)

        try:
            top_lines = "\n".join(
                f"{idx}. <b>{escape(str(lead['company_name']), quote=False)}</b> — "
                f"<code>{lead.get('enrichment_score', 0)}分</code> · {escape(str(lead.get('location') or '雙北'), quote=False)}"
                for idx, lead in enumerate(leads[:3], 1)
            )
            roi_line = build_daily_roi_summary(supabase, last_run_time, len(leads))
            telegram_report = (
                f"<b>商業雷達總覽</b> · <code>{datetime.now(cst).strftime('%m/%d %H:%M')}</code>\n"
                f"本期篩選 <code>{len(leads)}</code> 家高意向潛客：\n\n"
                f"{top_lines}"
                f"{escape(roi_line, quote=False)}"
            )
            await telegram_service.send_message(telegram_report, parse_mode="HTML")
            for lead in leads[:3]:
                lead_id = lead.get("id")
                if not lead_id:
                    continue
                if (not lead.get("company_website") or not lead.get("industry")) and await EnrichmentService.enrich_lead(str(lead_id)):
                    ok_refetch, refetch_res = base_repo.execute_query(
                        supabase.table("leads").select("*").eq("id", lead_id).limit(1),
                        "Refetch enriched lead for Telegram card",
                    )
                    refetched = refetch_res.get("data", []) if ok_refetch and isinstance(refetch_res, dict) else []
                    if refetched:
                        lead = refetched[0]
                await telegram_bot_gateway.send_lead_action_card(lead)
        except Exception as tg_err:
            logger.warning(f"Clockwork: Telegram delivery failed: {tg_err}")

        project_id = get_default_project_id(supabase, "Failed to find project for sales follow-up task")
        if project_id:
            try:
                followup_title = f"[Sales Follow-up] Qualified Leads ({datetime.now(cst).strftime('%Y-%m-%d')})"
                followup_desc = (
                    f"## 本期高意向合格潛客名單\n\n{format_lead_summary(leads)}\n\n"
                    f"## 客製化破冰信草稿\n\n{outreach_section}\n\n"
                    f"**行動要求**：請業務團隊於 48 小時內依據上述草稿啟動聯繫並回填進展。"
                )
                from src.server.services.shared_constants import TaskFeatureEnum

                f_success, f_res = await task_service.create_task(
                    project_id=project_id,
                    title=followup_title,
                    description=followup_desc,
                    assignee_id=AgentUUIDs.MARKET_BOT,
                    feature=TaskFeatureEnum.SALES_FOLLOWUP.value,
                )
                if not f_success:
                    logger.warning(f"Clockwork: Failed to create sales follow-up task: {f_res.get('error')}")
            except Exception as task_err:
                logger.warning(f"Clockwork: Failed to create sales follow-up task: {task_err}")

        log_patrol_event("alice_sales_radar", "completed", f"Alice sales radar processed {len(leads)} leads.")
        return True
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Alice sales radar failed: %s", err_type)
        log_patrol_event("alice_sales_radar", "error", f"Alice sales radar failed ({err_type})", details={"error_type": err_type}, level="ERROR")
        return False
