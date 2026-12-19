"""
Sentinel Patrol Jobs for Scheduler (Phase 5.9.6 Refactor)
Handles Token Usage Analysis (Cost Sentinel), Business Bottlenecks, and API limits.
"""

from datetime import UTC, datetime, timedelta

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import BudgetConfig
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


async def analyze_token_usage() -> bool:
    """Token Usage Analysis & Proactive Alerting (Phase 6.1: Cost Sentinel)"""
    logger.info("🤖 Clockwork: Starting Token Usage Analysis & Cost Sentinel...")
    try:
        from src.server.services.system.telegram_service import telegram_service
        supabase = get_supabase_client()
        one_day_ago = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        seven_days_ago = (datetime.now(UTC) - timedelta(days=7)).isoformat()

        # 1. Daily Analysis
        from src.server.repositories.base_repository import BaseRepository
        repo = BaseRepository(supabase)
        success_daily, res_daily = repo.execute_query(
            supabase.table("token_usage") # 合法
            .select("input_tokens, output_tokens, cost_usd")
            .gt("created_at", one_day_ago),
            "Fetch daily tokens"
        )
        data_daily = res_daily.get("data", []) if success_daily else []
        total_tokens = sum((row.get("input_tokens", 0) + row.get("output_tokens", 0)) for row in data_daily)
        total_cost = sum(float(row.get("cost_usd", 0)) for row in data_daily)
        logger.info(f"📊 Daily Token Analysis: {total_tokens} physical tokens, ${total_cost:.4f} USD.")

        # 2. Phase 6.1 Cost Sentinel (7-day check)
        success_weekly, res_weekly = repo.execute_query(
            supabase.table("token_usage") # 合法
            .select("cost_usd")
            .gt("created_at", seven_days_ago),
            "Fetch weekly tokens"
        )
        data_weekly = res_weekly.get("data", []) if success_weekly else []
        weekly_cost = sum(float(row.get("cost_usd", 0)) for row in data_weekly)

        from src.server.services.settings_service import SettingsService
        settings = SettingsService(supabase)
        raw_settings = settings.get_all_settings()
        try:
            config = BudgetConfig.model_validate(raw_settings)
        except Exception as e:
            logger.warning(f"Failed to parse BudgetConfig, falling back to defaults: {e}")
            config = BudgetConfig()

        cost_threshold = config.weekly_budget_threshold

        if weekly_cost > cost_threshold:
            msg = f"[CRITICAL] Weekly Budget Exceeded: ${weekly_cost:.4f} USD (Threshold: ${cost_threshold:.2f} USD)"
            logger.error(f"💰 Sentinel: {msg}")
            await telegram_service.send_message(msg)
            from src.server.services.report_enrichment_service import report_enrichment_service

            await report_enrichment_service.trigger_emergency_voice_alert(msg)

            repo.execute_query(
                supabase.table("archon_logs").insert( # 合法
                    {
                        "source": "sentinel-cost",
                        "level": "ALERT",
                        "message": msg,
                        "details": {"weekly_cost": weekly_cost, "threshold": cost_threshold},
                    }
                ),
                "Log budget exceeded"
            )

        total_input = sum(row.get("input_tokens", 0) for row in data_daily)
        total_output = sum(row.get("output_tokens", 0) for row in data_daily)
        total_tokens = total_input + total_output

        repo.execute_query(
            supabase.table("archon_logs").insert( # 合法
                {
                    "source": "clockwork-scheduler",
                    "level": "INFO",
                    "message": f"Daily Token Analysis: {total_tokens} physical tokens",
                    "details": {
                        "type": "token_analysis",
                        "period": "24h",
                        "input_tokens": total_input,
                        "output_tokens": total_output,
                        "total_tokens": total_tokens,
                        "total_cost": total_cost,
                        "weekly_cost": weekly_cost,
                        "request_count": len(data_daily),
                    },
                }
            ),
            "Log daily analysis"
        )
        return True
    except Exception as e:
        logger.error(f"💥 Clockwork: Token Analysis Failed: {e}")
        return False


async def run_business_sentinel() -> bool:
    """Scans leads for staleness with Proactive State Intervention (Restored Phase 4.6.46)."""
    logger.info("🛡️ Clockwork: Starting Business Sentinel...")
    try:
        from src.server.repositories.base_repository import BaseRepository

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)
        from src.server.services.marketing.blog_lifecycle_service import BlogLifecycleService
        from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
        from src.server.services.shared_constants import BlogStatusEnum

        lead_lifecycle = LeadLifecycleService(supabase)
        blog_lifecycle = BlogLifecycleService(supabase)
        threshold_days, stale_leads = lead_lifecycle.fetch_stale_leads(limit=3)
        logger.info(f"🛡️ Sentinel: Scanning stale leads (threshold={threshold_days}d, matched={len(stale_leads)})")

        seven_days_ago = (datetime.now(UTC) - timedelta(days=7)).isoformat()

        # 1. Stale Leads with Proactive Intervention (Top 3 by score to prevent 429 quota exhaustion)
        if not stale_leads:
            logger.info("🛡️ Clockwork: No stale leads found.")
        else:
            log_payloads = []
            dormant_companies: list[str] = []
            for lead in stale_leads:
                # Proactive Action: Transition to dormant via LeadLifecycleService SSOT
                lead_lifecycle.mark_dormant(str(lead["id"]), reason=f"stale_{threshold_days}d_auto_dormant")
                dormant_companies.append(f"{lead['company_name']}（{lead.get('enrichment_score', 0)} 分）")

                # Anti-spam: Check if already alerted
                suc_ext, existing = repo.execute_query(
                    supabase.table("archon_logs")  # 合法
                    .select("id")
                    .eq("source", "sentinel")
                    .eq("level", "ALERT")
                    .gt("created_at", seven_days_ago)
                    .filter("details->>lead_id", "eq", str(lead["id"])),
                    "Check existing alert",
                )
                if suc_ext and existing.get("data"):
                    continue

                log_payloads.append(
                    {
                        "source": "sentinel",
                        "level": "ALERT",
                        "message": f"Stale Lead Auto-Dormant: {lead['company_name']} (Score: {lead.get('enrichment_score', 0)})",
                        "details": {
                            "type": "stale_lead",
                            "category": "business",
                            "lead_id": lead["id"],
                            "company": lead["company_name"],
                            "score": lead.get("enrichment_score", 0),
                            "action": "status_changed_to_dormant",
                        },
                    }
                )
                logger.info(f"🛡️ Sentinel: Prepared proactive alert for {lead['company_name']}")

            if log_payloads:
                repo.execute_query(
                    supabase.table("archon_logs").insert(log_payloads),  # 合法
                    "Insert log payloads",
                )
                try:
                    import html as _html

                    from src.server.services.system.telegram_service import telegram_service

                    lines = "\n".join(f"• {_html.escape(c)}" for c in dormant_companies)
                    await telegram_service.send_message(
                        f"🛡️ <b>Sentinel 滯留潛客升級（&gt; {threshold_days} 天未推進）</b>\n"
                        f"已轉為 <code>dormant</code> 避免靜默遺漏：\n{lines}",
                        parse_mode="HTML",
                    )
                except Exception as tg_err:
                    logger.debug(f"🛡️ Sentinel: Telegram stale-lead alert skipped: {tg_err}")

        # 2. Content Bottlenecks: Auto-Publish after 24h only when passing live BlogLifecycleService gate
        twenty_four_hours_ago = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        suc_post, post_res = repo.execute_query(
            supabase.table("blog_posts")  # 合法
            .select("id, title, content, image_url, updated_at, ai_score")
            .eq("status", BlogStatusEnum.REVIEW.value)
            .lt("updated_at", twenty_four_hours_ago),
            "Fetch bottleneck posts",
        )
        posts = post_res.get("data", []) if suc_post else []
        for post in posts:
            post_title = str(post.get("title") or "")
            post_content = str(post.get("content") or "")
            passed, score, gate_reasons, min_score = blog_lifecycle.evaluate_publish_gate(
                title=post_title,
                content=post_content,
                image_url=post.get("image_url"),
                fallback_score=int(post.get("ai_score") or 0),
            )
            if passed:
                pub_ok, _ = blog_lifecycle.approve_and_publish(str(post["id"]), score=score)
                if pub_ok:
                    from ...marketing.blog_lifecycle_service import schedule_verified_case_archive

                    schedule_verified_case_archive(supabase, str(post["id"]), post, score=score)
                repo.execute_query(
                    supabase.table("archon_logs").insert(
                        {
                            "source": "sentinel",
                            "level": "INFO",
                            "message": f"Content Auto-Published: '{post_title}' (AI Score: {score})",
                            "details": {"post_id": post["id"], "ai_score": score},
                        }
                    ),
                    "Log auto-publish",
                )
                logger.info(f"🛡️ Sentinel: Auto-published '{post_title}' (Score: {score})")
            else:
                # Keep alert for genuine review issues (below SSOT threshold or missing cover)
                suc_ext_p, existing_p = repo.execute_query(
                    supabase.table("archon_logs")  # 合法
                    .select("id")
                    .eq("source", "sentinel")
                    .eq("level", "ALERT")
                    .gt("created_at", seven_days_ago)
                    .filter("details->>post_id", "eq", str(post["id"])),
                    "Check existing post alert",
                )
                if not (suc_ext_p and existing_p.get("data")):
                    repo.execute_query(
                        supabase.table("archon_logs").insert(
                            {
                                "source": "sentinel",
                                "level": "ALERT",
                                "message": f"Content Bottleneck: '{post_title}' blocked from auto-publish (Score: {score}/{min_score})",
                                "details": {
                                    "type": "content_bottleneck",
                                    "category": "business",
                                    "post_id": post["id"],
                                    "title": post_title,
                                    "ai_score": score,
                                    "reasons": gate_reasons,
                                },
                            }
                        ),
                        "Insert bottleneck log",
                    )
        return True
    except Exception as e:
        logger.error(f"💥 Clockwork: Business Sentinel Failed: {e}", exc_info=True)
        return False
