"""Triage DTO builder and A:B=60:40 quota helpers extracted from JobBoardService."""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from src.server.schemas.settings import CrawlerJobConfig
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.shared_constants import LeadStatusEnum

TRIAGE_LOG_SOURCE = "job_board_service_triage"


def build_triage_rejection_log(
    *,
    stage: str,
    job: JobData,
    message_tag: str | None = None,
    **extra_details: Any,
) -> dict[str, Any]:
    """Build a uniform G1 structured triage rejection log entry (DRY/SSOT)."""
    tag = message_tag or stage
    return {
        "source": TRIAGE_LOG_SOURCE,
        "level": "INFO",
        "message": f"Lead rejected [{tag}]: {job.company} - {job.title}",
        "details": {
            "stage": stage,
            "company": job.company,
            "job_title": job.title,
            "url": job.url,
            "keyword": job.keyword,
            **extra_details,
        },
    }


class LeadDataDTO(TypedDict):
    company_name: str
    job_title: str
    description_snippet: str | None
    source_job_url: str | None
    status: str
    enrichment_status: NotRequired[str | None]
    enrichment_score: NotRequired[int | None]
    identified_need: str
    location: NotRequired[str | None]
    salary: NotRequired[str | None]
    company_website: NotRequired[str | None]
    contact_name: NotRequired[str | None]
    company_employees: NotRequired[str | None]
    industry: NotRequired[str | None]
    appear_date: NotRequired[str | None]
    track: NotRequired[str | None]


def apply_ab_quota(candidates: list[tuple[JobData, LeadDataDTO, str]]) -> list[tuple[JobData, LeadDataDTO, str]]:
    """Apply A:B = 60:40 quota to qualified leads without multiplying score weights."""
    qualified_a = [c for c in candidates if c[1]["status"] == LeadStatusEnum.QUALIFIED.value and c[2] == "A"]
    qualified_b = [c for c in candidates if c[1]["status"] == LeadStatusEnum.QUALIFIED.value and c[2] == "B"]
    if not qualified_a or not qualified_b:
        return candidates

    max_b = max(1, (len(qualified_a) * 40) // 60)
    qualified_b_sorted = sorted(qualified_b, key=lambda c: c[1].get("enrichment_score") or 0, reverse=True)
    demote_urls = {c[0].url for c in qualified_b_sorted[max_b:]}
    for job, lead_data, category in candidates:
        if category == "B" and lead_data["status"] == LeadStatusEnum.QUALIFIED.value and job.url in demote_urls:
            lead_data["status"] = LeadStatusEnum.ARCHIVED.value
    return candidates


def build_lead_dto(
    *,
    job: JobData,
    identified_need: str,
    confidence: float,
    similarity: float,
    track: str,
    config: CrawlerJobConfig,
) -> LeadDataDTO:
    """Build a normalized LeadDataDTO with SSOT qualification threshold."""
    score = int(round(confidence * 100)) if confidence > 0 else int(round(similarity * 100))
    lead_status = (
        LeadStatusEnum.QUALIFIED.value if score >= config.lead_qualify_min_score else LeadStatusEnum.ARCHIVED.value
    )
    return {
        "company_name": job.company,
        "job_title": job.title,
        "description_snippet": job.description[:500] if job.description else None,
        "source_job_url": job.url,
        "status": lead_status,
        "enrichment_status": "completed",
        "enrichment_score": score,
        "identified_need": identified_need,
        "location": job.location,
        "salary": job.salary,
        "company_website": job.company_website,
        "contact_name": job.contact_name,
        "company_employees": job.company_employees,
        "industry": job.industry,
        "appear_date": job.appear_date,
        "track": track,
    }
