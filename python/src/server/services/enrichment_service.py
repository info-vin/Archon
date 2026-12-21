from datetime import datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast

from ..config.logfire_config import get_logger
from ..utils import get_supabase_client
from .contact_verifier import (
    fetch_and_verify_website,
    lookup_contact_via_grounding,
    normalize_website_candidate,
    verify_contact_fields_against_page,
)

logger = get_logger(__name__)

ENRICHMENT_DONE_STATUSES = ("success", "completed")
__all__ = [
    "ENRICHMENT_DONE_STATUSES",
    "EnrichmentService",
    "LeadDTO",
    "normalize_website_candidate",
    "verify_contact_fields_against_page",
]


class LeadDTO(TypedDict):
    id: NotRequired[str]
    company_name: NotRequired[str | None]
    enrichment_status: NotRequired[str | None]
    identified_need: NotRequired[str | None]
    source_job_url: NotRequired[str | None]
    enrichment_score: NotRequired[int | None]
    contact_name: NotRequired[str | None]
    contact_email: NotRequired[str | None]
    contact_phone: NotRequired[str | None]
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
            if (
                lead.get("enrichment_status") in ENRICHMENT_DONE_STATUSES
                and lead.get("industry")
                and lead.get("company_website")
            ):
                return True

            logger.info(f"Enrichment: Starting | id={lead_id} | company={lead.get('company_name')}")

            from ..schemas.settings import CrawlerJobConfig
            from ..services.settings_service import SettingsService

            settings_service = SettingsService(supabase)
            raw_settings = settings_service.get_all_settings()
            try:
                crawler_config = CrawlerJobConfig.model_validate(raw_settings)
            except Exception as e:
                logger.warning(f"Failed to parse CrawlerJobConfig, using defaults: {e}")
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

            from .marketing.sales_pitch import is_official_company_website

            contact_name = payload.get("contact_name") or lead.get("contact_name")
            raw_website = payload.get("company_website") or lead.get("company_website")
            company_website = raw_website if is_official_company_website(raw_website, crawler_config) else None
            location = payload.get("location") or lead.get("location")
            salary = payload.get("salary") or lead.get("salary")
            company_employees = payload.get("company_employees") or lead.get("company_employees")
            industry = payload.get("industry") or lead.get("industry")
            appear_date = payload.get("appear_date") or lead.get("appear_date")

            # Preserve existing enrichment_score (do not overwrite with constant-75 completeness formula, AUC=0.500).
            enrichment_data: dict[str, Any] = {
                "enrichment_status": "completed",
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
            logger.info(f"Enrichment: Success | id={lead_id} | website_verified={bool(company_website)}")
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

    @staticmethod
    async def verify_and_enrich_contact(
        lead_id: str,
        *,
        supabase_client: Any = None,
    ) -> dict[str, str | None]:
        """Resolve verified official website and public phone/email for a qualified lead (fail-closed)."""
        from ..repositories.base_repository import BaseRepository
        from ..schemas.settings import CrawlerJobConfig
        from ..services.settings_service import SettingsService
        from .marketing.sales_pitch import is_official_company_website, resolve_official_website

        supabase = supabase_client or get_supabase_client()
        base_repo = BaseRepository(supabase)
        ok, res = base_repo.execute_query(
            supabase.table("leads").select("*").eq("id", lead_id).limit(1),  # 合法
            error_context="Fetch lead for contact verification",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        if not rows:
            return {"company_website": None, "contact_phone": None, "contact_email": None}

        lead = cast(LeadDTO, rows[0])
        crawler_cfg = CrawlerJobConfig.model_validate(SettingsService(supabase).get_all_settings())
        company = str(lead.get("company_name") or "").strip()
        location = str(lead.get("location") or "").strip()
        existing_site = lead.get("company_website")
        existing_phone = lead.get("contact_phone")
        existing_email = lead.get("contact_email")

        # Skip redundant HTTP/LLM calls when official website + phone + email are already verified.
        if (
            is_official_company_website(existing_site, crawler_cfg)
            and existing_phone
            and existing_email
        ):
            return {
                "company_website": existing_site,
                "contact_phone": existing_phone,
                "contact_email": existing_email,
            }

        candidate_site: str | None = (
            existing_site if is_official_company_website(existing_site, crawler_cfg) else None
        )
        if not candidate_site and company:
            candidate_site = await resolve_official_website(company, existing_site, crawler_cfg)

        candidate_phone: str | None = None
        candidate_email: str | None = None
        if not candidate_site or not existing_phone or not existing_email:
            g_site, candidate_phone, candidate_email = await lookup_contact_via_grounding(company, location)
            candidate_site = candidate_site or g_site

        final_site, verified_phone, verified_email = await fetch_and_verify_website(
            candidate_site, crawler_cfg, candidate_phone, candidate_email
        )
        updates: dict[str, Any] = {
            k: v
            for k, v in (
                ("company_website", final_site),
                ("contact_phone", verified_phone),
                ("contact_email", verified_email),
            )
            if v
        }
        if updates:
            base_repo.execute_query(
                supabase.table("leads").update(updates).eq("id", lead_id),  # 合法
                error_context="Persist verified official website/contact",
            )
        return {
            "company_website": final_site,
            "contact_phone": verified_phone,
            "contact_email": verified_email,
        }
