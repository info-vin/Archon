"""Per-item pre-filtering and Layer-1/2 triage orchestration helpers for JobBoardService."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import CrawlerJobConfig
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.crawling.helpers.lead_triage import (
    LeadDataDTO,
    build_lead_dto,
    build_triage_rejection_log,
)
from src.server.services.crawling.lead_evaluator import (
    LeadEvaluator,
    check_pre_llm_hard_filters,
    classify_dual_track,
)
from src.server.services.lead_receipt_audit import (
    build_failure_receipt,
    persist_receipt_items_sync,
    set_receipt_item_state,
)
from src.server.services.shared_constants import LeadStatusEnum, LeadTrackEnum
from src.server.services.token_usage_service import ReceiptUsageTracker, receipt_usage_scope

logger = get_logger(__name__)


def pre_filter_batch(
    jobs: list[JobData],
    existing_urls: set[str],
    crawler_cfg: CrawlerJobConfig,
    excluded_companies: set[str],
    item_records: list[dict[str, Any]],
) -> tuple[list[tuple[int, JobData]], list[dict[str, Any]]]:
    """Separate already-saved URLs and Layer-1.5 hard-filtered jobs while recording item states."""
    pre_filtered: list[tuple[int, JobData]] = []
    rejected_logs: list[dict[str, Any]] = []
    for idx, job in enumerate(jobs):
        if job.url in existing_urls:
            set_receipt_item_state(
                item_records[idx],
                item_status="skipped_existing",
                decision="skipped_existing",
                stage="dedup_existing_url",
            )
            continue
        pre_ok, pre_reason = check_pre_llm_hard_filters(
            job, config=crawler_cfg, excluded_companies=excluded_companies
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
            set_receipt_item_state(
                item_records[idx],
                item_status="rejected",
                decision="rejected",
                stage="layer1_5_hard_filter",
                error_code=pre_reason,
            )
        else:
            pre_filtered.append((idx, job))
    return pre_filtered, rejected_logs


async def triage_single_job(
    idx: int,
    job: JobData,
    *,
    evaluator: LeadEvaluator,
    baseline_embedding: list[float],
    crawler_cfg: CrawlerJobConfig,
    excluded_companies: set[str],
    item_record: dict[str, Any],
    rejected_logs: list[dict[str, Any]],
    tech_errors: list[Exception],
    triage_error_cls: type[Exception],
) -> tuple[int, LeadDataDTO, str] | None:
    """Evaluate one pre-filtered job through embedding similarity, LLM judge, and dual-track gate."""
    try:
        from src.server.services.embeddings.embedding_service import create_embedding

        desc = job.description_full or job.description or ""
        job_embedding = await create_embedding(f"{job.title} {desc[:1500]}")
        if not job_embedding:
            set_receipt_item_state(
                item_record,
                item_status="failed",
                decision="technical_failure",
                stage="layer1_embedding",
                error_code="embedding_empty",
            )
            raise triage_error_cls(f"Empty embedding returned for {job.company}")

        sim = evaluator.cosine_similarity(baseline_embedding, job_embedding)
        threshold = crawler_cfg.lead_gen_similarity_threshold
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
            set_receipt_item_state(
                item_record, item_status="rejected", decision="rejected", stage="layer1_similarity"
            )
            return None

        judge_result = await evaluator.evaluate_lead_structured(job)
        if judge_result.is_technical_failure:
            set_receipt_item_state(
                item_record,
                item_status="failed",
                decision="technical_failure",
                stage="layer2_llm_judge",
                error_code=judge_result.error_code or "judge_technical_failure",
                error_detail=judge_result.error_detail or "LLM judge technical failure",
                has_unknown_side_effect=judge_result.has_unknown_side_effect,
            )
            raise triage_error_cls(f"LLM judge technical failure for {job.company}")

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
            set_receipt_item_state(
                item_record, item_status="rejected", decision="rejected", stage="layer2_llm_judge"
            )
            return None

        track = classify_dual_track(
            job,
            judge_result.category,
            config=crawler_cfg,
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
            set_receipt_item_state(
                item_record, item_status="rejected", decision="rejected", stage="layer2_dual_track_filter"
            )
            return None

        fallback_need = (job.identified_need or judge_result.reason or f"{job.company} - {job.title}").strip()
        lead_dto = build_lead_dto(
            job=job,
            identified_need=fallback_need,
            confidence=judge_result.confidence,
            similarity=sim,
            track=track,
            config=crawler_cfg,
        )
        return idx, lead_dto, judge_result.category
    except Exception as e:
        logger.error(f"Failed to process lead data: {e}")
        if item_record["item_status"] == "pending":
            set_receipt_item_state(
                item_record,
                item_status="failed",
                decision="technical_failure",
                stage="layer1_or_2_triage",
                error_code=f"triage_{type(e).__name__}",
                has_unknown_side_effect=True,
            )
        tech_errors.append(e)
        return None


async def populate_qualified_needs(
    evaluator: LeadEvaluator,
    final_candidates: list[tuple[JobData, LeadDataDTO, str]],
    idx_by_dto: dict[int, int],
    run_id: str | None,
    batch_id: str | None,
    usage_tracker: ReceiptUsageTracker,
) -> None:
    """Infer B2B pain points only for final qualified leads that lack an explicit need."""
    targets = [
        (idx_by_dto[id(lead_data)], job, lead_data)
        for job, lead_data, _ in final_candidates
        if lead_data["status"] == LeadStatusEnum.QUALIFIED.value and not (job.identified_need or "").strip()
    ]
    if not targets:
        return

    async def _infer(idx: int, job: JobData) -> str:
        with receipt_usage_scope(run_id=run_id, batch_id=batch_id, item_index=idx, tracker=usage_tracker):
            return await evaluator.infer_need(job)

    inferred_needs = await asyncio.gather(*[_infer(idx, job) for idx, job, _ in targets], return_exceptions=True)
    for (_, job, lead_data), need_res in zip(targets, inferred_needs, strict=False):
        if isinstance(need_res, BaseException):
            logger.warning(f"infer_need failed for {job.company}, keeping fallback reason: {need_res}")
        elif need_res and need_res.strip():
            lead_data["identified_need"] = need_res.strip()


def persist_items_or_raise(
    supabase: Any,
    run_id: str | None,
    batch_id: str | None,
    item_records: list[dict[str, Any]],
    usage_tracker: ReceiptUsageTracker,
    *,
    persist_error_cls: Callable[..., Exception],
    best_effort_on_error: bool = False,
) -> bool:
    """Persist per-item receipt states fail-closed; raises persist_error_cls when not already failing."""
    try:
        persist_receipt_items_sync(supabase, run_id, batch_id, item_records, usage_tracker)
        return True
    except Exception as exc:
        logger.warning(f"Failed to persist per-item lead receipts: {exc}")
        for rec in item_records:
            rec["has_unknown_side_effect"] = True
        if best_effort_on_error:
            return False
        failure_receipt = build_failure_receipt(
            received=len(item_records),
            item_records=item_records,
            usage_tracker=usage_tracker,
            default_error_code="lead_receipt_items_persist_error",
            force_unknown_side_effect=True,
        )
        raise persist_error_cls(f"Failed to persist per-item lead receipts: {exc}", failure_receipt=failure_receipt) from exc
