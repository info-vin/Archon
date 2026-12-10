import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from ....repositories.base_repository import BaseRepository
from ...shared_constants import LeadStatusEnum
from .._helpers import LEAD_JOB_CATEGORIES, calc_duration_hours, parse_iso_datetime

logger = logging.getLogger(__name__)


class KnowledgeMetrics(BaseRepository):
    """Handles knowledge base growth and ROI tracking."""

    def __init__(self, supabase_client: Any = None) -> None:
        super().__init__(supabase_client)
        self.supabase = self.supabase_client

    async def get_knowledge_roi(self) -> dict[str, Any]:
        """Knowledge Graph ROI calculation (Phase 4.6.15)."""
        now = datetime.now(UTC)
        cutoff = (now - timedelta(days=60)).isoformat()
        try:
            success_s, sources_res = await self.execute_query_async(
                self.supabase.table("archon_sources")  # 合法
                .select("source_id, source_url, created_at")
                .gt("created_at", cutoff),
                "Get knowledge sources",
            )
            success_p, pages_res = await self.execute_query_async(
                self.supabase.table("archon_crawled_pages")  # 合法
                .select("source_id, created_at")
                .gt("created_at", cutoff),
                "Get knowledge pages",
            )

            sources = sources_res.get("data", []) if success_s else []
            pages = pages_res.get("data", []) if success_p else []

            parsed_sources = [(s, dt) for s in sources if (dt := parse_iso_datetime(s.get("created_at"))) is not None]
            parsed_pages = [(p, dt) for p in pages if (dt := parse_iso_datetime(p.get("created_at"))) is not None]

            trend_data = []
            for i in range(60, 0, -14):
                w_start, w_end = now - timedelta(days=i), now - timedelta(days=i - 14)
                w_sources = [s for s, dt in parsed_sources if w_start <= dt < w_end]
                w_pages = [p for p, dt in parsed_pages if w_start <= dt < w_end]
                trend_data.append(
                    {
                        "date": w_start.strftime("%m-%d"),
                        "conversion": round((len(w_pages) / len(w_sources)) * 100, 1) if w_sources else 0.0,
                        "scanned": len(w_sources),
                        "saved": len(w_pages),
                    }
                )

            return {
                "overall_conversion": round((len(pages) / len(sources)) * 100, 1) if sources else 0.0,
                "trend": trend_data,
                "timestamp": now.isoformat(),
            }
        except Exception as e:
            logger.error(f"KnowledgeMetrics: Knowledge ROI failed: {e}")
            return {"overall_conversion": 0.0, "trend": []}


class MarketingMetrics(BaseRepository):
    """Handles deep lead analysis and marketing ROI."""

    def __init__(self, supabase_client: Any = None) -> None:
        super().__init__(supabase_client)
        self.supabase: Any = self.supabase_client

    async def get_marketing_intelligence(
        self, user_id: str | None = None, days: int | None = None
    ) -> dict[str, Any]:
        """Marketing 2.0: Deep Lead Analysis & Funnel Conversion (with optional lookback days)."""
        try:
            from datetime import timedelta

            query = self.supabase.table("leads").select("*")  # 合法
            if user_id:
                query = query.or_(f"assigned_sales_id.eq.{user_id},assigned_sales_id.is.null")
            if days is not None and days > 0:
                since_iso = (datetime.now(UTC) - timedelta(days=days)).isoformat()
                query = query.gt("created_at", since_iso)
            success, res = await self.execute_query_async(query, "Get marketing intelligence leads")
            leads = res.get("data", []) if success else []

            funnel: dict[str, int] = {status.value: 0 for status in LeadStatusEnum}
            for lead in leads:
                s = lead.get("status", LeadStatusEnum.NEW.value)
                if s in funnel:
                    funnel[s] += 1

            categories = LEAD_JOB_CATEGORIES
            distribution: dict[str, int] = dict.fromkeys(categories, 0)
            distribution["Other"] = 0
            categories_upper = {cat: [k.upper() for k in keywords] for cat, keywords in categories.items()}

            for lead in leads:
                title = str(lead.get("job_title") or "").upper()
                found = False
                for cat, keywords_upper in categories_upper.items():
                    if any(k in title for k in keywords_upper):
                        distribution[cat] += 1
                        found = True
                        break
                if not found:
                    distribution["Other"] += 1

            velocity_sum = 0.0
            converted_count = 0
            for lead in leads:
                if lead.get("status") == LeadStatusEnum.CONVERTED.value:
                    if (hours := calc_duration_hours(lead.get("created_at"), lead.get("updated_at"))) is not None:
                        velocity_sum += hours
                        converted_count += 1

            avg_velocity = round(velocity_sum / converted_count, 1) if converted_count > 0 else 0.0

            qualified_cnt = funnel.get(LeadStatusEnum.QUALIFIED.value, 0)
            contacted_cnt = funnel.get(LeadStatusEnum.CONTACTED.value, 0)
            archived_cnt = funnel.get(LeadStatusEnum.ARCHIVED.value, 0)
            actionable_total = qualified_cnt + contacted_cnt + archived_cnt
            return {
                "total_leads": len(leads),
                "window_days": days,
                "funnel": funnel,
                "distribution": distribution,
                "metrics": {
                    "avg_conversion_hours": avg_velocity,
                    "high_value_percentage": round(
                        (distribution["AI/ML"] + distribution["Management"]) / len(leads) * 100, 1
                    )
                    if leads
                    else 0.0,
                    "qualified_to_contacted_pct": round(contacted_cnt / actionable_total * 100, 1)
                    if actionable_total > 0
                    else 0.0,
                    "archived_rate_pct": round(archived_cnt / len(leads) * 100, 1) if leads else 0.0,
                },
                "timestamp": datetime.now(UTC).isoformat(),
            }
        except Exception as e:
            logger.error(f"MarketingMetrics: Marketing intelligence failed: {e}")
            return {"error": str(e)}
