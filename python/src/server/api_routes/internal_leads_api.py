"""Internal leads ingestion and edge liveness sync endpoints (fail-closed token auth)."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..auth.internal_auth import INTERNAL_HEADER, internal_header_decision
from ..schemas.api_common import LeadsIngestRequest, LeadsIngestResponse

router = APIRouter()


class ActiveLeadUrlsResponse(BaseModel):
    urls: list[str]


class MarkClosedLeadsRequest(BaseModel):
    closed_urls: list[str] = Field(default_factory=list, max_length=100)


class MarkClosedLeadsResponse(BaseModel):
    archived: int


class TriggerDownstreamResponse(BaseModel):
    status: str
    triggered: list[str]


class ExistingUrlsRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=200)


class ExistingUrlsResponse(BaseModel):
    existing_urls: list[str]


def _require_internal_token(request: Request) -> None:
    """Fail-closed dependency verifying X-Archon-Internal-Token before body parsing."""
    decision = internal_header_decision(request.headers.get(INTERNAL_HEADER))
    if decision == "absent":
        raise HTTPException(status_code=401, detail="Missing internal authentication token")
    if decision != "accepted":
        raise HTTPException(status_code=403, detail="Invalid internal authentication token")


@router.post("/leads/ingest", response_model=LeadsIngestResponse)
async def ingest_external_leads(
    payload: LeadsIngestRequest,
    _: None = Depends(_require_internal_token),
) -> LeadsIngestResponse:
    """Receive raw job listings from an edge harvester and run Gemini lead triage."""
    from ..services.job_board_service import JobBoardService

    saved_count = await JobBoardService().identify_leads_and_save(payload.jobs)
    return LeadsIngestResponse(status="success", received=len(payload.jobs), saved=saved_count)


@router.get("/leads/active-urls", response_model=ActiveLeadUrlsResponse)
async def get_active_lead_urls(
    limit: int = Query(default=50, ge=1, le=100),
    _: None = Depends(_require_internal_token),
) -> ActiveLeadUrlsResponse:
    """Return qualified 104 job URLs for edge liveness verification."""
    from ..services.marketing.lead_lifecycle_service import LeadLifecycleService
    from ..utils import get_supabase_client

    urls = LeadLifecycleService(get_supabase_client()).fetch_active_104_urls(limit=limit)
    return ActiveLeadUrlsResponse(urls=urls)


@router.post("/leads/mark-closed", response_model=MarkClosedLeadsResponse)
async def mark_closed_leads(
    payload: MarkClosedLeadsRequest,
    _: None = Depends(_require_internal_token),
) -> MarkClosedLeadsResponse:
    """Archive qualified leads whose 104 postings are confirmed closed (switch == off)."""
    from ..services.marketing.lead_lifecycle_service import LeadLifecycleService
    from ..services.scheduler.utils import log_patrol_event
    from ..utils import get_supabase_client

    supabase = get_supabase_client()
    archived = LeadLifecycleService(supabase).archive_closed_104_urls(payload.closed_urls)
    if payload.closed_urls:
        log_patrol_event(
            "leads_liveness_sync",
            "completed",
            f"Archived {archived} closed 104 qualified leads.",
            details={"checked_closed": len(set(payload.closed_urls)), "archived": archived},
            supabase=supabase,
        )
    return MarkClosedLeadsResponse(archived=archived)


@router.post("/leads/trigger-downstream", response_model=TriggerDownstreamResponse)
async def trigger_lead_downstream(
    _: None = Depends(_require_internal_token),
) -> TriggerDownstreamResponse:
    """Trigger daily event-driven Alice sales radar and Bob market report after edge ingest."""
    from ..services.scheduler_service import scheduler_service

    scheduler = scheduler_service._scheduler
    if scheduler is None or not scheduler.running:
        raise HTTPException(status_code=503, detail="Scheduler is not running")

    triggered = scheduler_service.trigger_lead_downstream_events()
    return TriggerDownstreamResponse(
        status="triggered",
        triggered=triggered,
    )


@router.post("/leads/existing-urls", response_model=ExistingUrlsResponse)
async def get_existing_lead_urls(
    payload: ExistingUrlsRequest,
    _: None = Depends(_require_internal_token),
) -> ExistingUrlsResponse:
    """Return URLs already stored in leads so edge harvesters can skip redundant detail fetches."""
    from ..services.job_board_service import JobBoardService, LeadLookupError

    try:
        existing = sorted(await asyncio.to_thread(JobBoardService()._fetch_existing_urls, payload.urls))
    except LeadLookupError as exc:
        raise HTTPException(status_code=503, detail="Lead URL lookup unavailable") from exc
    return ExistingUrlsResponse(existing_urls=existing)
