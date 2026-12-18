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
        from src.server.services.scheduler.utils import load_scheduler_config

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)
        threshold_days = max(1, load_scheduler_config(supabase).stale_lead_threshold_days)

        cutoff_date = (datetime.now(UTC) - timedelta(days=threshold_days)).isoformat()
        logger.info(f"🛡️ Sentinel: Scanning for leads updated before {cutoff_date} (threshold={threshold_days}d)")

        seven_days_ago = (datetime.now(UTC) - timedelta(days=7)).isoformat()

        # 1. Stale Leads with Proactive Intervention (Top 3 by score to prevent 429 quota exhaustion)
        suc_leads, res = repo.execute_query(
            supabase.table("leads")  # 合法
            .select("id, company_name, updated_at, enrichment_score")
            .lt("updated_at", cutoff_date)
            .not_.in_("status", ["won", "converted", "dormant", "archived"])  # 合法
            .order("enrichment_score", desc=True)
            .limit(3),
            "Fetch top stale leads",
        )
        stale_leads = res.get("data", []) if suc_leads else []
        if not stale_leads:
            logger.info("🛡️ Clockwork: No stale leads found.")
        else:
            log_payloads = []
            for lead in stale_leads:
                # Proactive Action: Mark as dormant to auto-clean Alice's workbench
                repo.execute_query(
                    supabase.table("leads").update({"status": "dormant"}).eq("id", lead["id"]),  # 合法
                    f"Mark lead {lead['id']} dormant",
                )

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

        # 2. Content Bottlenecks: Auto-Publish after 24h only when passing live BlogQualityConfig gate + cover image
        from src.server.schemas.blog_quality_settings import BlogQualityConfig
        from src.server.services.guardrail_service import GuardrailService
        from src.server.services.settings_service import load_settings_model

        blog_cfg = load_settings_model(BlogQualityConfig, supabase)
        twenty_four_hours_ago = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        suc_post, post_res = repo.execute_query(
            supabase.table("blog_posts")  # 合法
            .select("id, title, content, image_url, updated_at, ai_score")
            .eq("status", "review")
            .lt("updated_at", twenty_four_hours_ago),
            "Fetch bottleneck posts",
        )
        posts = post_res.get("data", []) if suc_post else []
        for post in posts:
            post_title = str(post.get("title") or "")
            post_content = str(post.get("content") or "")
            has_cover = bool(str(post.get("image_url") or "").strip())
            if post_content:
                score, gate_reasons = GuardrailService.score_b2b_article(post_title, post_content, config=blog_cfg)
            else:
                score = int(post.get("ai_score") or 0)
                gate_reasons = ["缺少文章正文內容"]
            if not has_cover:
                gate_reasons = [*gate_reasons, "缺少封面圖 image_url"]
            if score >= blog_cfg.blog_min_send_score and has_cover:
                # Auto-publish high-scoring content to unblock delivery using SSOT publish_date
                now_iso = datetime.now(UTC).isoformat()
                repo.execute_query(
                    supabase.table("blog_posts")
                    .update({"status": "published", "publish_date": now_iso, "ai_score": score})
                    .eq("id", post["id"]),  # 合法
                    f"Auto-publish post {post['id']}",
                )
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
                                "message": f"Content Bottleneck: '{post_title}' blocked from auto-publish (Score: {score}/{blog_cfg.blog_min_send_score})",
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
