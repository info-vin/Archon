from __future__ import annotations

import asyncio
import random
from typing import TYPE_CHECKING, Any, cast

from supabase import Client

if TYPE_CHECKING:
    from curl_cffi.requests import Session

from ..config.logfire_config import get_logger
from ..repositories.base_repository import BaseRepository
from ..schemas.settings import CrawlerJobConfig
from ..utils import get_supabase_client

# Import crawler client & evaluator
from .crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler, JobData
from .crawling.helpers.lead_batch_triage import (
    persist_items_or_raise,
    populate_qualified_needs,
    pre_filter_batch,
    triage_single_job,
)
from .crawling.helpers.lead_triage import (  # noqa: F401
    LeadDataDTO,
    apply_ab_quota,
    build_lead_dto,
    build_triage_rejection_log,
)
from .crawling.lead_evaluator import check_pre_llm_hard_filters, classify_dual_track  # noqa: F401
from .lead_receipt_audit import (
    build_failure_receipt,
    init_receipt_item_record,
    set_receipt_item_state,
)
from .token_usage_service import ReceiptUsageTracker, receipt_usage_scope

logger = get_logger(__name__)


class LeadLookupError(RuntimeError):
    """Existing lead URLs could not be verified."""


class LeadPersistError(RuntimeError):
    """Bulk insert leads failed or returned mismatched count."""

    def __init__(self, message: str, *, failure_receipt: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.failure_receipt = failure_receipt


class LeadTriageError(RuntimeError):
    """Technical failure during lead embedding or LLM triage (must not be treated as business rejection)."""

    def __init__(self, message: str, *, failure_receipt: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.failure_receipt = failure_receipt


class JobBoardService(BaseRepository):
    """
    Service to interact with external job boards.
    Delegates actual HTTP crawling to Job104Crawler.
    """



    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client or get_supabase_client())
        self.supabase = self.supabase_client
        from ..utils.rate_limiter import RateLimitConfig, RateLimiter
        self.rate_limiter = RateLimiter(RateLimitConfig())
        self.crawler = Job104Crawler(skip_urls_fn=self._fetch_existing_urls)
        from .crawling.lead_evaluator import LeadEvaluator
        self.evaluator = LeadEvaluator(self.rate_limiter)

    def _fetch_existing_urls(self, job_urls: list[str]) -> set[str]:
        """Bulk-check leads.source_job_url to avoid redundant detail fetches and LLM evaluations."""
        if not job_urls:
            return set()
        query = self.supabase.table("leads").select("source_job_url").in_("source_job_url", job_urls)  # 合法
        success, result = self.execute_query(query, "Fetch existing leads urls")
        rows = result.get("data") if success and isinstance(result, dict) else None
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or row.get("source_job_url") not in job_urls for row in rows
        ):
            raise LeadLookupError("Lead URL lookup failed or returned invalid rows")
        return {row["source_job_url"] for row in rows}

    def _fetch_excluded_companies(self, company_names: list[str], reasons_csv: str) -> set[str]:
        """Bulk-check previously negative-archived companies so they are not re-suggested to David."""
        names = [c.strip() for c in company_names if c and c.strip()]
        reasons = {r.strip().lower() for r in (reasons_csv or "").split(",") if r.strip()}
        if not names or not reasons:
            return set()
        query = (
            self.supabase.table("leads")
            .select("company_name,auto_archived_reason")
            .eq("status", "archived")
            .in_("company_name", names)
        )  # 合法
        success, result = self.execute_query(query, "Fetch archived negative-memory companies")
        rows = result.get("data") if success and isinstance(result, dict) else None
        if isinstance(rows, list):
            return {
                str(row["company_name"]).strip().lower()
                for row in rows
                if isinstance(row, dict)
                and row.get("company_name")
                and str(row.get("auto_archived_reason") or "").strip().lower() in reasons
            }
        return set()

    def _get_crawler_config(self) -> CrawlerJobConfig:
        from ..services.settings_service import load_settings_model

        return load_settings_model(CrawlerJobConfig, self.supabase)

    def _log_archon(self, source: str, level: str, message: str) -> None:
        try:
            query = self.supabase.table("archon_logs").insert({"source": source, "level": level, "message": message})
            self.execute_query(query, error_context="Write to archon_logs")
        except Exception as e:
            logger.error(f"Failed to write to archon_logs: {e}")

    async def search_jobs(
        self,
        keyword: str,
        limit: int = 8,
        client: Session | None = None,
        page: int = 1,
        area_codes: str | None = None,
    ) -> list[JobData]:
        # Delegate search to crawler
        jobs = await self.crawler.search_jobs(keyword, limit, client, page=page, area_codes=area_codes)
        for job in jobs:
            job.keyword = keyword
        return jobs

    async def auto_fetch_daily_leads(self) -> int:
        logger.info("Starting daily lead auto-fetch...")
        total_new_leads = 0

        config = self._get_crawler_config()
        keywords = [k.strip() for k in config.crawler_job_keywords.split(",")]
        limit = config.crawler_job_limit
        max_pages = getattr(config, "crawler_max_pages", 3)
        area_codes = getattr(config, "crawler_104_area_codes", None)
        if isinstance(area_codes, str):
            self.crawler.area_codes = area_codes

        session = self.crawler.create_session()
        try:
            blocked = False
            for keyword in keywords:
                keyword_new_leads = 0
                for page in range(1, max_pages + 1):
                    logger.info(f"Crawling page {page} for keyword '{keyword}'...")
                    try:
                        jobs = await self.search_jobs(keyword, limit=limit, client=session, page=page)
                        if jobs:
                            new_leads = await self.identify_leads_and_save(jobs)
                            keyword_new_leads += new_leads
                            total_new_leads += new_leads
                    except CrawlerBlockedException as e:
                        logger.error(f"Crawler blocked by WAF for '{keyword}': {e}")
                        self._log_archon(
                            source="job_board_service",
                            level="ALERT",
                            message=f"104 Crawler Blocked by WAF: {e}"
                        )
                        blocked = True
                        break  # Stop crawling other keywords if blocked
                    except Exception as e:
                        logger.error(f"Error auto-fetching for '{keyword}' on page {page}: {e}")

                    await asyncio.sleep(random.uniform(config.crawler_waf_delay_min, config.crawler_waf_delay_max))

                    if keyword_new_leads > 0:
                        logger.info(f"Successfully fetched {keyword_new_leads} new leads for '{keyword}'. Moving to next keyword.")
                        break
                    else:
                        logger.info(f"0 leads fetched for '{keyword}' after page {page}. Falling back to next page...")

                if blocked:
                    break
        finally:
            session.close()

        return total_new_leads

    @staticmethod
    def _apply_ab_quota(candidates: list[tuple[JobData, LeadDataDTO, str]]) -> list[tuple[JobData, LeadDataDTO, str]]:
        return apply_ab_quota(candidates)

    async def identify_leads_and_save(
        self,
        jobs: list[JobData],
        *,
        run_id: str | None = None,
        batch_id: str | None = None,
    ) -> int:
        from .stats import StatsService

        stats_service = StatsService()
        usage_tracker = ReceiptUsageTracker()
        item_records = [
            init_receipt_item_record(run_id=run_id, batch_id=batch_id, item_index=idx, job=job)
            for idx, job in enumerate(jobs)
        ]

        existing_urls = self._fetch_existing_urls([job.url for job in jobs if job.url])
        crawler_cfg = self._get_crawler_config()
        excluded_companies = self._fetch_excluded_companies(
            [job.company for job in jobs if job.company],
            crawler_cfg.david_negative_archive_reasons,
        )
        pre_filtered_jobs, rejected_logs = pre_filter_batch(
            jobs, existing_urls, crawler_cfg, excluded_companies, item_records
        )

        with receipt_usage_scope(run_id=run_id, batch_id=batch_id, item_index=None, tracker=usage_tracker):
            baseline_embedding = await self.evaluator.get_hyde_baseline_embedding() if pre_filtered_jobs else None
        if pre_filtered_jobs and not baseline_embedding:
            if rejected_logs:
                self.execute_query(self.supabase.table("archon_logs").insert(rejected_logs), "Bulk insert rejected lead triage logs")  # 合法
            for idx, _ in pre_filtered_jobs:
                set_receipt_item_state(
                    item_records[idx],
                    item_status="failed",
                    decision="technical_failure",
                    stage="layer1_baseline_embedding",
                    error_code="baseline_embedding_unavailable",
                    has_unknown_side_effect=True,
                )
            items_ok = self._persist_items_or_raise(run_id, batch_id, item_records, usage_tracker, best_effort_on_error=True)
            raise LeadTriageError(
                "HyDE baseline embedding unavailable",
                failure_receipt=build_failure_receipt(
                    received=len(jobs),
                    item_records=item_records,
                    usage_tracker=usage_tracker,
                    default_error_code="baseline_embedding_unavailable",
                    force_unknown_side_effect=not items_ok,
                ),
            )

        tech_errors: list[Exception] = []
        candidates_with_idx: list[tuple[int, JobData, LeadDataDTO, str]] = []
        if pre_filtered_jobs:
            assert baseline_embedding is not None

            async def _run_item(idx: int, job: JobData) -> tuple[int, LeadDataDTO, str] | None:
                with receipt_usage_scope(run_id=run_id, batch_id=batch_id, item_index=idx, tracker=usage_tracker):
                    return await triage_single_job(
                        idx,
                        job,
                        evaluator=self.evaluator,
                        baseline_embedding=baseline_embedding,
                        crawler_cfg=crawler_cfg,
                        excluded_companies=excluded_companies,
                        item_record=item_records[idx],
                        rejected_logs=rejected_logs,
                        tech_errors=tech_errors,
                        triage_error_cls=LeadTriageError,
                    )

            results = await asyncio.gather(*[_run_item(idx, job) for idx, job in pre_filtered_jobs])
            for (_, job), res_item in zip(pre_filtered_jobs, results, strict=False):
                if res_item:
                    candidates_with_idx.append((res_item[0], job, res_item[1], res_item[2]))

        if rejected_logs:
            self.execute_query(self.supabase.table("archon_logs").insert(rejected_logs), "Bulk insert rejected lead triage logs")  # 合法

        idx_by_dto = {id(lead_data): idx for idx, _, lead_data, _ in candidates_with_idx}
        final_candidates = self._apply_ab_quota([(j, d, c) for _, j, d, c in candidates_with_idx])
        await populate_qualified_needs(self.evaluator, final_candidates, idx_by_dto, run_id, batch_id, usage_tracker)

        leads_to_insert = [lead_data for _, lead_data, _ in final_candidates]
        jobs_to_insert = [job for job, _, _ in final_candidates]
        indices_to_insert = [idx_by_dto[id(lead_data)] for _, lead_data, _ in final_candidates]

        new_leads_count = 0
        if leads_to_insert:
            new_leads_count = await self._persist_leads_batch(
                leads_to_insert,
                jobs_to_insert,
                indices_to_insert,
                item_records,
                len(jobs),
                run_id,
                batch_id,
                usage_tracker,
                stats_service,
            )

        items_ok = self._persist_items_or_raise(
            run_id, batch_id, item_records, usage_tracker, best_effort_on_error=bool(tech_errors)
        )
        if tech_errors:
            raise LeadTriageError(
                f"{len(tech_errors)} job(s) failed technical triage: {type(tech_errors[0]).__name__}",
                failure_receipt=build_failure_receipt(
                    received=len(jobs),
                    item_records=item_records,
                    usage_tracker=usage_tracker,
                    force_unknown_side_effect=not items_ok,
                ),
            )
        return new_leads_count

    def _persist_items_or_raise(
        self, run_id: str | None, batch_id: str | None, item_records: list[dict[str, Any]], usage_tracker: ReceiptUsageTracker, *, best_effort_on_error: bool
    ) -> bool:
        return persist_items_or_raise(
            self.supabase, run_id, batch_id, item_records, usage_tracker,
            persist_error_cls=LeadPersistError, best_effort_on_error=best_effort_on_error,
        )

    async def _persist_leads_batch(
        self,
        leads_to_insert: list[LeadDataDTO],
        jobs_to_insert: list[JobData],
        indices_to_insert: list[int],
        item_records: list[dict[str, Any]],
        received_count: int,
        run_id: str | None,
        batch_id: str | None,
        usage_tracker: ReceiptUsageTracker,
        stats_service: Any,
    ) -> int:
        success, result = self.execute_query(self.supabase.table("leads").insert(leads_to_insert), "Bulk insert leads")  # 合法
        raw_data = result.get("data") if isinstance(result, dict) else None
        if not success or not isinstance(raw_data, list) or not all(isinstance(row, dict) for row in raw_data) or len(raw_data) != len(leads_to_insert):
            got_len = len(raw_data) if isinstance(raw_data, list) else type(raw_data).__name__
            for idx in indices_to_insert:
                set_receipt_item_state(
                    item_records[idx], item_status="failed", decision="persist_error",
                    stage="persist_leads", error_code="lead_persist_error", has_unknown_side_effect=True,
                )
            self._persist_items_or_raise(run_id, batch_id, item_records, usage_tracker, best_effort_on_error=True)
            raise LeadPersistError(
                f"Bulk insert leads failed or count mismatch: expected {len(leads_to_insert)}, got {got_len}",
                failure_receipt=build_failure_receipt(
                    received=received_count, item_records=item_records,
                    usage_tracker=usage_tracker, default_error_code="lead_persist_error",
                ),
            )

        for pos, idx in enumerate(indices_to_insert):
            raw_lead_id = raw_data[pos].get("id")
            set_receipt_item_state(
                item_records[idx], item_status="saved", decision=leads_to_insert[pos]["status"],
                stage="persist_leads", lead_id=str(raw_lead_id) if raw_lead_id else None,
            )

        from ..services.agent_registry import get_agent_config

        agent_name = cast(dict[str, Any], get_agent_config("market-bot") or {}).get("name", "Archon MarketBot")
        tasks = [
            stats_service.add_agent_action_log(
                agent_name=agent_name, xp_change=10, message=f"Identified new lead: {jobs_to_insert[pos].company}",
                details={"company": jobs_to_insert[pos].company},
                content=inserted_lead.get("identified_need", jobs_to_insert[pos].identified_need),
            )
            for pos, inserted_lead in enumerate(raw_data)
        ]
        if tasks:
            await asyncio.gather(*tasks)
        return len(raw_data)
