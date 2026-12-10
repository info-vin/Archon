"""
Business Monitoring Jobs for Scheduler (Phase 5.9.6 Refactor)
Handles leads, market reports, and sales operations.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.server.config.logfire_config import get_logger
from src.server.services.scheduler.utils import log_patrol_event
from src.server.services.shared_constants import AgentUUIDs
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


async def run_auto_fetch_leads() -> bool:
    """Clockwork task to trigger Alice's daily lead auto-fetch."""
    logger.info("📡 Clockwork: Triggering daily Alice job search...")
    log_patrol_event("alice_auto_fetch", "start", "Daily auto-fetch started.")
    try:
        from src.server.services.job_board_service import JobBoardService

        service = JobBoardService()
        new_leads = await service.auto_fetch_daily_leads()

        log_patrol_event(
            "alice_auto_fetch",
            "completed",
            f"Daily auto-fetch completed. {new_leads} new leads saved.",
            details={"new_leads_count": new_leads},
        )
        logger.info(f"✅ Clockwork: Alice daily auto-fetch finished ({new_leads} leads).")
        return True
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Alice auto-fetch failed: %s", err_type)
        log_patrol_event(
            "alice_auto_fetch",
            "error",
            f"Daily auto-fetch failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def run_prune_stale_leads() -> bool:
    """Clockwork task to prune stale leads (Scenario D Pruning Loop)."""
    logger.info("🧹 Clockwork: Triggering hourly prune stale leads...")
    log_patrol_event("prune_stale_leads", "start", "Stale leads pruning started.")
    try:
        from src.server.services.enrichment_service import EnrichmentService

        pruned_count = await EnrichmentService.prune_stale_leads()

        if pruned_count > 0:
            log_patrol_event(
                "prune_stale_leads",
                "completed",
                f"Stale leads pruning completed. {pruned_count} leads archived.",
                details={"pruned_count": pruned_count},
            )
        logger.info(f"✅ Clockwork: Stale leads pruning finished ({pruned_count} leads archived).")
        return True
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Pruning stale leads failed: %s", err_type)
        log_patrol_event(
            "prune_stale_leads",
            "error",
            f"Pruning stale leads failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def build_lead_outreach_draft(lead: dict, supabase_client: Any = None) -> str:
    """Generate a personalized B2B outreach draft via SalesPitchGenerator SSOT (no hardcoded templates)."""
    from src.server.services.marketing.sales_pitch import SalesPitchGenerator
    from src.server.services.shared_constants import LeadTrackEnum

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


async def run_market_report() -> bool:
    """Triggering Bob (MarketingBot) to summarize recent leads."""
    logger.info("✍️ Clockwork: Triggering Bob's Market Report...")
    log_patrol_event("bob_market_report", "start", "Bob market report started.")
    try:
        from src.server.services.projects.task_service import task_service
        from src.server.services.scheduler.utils import get_default_project_id, load_scheduler_config
        from src.server.services.scheduler_service import scheduler_service

        supabase = get_supabase_client()
        scheduler_config = load_scheduler_config(supabase)

        fallback_td = timedelta(hours=scheduler_config.market_report_fallback_hours)
        # Resolve LAST_RUN_BOB_MARKET_REPORT dynamically via centralized scheduler_service helper
        last_run_dt = await scheduler_service._get_last_run("bob_market_report", supabase=supabase)
        if last_run_dt:
            last_run_time = last_run_dt.isoformat()
        else:
            last_run_time = (datetime.now(UTC) - fallback_td).isoformat()

        from src.server.repositories.base_repository import BaseRepository
        base_repo = BaseRepository(supabase)
        await run_lead_followup_reminders(supabase_client=supabase)
        # Qualified Leads Only: Filter for high-intent qualified leads
        success, res_dict = base_repo.execute_query(
            supabase.table("leads")
            .select(
                "id, company_name, job_title, status, enrichment_score, source_job_url, "
                "identified_need, track, location, salary, contact_name, company_website, company_employees, industry"
            )
            .eq("status", "qualified")
            .gt("created_at", last_run_time)
            .order("enrichment_score", desc=True)
            .limit(5),
            "Failed to fetch qualified leads for market report",
        )
        leads = res_dict.get("data", []) if success else []
        if not leads:
            logger.info("✍️ Clockwork: No new qualified leads to report on. (Cycle logged)")
            return False

        from src.server.schemas.blog_quality_settings import BlogQualityConfig
        from src.server.services.prompt_service import prompt_service
        from src.server.services.settings_service import load_settings_model

        blog_config = load_settings_model(BlogQualityConfig, supabase)
        focused_leads = leads[: max(1, blog_config.blog_focus_lead_limit)]
        cst = ZoneInfo(scheduler_config.system_timezone)
        lead_summary = "\n".join(
            f"- **{lead['company_name']}** (產業: {lead.get('industry') or '未標註'} | Score: {lead.get('enrichment_score', 0)})\n"
            f"  職缺: {lead['job_title']}\n"
            f"  痛點需求: {lead.get('identified_need', '無詳細需求')}\n"
            f"  官網/連結: {lead.get('company_website') or lead.get('source_job_url', '無')}"
            for lead in focused_leads
        )
        task_title = f"Daily Market Intelligence ({datetime.now(cst).strftime('%Y-%m-%d')})"
        task_desc = prompt_service.get_prompt("LEADS_PATROL_PROMPT").format(
            lead_count=len(focused_leads), lead_summary=lead_summary
        )

        project_id = get_default_project_id(supabase, "Failed to find project for marketing task")
        if not project_id:
            logger.warning("Clockwork: No projects found to attach marketing task.")
            return False

        success, tr = await task_service.create_task(
            project_id=project_id,
            title=task_title,
            description=task_desc,
            assignee_id=AgentUUIDs.MARKET_BOT,
        )
        if success:
            logger.info(f"✍️ Clockwork: Created Market Report task {tr['task']['id']} (auto-enqueued).")

            # Generate personalized outreach drafts for Top 1~2 qualified leads via SalesPitchGenerator SSOT
            outreach_drafts = [await build_lead_outreach_draft(lead, supabase_client=supabase) for lead in leads[:2]]
            outreach_section = "\n\n".join(outreach_drafts)

            # Terminal Delivery: Concise Radar Overview + Enriched Interactive Lead Cards
            try:
                from src.server.services.enrichment_service import EnrichmentService
                from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway
                from src.server.services.system.telegram_service import telegram_service

                top_lines = "\n".join(
                    f"• {lead['company_name']}（{lead.get('enrichment_score', 0)} 分｜{lead.get('location') or '雙北'}）"
                    for lead in leads[:3]
                )
                roi_line = build_daily_roi_summary(supabase, last_run_time, len(leads))
                telegram_report = (
                    f"🎯 【商業雷達總覽】{datetime.now(cst).strftime('%Y-%m-%d %H:%M')}\n"
                    f"📊 本期篩選出 {len(leads)} 家高意向潛客：\n"
                    f"{top_lines}\n"
                    f"👇 詳細背景與一鍵提案請見下方互動卡片（完整草稿已寫入 Sales Follow-up 工單）。"
                    f"{roi_line}"
                )
                await telegram_service.send_message(telegram_report, parse_mode="")
                logger.info("✅ Clockwork: Dispatched concise leads radar overview to Telegram.")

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

            # Auto-create Sales Follow-up Task in archon_tasks
            try:
                followup_title = f"[Sales Follow-up] Qualified Leads ({datetime.now(cst).strftime('%Y-%m-%d')})"
                followup_desc = (
                    f"## 本期高意向合格潛客名單\n\n{lead_summary}\n\n"
                    f"## 客製化破冰信草稿\n\n{outreach_section}\n\n"
                    f"**行動要求**：請業務團隊於 48 小時內依據上述草稿啟動聯繫並回填進展。"
                )
                f_success, f_res = await task_service.create_task(
                    project_id=project_id,
                    title=followup_title,
                    description=followup_desc,
                    assignee_id=AgentUUIDs.MARKET_BOT,
                )
                if f_success:
                    logger.info("✅ Clockwork: Created Sales Follow-up task in archon_tasks.")
                else:
                    logger.warning(f"Clockwork: Failed to create sales follow-up task: {f_res.get('error')}")
            except Exception as task_err:
                logger.warning(f"Clockwork: Failed to create sales follow-up task: {task_err}")
            return True
        else:
            logger.warning(f"Clockwork: Failed to create market report task: {tr.get('error') if isinstance(tr, dict) else tr}")
            return False
    except Exception as e:
        err_type = type(e).__name__
        logger.error("💥 Clockwork: Bob market report generation failed: %s", err_type)
        log_patrol_event(
            "bob_market_report",
            "error",
            f"Bob market report failed ({err_type})",
            details={"error_type": err_type},
            level="ERROR",
        )
        return False


async def check_and_resume_dag(scheduler: Any) -> None:
    """L2 模組化：檢查今日 leads 相關 DAG 的執行狀態，若遇當機則接力執行未完成的後游任務。"""
    from src.server.services.scheduler.utils import get_system_timezone

    tz = get_system_timezone()
    now_date = datetime.now(tz).date()

    alice_dt = await scheduler._get_last_run("alice_auto_fetch")
    bob_dt = await scheduler._get_last_run("bob_market_report")

    alice_date = alice_dt.astimezone(tz).date() if alice_dt else None
    bob_date = bob_dt.astimezone(tz).date() if bob_dt else None

    if alice_date == now_date and bob_date != now_date:
        logger.info("🔗 L2 DAG Catchup: Resuming 'bob_market_report'")
        scheduler._trigger_stateful_daily_event(scheduler._run_market_report, "bob_market_report")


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
