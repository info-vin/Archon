from datetime import datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast

from ..config.logfire_config import get_logger
from ..utils import get_supabase_client

logger = get_logger(__name__)


class LeadDTO(TypedDict):
    id: NotRequired[str]
    company_name: NotRequired[str | None]
    enrichment_status: NotRequired[str | None]
    identified_need: NotRequired[str | None]
    source_job_url: NotRequired[str | None]
    enrichment_score: NotRequired[int | None]
    contact_name: NotRequired[str | None]
    contact_email: NotRequired[str | None]
    company_website: NotRequired[str | None]
    location: NotRequired[str | None]
    salary: NotRequired[str | None]
    company_employees: NotRequired[str | None]
    industry: NotRequired[str | None]
    appear_date: NotRequired[str | None]
    last_enriched_at: NotRequired[str | None]


class EnrichmentService:
    """
    Service to handle real enrichment and pruning for leads.
    1. Fetches verified structured fields from 104 job detail API (never fabricates mock contacts/funding).
    2. Prunes stale leads that haven't been converted or enriched in time.
    """

    @staticmethod
    async def enrich_lead(lead_id: str) -> bool:
        """
        Attempts to enrich a single lead with verified 104 job detail data.
        Returns True if real enrichment data was retrieved and saved, False otherwise.
        """
        supabase = get_supabase_client()
        try:
            from ..repositories.base_repository import BaseRepository
            base_repo = BaseRepository(supabase)
            success, res_dict = base_repo.execute_query(
                supabase.table("leads").select("*").eq("id", lead_id),  # 合法
                error_context="Failed to fetch lead for enrichment",
            )
            if not success or not res_dict.get("data"):
                logger.warning(f"Enrichment: Lead not found | id={lead_id}")
                return False

            lead = cast(LeadDTO, res_dict["data"][0])
            if lead.get("enrichment_status") == "success":
                return True

            logger.info(f"Enrichment: Starting | id={lead_id} | company={lead.get('company_name')}")

            from ..schemas.settings import CrawlerJobConfig, EnrichmentConfig
            from ..services.crawling.helpers.lead_triage import compute_commute_adjusted_score
            from ..services.settings_service import SettingsService
            from ..services.shared_constants import LeadTrackEnum

            settings_service = SettingsService(supabase)
            raw_settings = settings_service.get_all_settings()
            try:
                config = EnrichmentConfig.model_validate(raw_settings)
                crawler_config = CrawlerJobConfig.model_validate(raw_settings)
            except Exception as e:
                logger.warning(f"Failed to parse EnrichmentConfig, using defaults: {e}")
                config = EnrichmentConfig()
                crawler_config = CrawlerJobConfig()

            source_job_url = lead.get("source_job_url")
            if not source_job_url:
                logger.info(f"Enrichment: Skipped (no source_job_url) | id={lead_id}")
                base_repo.execute_query(
                    supabase.table("leads")  # 合法
                    .update({
                        "enrichment_status": "no_source_data",
                        "last_enriched_at": datetime.now().isoformat(),
                    })
                    .eq("id", lead_id),
                    error_context="Failed to mark lead without source_job_url",
                )
                return False

            from .crawling.clients.job104_client import Job104Crawler

            payload = await Job104Crawler().fetch_job_detail_by_url(source_job_url)
            if not payload:
                logger.warning(f"Enrichment: No 104 detail payload retrieved | id={lead_id} | url={source_job_url}")
                base_repo.execute_query(
                    supabase.table("leads")  # 合法
                    .update({
                        "enrichment_status": "no_source_data",
                        "last_enriched_at": datetime.now().isoformat(),
                    })
                    .eq("id", lead_id),
                    error_context="Failed to mark lead enrichment no_source_data",
                )
                return False

            contact_name = payload.get("contact_name") or lead.get("contact_name")
            contact_email = lead.get("contact_email")
            company_website = payload.get("company_website") or lead.get("company_website")
            location = payload.get("location") or lead.get("location")
            salary = payload.get("salary") or lead.get("salary")
            company_employees = payload.get("company_employees") or lead.get("company_employees")
            industry = payload.get("industry") or lead.get("industry")
            appear_date = payload.get("appear_date") or lead.get("appear_date")

            score = config.scoring_base
            if contact_name or contact_email:
                score += config.scoring_vital_contact
            if source_job_url:
                score += config.scoring_has_job_url
            if company_website:
                score += config.scoring_has_website
            if salary:
                score += config.scoring_has_salary
            score = min(100, score)
            score = compute_commute_adjusted_score(
                raw_score=score,
                location=location,
                track=str(lead.get("track") or LeadTrackEnum.BOTH.value),
                config=crawler_config,
            )

            enrichment_data: dict[str, Any] = {
                "enrichment_status": "success",
                "enrichment_score": score,
                "last_enriched_at": datetime.now().isoformat(),
                "contact_name": contact_name,
                "company_website": company_website,
                "location": location,
                "salary": salary,
                "company_employees": company_employees,
                "industry": industry,
                "appear_date": appear_date,
            }

            base_repo.execute_query(
                supabase.table("leads").update(enrichment_data).eq("id", lead_id),  # 合法
                error_context="Failed to update lead enrichment data",
            )
            logger.info(f"Enrichment: Success | id={lead_id} | score={score}")
            return True

        except Exception as e:
            logger.error(f"Enrichment: Failed | id={lead_id} | error={str(e)}")
            from ..repositories.base_repository import BaseRepository
            base_repo = BaseRepository(supabase)
            base_repo.execute_query(
                supabase.table("leads").update({"enrichment_status": "failed"}).eq("id", lead_id),  # 合法
                error_context="Failed to set lead enrichment_status to failed",
            )
            return False

    @staticmethod
    async def prune_stale_leads() -> int:
        """
        Auto-archives leads that are > 3 days old and have low enrichment scores.
        Uses a single SQL-like batch update for performance.
        Returns count of pruned leads.
        """
        supabase = get_supabase_client()
        try:
            # 1. Determine threshold
            from ..services.settings_service import SettingsService
            threshold_minutes = SettingsService().get_setting("PRUNING_THRESHOLD_MINUTES")
            if threshold_minutes:
                try:
                    delta = timedelta(minutes=int(threshold_minutes))
                    logger.info(f"Pruning: Using configurable threshold: {threshold_minutes} minutes")
                except ValueError:
                    delta = timedelta(days=3)
            else:
                delta = timedelta(days=3)

            cutoff_time = (datetime.now() - delta).isoformat()

            # 2. Execute Batch Update (Equivalent to SQL UPDATE WHERE ...)
            # Criteria: Created < cutoff AND Score < 40 (GAP-011) AND Not already processed
            logger.info(f"Pruning: Executing batch archive for leads created before {cutoff_time} with score < 40")

            from ..repositories.base_repository import BaseRepository
            base_repo = BaseRepository(supabase)
            success, res_dict = base_repo.execute_query(
                supabase.table("leads") # 合法
                .update({"status": "archived", "auto_archived_reason": "stale_low_quality"})
                .lt("created_at", cutoff_time)
                .lt("enrichment_score", 40)
                .neq("status", "archived")
                .neq("status", "converted")
                .neq("status", "won")
                .neq("status", "lost"),
                error_context="Failed to prune stale leads"
            )

            pruned_count = len(res_dict.get("data", [])) if success and res_dict.get("data") else 0

            if pruned_count > 0:
                logger.info(f"Pruning: Successfully archived {pruned_count} stale leads.")

            return pruned_count

        except Exception as e:
            logger.error(f"Pruning failed | error={str(e)}")
            return 0
