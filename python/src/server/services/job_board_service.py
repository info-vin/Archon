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
from .crawling.helpers.lead_triage import LeadDataDTO, apply_ab_quota, build_lead_dto, build_triage_rejection_log
from .crawling.lead_evaluator import check_pre_llm_hard_filters, classify_dual_track
from .shared_constants import LeadStatusEnum, LeadTrackEnum

logger = get_logger(__name__)


class LeadLookupError(RuntimeError):
    """Existing lead URLs could not be verified."""


class LeadPersistError(RuntimeError):
    """Bulk insert leads failed or returned mismatched count."""


class LeadTriageError(RuntimeError):
    """Technical failure during lead embedding or LLM triage (must not be treated as business rejection)."""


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

    async def identify_leads_and_save(self, jobs: list[JobData]) -> int:
        new_leads_count = 0
        from .stats import StatsService

        stats_service = StatsService()

        leads_to_insert: list[LeadDataDTO] = []
        jobs_to_insert: list[JobData] = []
        rejected_logs: list[dict[str, Any]] = []

        # FIX N+1 SELECT: Bulk query existing URLs & negative-memory archived companies
        job_urls = [job.url for job in jobs if job.url]
        existing_urls = self._fetch_existing_urls(job_urls)
        crawler_cfg = self._get_crawler_config()
        excluded_companies = self._fetch_excluded_companies(
            [job.company for job in jobs if job.company],
            crawler_cfg.david_negative_archive_reasons,
        )

        new_jobs = [job for job in jobs if job.url not in existing_urls]
        pre_filtered_jobs: list[JobData] = []
        for job in new_jobs:
            pre_ok, pre_reason = check_pre_llm_hard_filters(
                job,
                config=crawler_cfg,
                excluded_companies=excluded_companies,
            )
            if not pre_ok:
                rejected_logs.append(
                    build_triage_rejection_log(
                        stage="layer1_5_hard_filter",
                        message_tag=f"layer1_5_hard_filter:{pre_reason}",
                        job=job,
                        location=job.location,
                        salary=job.salary,
                        reason=pre_reason,
                    )
                )
            else:
                pre_filtered_jobs.append(job)

        baseline_embedding = await self.evaluator.get_hyde_baseline_embedding() if pre_filtered_jobs else None
        if pre_filtered_jobs and not baseline_embedding:
            raise LeadTriageError("HyDE baseline embedding unavailable")

        tech_errors: list[Exception] = []

        async def _process_single_job(job: JobData) -> tuple[LeadDataDTO, str] | None:
            try:
                config = crawler_cfg

                from ..services.embeddings.embedding_service import create_embedding
                desc = job.description_full or job.description or ""
                job_text = f"{job.title} {desc[:1500]}"
                job_embedding = await create_embedding(job_text)

                if not job_embedding:
                    raise LeadTriageError(f"Empty embedding returned for {job.company}")

                assert baseline_embedding is not None
                sim = self.evaluator.cosine_similarity(baseline_embedding, job_embedding)
                threshold = config.lead_gen_similarity_threshold

                # Layer 1: Fast Fail on Vector Similarity (G1 structured rejection log)
                if sim < threshold:
                    rejected_logs.append(
                        build_triage_rejection_log(
                            stage="layer1_similarity",
                            job=job,
                            similarity=round(sim, 4),
                            threshold=threshold,
                            category="X",
                            confidence=0.0,
                            reason=f"Similarity {sim:.3f} < {threshold}",
                        )
                    )
                    return None

                # Layer 2: Structured LLM Classification A/B/C/X + non-compensatory veto
                judge_result = await self.evaluator.evaluate_lead_structured(job)
                if judge_result.is_technical_failure:
                    raise LeadTriageError(f"LLM judge technical failure for {job.company}")
                veto_reason = judge_result.effective_veto_reason
                if judge_result.category == "X" or veto_reason is not None:
                    tag_suffix = veto_reason or judge_result.category
                    rejected_logs.append(
                        build_triage_rejection_log(
                            stage="layer2_llm_judge",
                            message_tag=f"layer2_llm_judge:{tag_suffix}",
                            job=job,
                            similarity=round(sim, 4),
                            category=judge_result.category,
                            confidence=judge_result.confidence,
                            reason=f"{veto_reason} | {judge_result.reason}" if veto_reason else judge_result.reason,
                        )
                    )
                    return None

                # Dual-track classification (David job search vs Alice B2B consulting)
                track = classify_dual_track(
                    job,
                    judge_result.category,
                    config=config,
                    judge_reason=judge_result.reason,
                    excluded_companies=excluded_companies,
                )
                if track == LeadTrackEnum.REJECTED.value:
                    rejected_logs.append(
                        build_triage_rejection_log(
                            stage="layer2_dual_track_filter",
                            job=job,
                            location=job.location,
                            salary=job.salary,
                            category=judge_result.category,
                            reason=judge_result.reason or "Excluded by dual-track filter (intern/hourly or ineligible)",
                        )
                    )
                    return None

                # Defer expensive infer_need LLM call until after score & A:B quota select qualified leads
                fallback_need = (job.identified_need or judge_result.reason or f"{job.company} - {job.title}").strip()
                lead_dto = build_lead_dto(
                    job=job,
                    identified_need=fallback_need,
                    confidence=judge_result.confidence,
                    similarity=sim,
                    track=track,
                    config=config,
                )
                return lead_dto, judge_result.category
            except Exception as e:
                logger.error(f"Failed to process lead data: {e}")
                tech_errors.append(e)
                return None

        # PERFORMANCE: Replaced sequential await self._infer_need(job) with asyncio.gather
        import asyncio
        candidates: list[tuple[JobData, LeadDataDTO, str]] = []
        if pre_filtered_jobs:
            results = await asyncio.gather(*[_process_single_job(job) for job in pre_filtered_jobs])
            for job, res_item in zip(pre_filtered_jobs, results, strict=False):
                if res_item:
                    lead_data, category = res_item
                    candidates.append((job, lead_data, category))

        # G1: Bulk insert structured rejection logs (no per-item insert in loop)
        if rejected_logs:
            self.execute_query(
                self.supabase.table("archon_logs").insert(rejected_logs),  # 合法
                "Bulk insert rejected lead triage logs",
            )

        # Apply A:B = 60:40 quota before persisting, then infer_need ONLY for final qualified leads
        final_candidates = self._apply_ab_quota(candidates)
        qualified_need_targets = [
            (job, lead_data)
            for job, lead_data, _ in final_candidates
            if lead_data["status"] == LeadStatusEnum.QUALIFIED.value and not (job.identified_need or "").strip()
        ]
        if qualified_need_targets:
            inferred_needs = await asyncio.gather(
                *[self.evaluator.infer_need(job) for job, _ in qualified_need_targets],
                return_exceptions=True,
            )
            for (job, lead_data), need_res in zip(qualified_need_targets, inferred_needs, strict=False):
                if isinstance(need_res, BaseException):
                    logger.warning(f"infer_need failed for {job.company}, keeping fallback reason: {need_res}")
                elif need_res and need_res.strip():
                    lead_data["identified_need"] = need_res.strip()

        for job, lead_data, _ in final_candidates:
            leads_to_insert.append(lead_data)
            jobs_to_insert.append(job)

        if leads_to_insert:
            query = self.supabase.table("leads").insert(leads_to_insert) # 合法
            success, result = self.execute_query(query, "Bulk insert leads")
            raw_data = result.get("data") if isinstance(result, dict) else None
            if (
                not success
                or not isinstance(raw_data, list)
                or not all(isinstance(row, dict) for row in raw_data)
                or len(raw_data) != len(leads_to_insert)
            ):
                got_len = len(raw_data) if isinstance(raw_data, list) else type(raw_data).__name__
                raise LeadPersistError(
                    f"Bulk insert leads failed or count mismatch: expected {len(leads_to_insert)}, got {got_len}"
                )

            res_data = raw_data
            new_leads_count += len(res_data)

            from ..services.agent_registry import get_agent_config
            market_bot_config = cast(dict[str, Any], get_agent_config("market-bot") or {})
            agent_name = market_bot_config.get("name", "Archon MarketBot")

            async def _log_action(job: JobData, content: str) -> None:
                await stats_service.add_agent_action_log(
                    agent_name=agent_name,
                    xp_change=10,
                    message=f"Identified new lead: {job.company}",
                    details={"company": job.company},
                    content=content,
                )

            tasks = [
                _log_action(jobs_to_insert[idx], inserted_lead.get("identified_need", jobs_to_insert[idx].identified_need))
                for idx, inserted_lead in enumerate(res_data)
            ]
            if tasks:
                await asyncio.gather(*tasks)

        if tech_errors:
            raise LeadTriageError(
                f"{len(tech_errors)} job(s) failed technical triage: {type(tech_errors[0]).__name__}"
            )

        return new_leads_count
