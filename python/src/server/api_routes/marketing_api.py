
"""
Marketing API Hardened - Entry point for Alice & Bob workflows.
Standardized RBAC Sealing with Full Test Compatibility.
"""

import logging
from typing import Any, NoReturn, cast

from fastapi import APIRouter, Depends, HTTPException, Query

from src.server.models.auth_models import UserProfileDTO
from src.server.schemas.marketing import (
    ApprovalActionResponse,
    ApprovalRequest,
    CombinedSourceResponse,
    ContentContextResponse,
    DraftBlogRequest,
    DraftBlogResponse,
    DraftFromLeadsRequest,
    DraftFromLeadsResponse,
    JobResponse,
    KnowledgeSeedResponse,
    LeadActionResponse,
    LeadCreateRequest,
    LeadResponse,
    LeadUpdateRequest,
    LogoRequest,
    LogoResponse,
    ManagerAlertResponse,
    MarketingIntelligenceResponse,
    MarketingStatsResponse,
    MarketingTrendsResponse,
    PendingApprovalsResponse,
    PitchRequest,
    PitchResponse,
    PromoteLeadRequest,
    PromoteLeadResponse,
    RejectSuggestionRequest,
    RejectSuggestionResponse,
    ResetLeadsResponse,
    SentinelRunResponse,
    SubmitBlogResponse,
    VendorResponse,
)
from src.server.services.marketing_service import MarketingService
from src.server.services.shared_constants import RoleEnum

from ..auth.dependencies import get_current_user, requires_permission
from ..auth.permissions import (
    AGENT_TRIGGER_MKT,
    BRAND_ASSET_MANAGE,
    CONTENT_PUBLISH,
    TASK_READ_TEAM,
)

logger = logging.getLogger(__name__)

router: APIRouter = APIRouter(prefix="/api/marketing", tags=["marketing"])


def get_marketing_service() -> Any:
    """Export for test compatibility."""
    return MarketingService()


def _err(msg: str, code: int = 403) -> NoReturn:
    raise HTTPException(status_code=code, detail=msg)


@router.get("/jobs", response_model=list[JobResponse])
async def search_jobs(
    keyword: str = Query(...), limit: int = 8, page: int = Query(1), current_user: UserProfileDTO = Depends(get_current_user)
) -> list[JobResponse]:
    service = MarketingService()
    jobs = await service.search_jobs(keyword, limit, page=page)
    return [JobResponse.model_validate(j) for j in jobs]


@router.get("/leads", response_model=list[LeadResponse])
async def list_leads(current_user: UserProfileDTO = Depends(get_current_user)) -> list[LeadResponse]:
    user_id = str(current_user.id)
    role = current_user.role
    logger.debug(f"DEBUG: list_leads accessed by UserID: {user_id}, Role: {role}")
    service = MarketingService()
    leads = await service.list_leads(user_id=user_id, role=role)
    return [LeadResponse(**lead) for lead in leads]


@router.post("/leads", response_model=LeadActionResponse)
async def create_lead(req: LeadCreateRequest, current_user: UserProfileDTO = Depends(get_current_user)) -> LeadActionResponse:
    service = MarketingService()
    success, res = await service.create_lead(req.model_dump(), creator_id=str(current_user.id))
    if not success or "lead" not in res:
        _err(str(res), 400)
    lead_dict = cast(dict[str, Any], res)["lead"]
    return LeadActionResponse(lead=LeadResponse.model_validate(lead_dict))


@router.post("/leads/reset", response_model=ResetLeadsResponse)
async def reset_leads(
    current_user: dict = Depends(requires_permission(CONTENT_PUBLISH)),
) -> ResetLeadsResponse:
    service = MarketingService()
    success = await service.reset_leads()
    return ResetLeadsResponse(success=success)


@router.patch("/leads/{lead_id}", response_model=LeadActionResponse)
async def update_lead(lead_id: str, req: LeadUpdateRequest, current_user: UserProfileDTO = Depends(get_current_user)) -> LeadActionResponse:
    service = MarketingService()
    success, res = await service.update_lead(lead_id, req.model_dump(exclude_unset=True))
    if not success or "lead" not in res:
        _err(str(res), 400)
    lead_dict = cast(dict[str, Any], res)["lead"]
    return LeadActionResponse(lead=LeadResponse.model_validate(lead_dict))


@router.post("/leads/{lead_id}/promote", response_model=PromoteLeadResponse)
async def promote_lead(
    lead_id: str, req: PromoteLeadRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> PromoteLeadResponse:
    service = MarketingService()
    success, res = await service.promote_to_vendor(lead_id, **req.model_dump(), owner_id=str(current_user.id))
    if not success or "vendor" not in res:
        _err(str(res), 400)
    vendor_dict = cast(dict[str, Any], res)["vendor"]
    return PromoteLeadResponse(vendor=VendorResponse.model_validate(vendor_dict))


@router.post("/generate-pitch", response_model=PitchResponse)
async def generate_pitch(req: PitchRequest, current_user: UserProfileDTO = Depends(get_current_user)) -> PitchResponse:
    role = current_user.role.lower()
    if role not in [RoleEnum.SYSTEM_ADMIN, RoleEnum.ADMIN, RoleEnum.MARKETING, RoleEnum.SALES]:
        raise HTTPException(status_code=403, detail=f"Role '{role}' is unauthorized to generate pitches")

    service = MarketingService()
    if req.description:
        res = await service.generate_pitch(req.company, req.job_title, context={"identified_need": req.description})
    else:
        res = await service.generate_pitch(req.company, req.job_title)
    if isinstance(res, dict) and "error_code" in res:
        res_dict = cast(dict[str, Any], res)
        raise HTTPException(status_code=int(res_dict.get("error_code", 500)), detail=str(res_dict.get("message", "Pitch generation failed")))
    return PitchResponse.model_validate(res)


@router.post("/draft-blog", response_model=DraftBlogResponse)
async def draft_blog_post(
    req: DraftBlogRequest, current_user: dict = Depends(requires_permission(AGENT_TRIGGER_MKT))
) -> DraftBlogResponse:
    service = MarketingService()
    if req.preview_only:
        success, res = await service.draft_blog(req.topic, req.industry, req.keywords, preview_only=True)
    else:
        success, res = await service.draft_blog(req.topic, req.industry, req.keywords)
    if not success:
        res_dict = cast(dict[str, Any], res)
        err_code = res_dict.get("error_code", 500)
        _err(str(res_dict.get("message", "AI Draft failed")), int(err_code) if isinstance(err_code, (int, str)) else 500)
    return DraftBlogResponse.model_validate(res)


@router.post("/draft-from-leads", response_model=DraftFromLeadsResponse)
async def draft_from_leads(
    req: DraftFromLeadsRequest, current_user: dict = Depends(requires_permission(AGENT_TRIGGER_MKT))
) -> DraftFromLeadsResponse:
    service = MarketingService()
    success, res = await service.draft_from_leads(req.lead_ids)
    if not success:
        res_dict = cast(dict[str, Any], res)
        err_code = res_dict.get("error_code", 500)
        _err(str(res_dict.get("message", "AI Draft from leads failed")), int(err_code) if isinstance(err_code, (int, str)) else 500)
    return DraftFromLeadsResponse(**res)


@router.post("/blog/{post_id}/submit", response_model=SubmitBlogResponse)
async def submit_blog(post_id: str, current_user: UserProfileDTO = Depends(get_current_user)) -> SubmitBlogResponse:
    service = MarketingService()
    success, res = await service.submit_blog(post_id)
    if not success:
        _err(str(res.get("error", "Submission failed")), 400)
    return SubmitBlogResponse.model_validate(res)


@router.post("/generate-logo", response_model=LogoResponse)
async def generate_logo(
    req: LogoRequest, current_user: dict = Depends(requires_permission(BRAND_ASSET_MANAGE))
) -> LogoResponse:
    service = MarketingService()
    res = await service.generate_visual_asset(req.style)
    return LogoResponse.model_validate(res)


@router.get("/sources", response_model=list[CombinedSourceResponse])
async def get_combined_sources(
    current_user: UserProfileDTO = Depends(get_current_user),
) -> list[CombinedSourceResponse]:
    service = MarketingService()
    sources = await service.get_combined_sources(user_id=str(current_user.id))
    return [CombinedSourceResponse.model_validate(s) for s in sources]


@router.get("/context/{source_id}", response_model=ContentContextResponse)
async def get_content_context(
    source_id: str, source_type: str = Query("lead"), current_user: UserProfileDTO = Depends(get_current_user)
) -> ContentContextResponse:
    service = MarketingService()
    res = await service.get_content_context(source_id, source_type)
    return ContentContextResponse.model_validate(res)


@router.get("/manager/alerts", response_model=list[ManagerAlertResponse])
async def get_manager_alerts(
    current_user: dict = Depends(requires_permission(TASK_READ_TEAM)),
) -> list[ManagerAlertResponse]:
    service = MarketingService()
    alerts = await service.get_manager_alerts()
    return [ManagerAlertResponse.model_validate(a) for a in alerts]


@router.post("/manager/sentinel/run", response_model=SentinelRunResponse)
async def run_sentinel_manual(
    current_user: dict = Depends(requires_permission(AGENT_TRIGGER_MKT)),
) -> SentinelRunResponse:
    service = MarketingService()
    res = await service.run_sentinel()
    return SentinelRunResponse.model_validate(res)


@router.get("/stats", response_model=MarketingStatsResponse)
async def get_marketing_stats(current_user: UserProfileDTO = Depends(get_current_user)) -> MarketingStatsResponse:
    service = MarketingService()
    res = await service.get_marketing_stats()
    return MarketingStatsResponse.model_validate(res)


@router.get("/trends", response_model=MarketingTrendsResponse)
async def get_marketing_trends(
    current_user: UserProfileDTO = Depends(get_current_user),
) -> MarketingTrendsResponse:
    service = MarketingService()
    res = await service.get_marketing_trends()
    return MarketingTrendsResponse.model_validate(res)


@router.get("/intelligence", response_model=MarketingIntelligenceResponse)
async def get_marketing_intelligence(
    days: int | None = Query(default=None, ge=1, le=365, description="Optional lookback window in days"),
    current_user: UserProfileDTO = Depends(get_current_user),
) -> MarketingIntelligenceResponse:
    from ..services.stats.metrics import MetricsManager

    metrics = MetricsManager()
    res = await metrics.get_marketing_intelligence(user_id=str(current_user.id), days=days)
    return MarketingIntelligenceResponse.model_validate(res)


@router.post("/knowledge/seed", response_model=KnowledgeSeedResponse)
async def seed_knowledge_base(
    current_user: dict = Depends(requires_permission(CONTENT_PUBLISH)),
) -> KnowledgeSeedResponse:
    service = MarketingService()
    res = await service.seed_knowledge()
    return KnowledgeSeedResponse.model_validate(res)


@router.get("/approvals", response_model=PendingApprovalsResponse)
async def get_pending_approvals(
    current_user: dict = Depends(requires_permission(TASK_READ_TEAM)),
) -> PendingApprovalsResponse:
    service = MarketingService()
    res = await service.get_pending_approvals()
    return PendingApprovalsResponse.model_validate(res)


@router.post("/approvals/reject-suggestion", response_model=RejectSuggestionResponse)
async def generate_reject_suggestion(
    req: RejectSuggestionRequest,
    current_user: dict = Depends(requires_permission(CONTENT_PUBLISH)),
) -> RejectSuggestionResponse:
    service = MarketingService()
    res = await service.generate_reject_suggestion(req.item_type, req.item_id)
    return RejectSuggestionResponse.model_validate(res)


@router.post("/approvals/{item_type}/{item_id}/{action}", response_model=ApprovalActionResponse)
async def process_approval(
    item_type: str,
    item_id: str,
    action: str,
    req: ApprovalRequest,
    current_user: dict = Depends(requires_permission(CONTENT_PUBLISH)),
) -> ApprovalActionResponse:
    service = MarketingService()
    success = await service.process_approval(item_type, item_id, action, req.notes)
    return ApprovalActionResponse(success=success)
