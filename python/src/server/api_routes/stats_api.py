"""
Stats API endpoints for Archon (Refactored - Lean Controller)
Hardened for Phase 4.6.59 - Ensures no 404s for Admin HUD.
"""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..auth.dependencies import requires_permission
from ..auth.permissions import TASK_READ_TEAM
from ..config.logfire_config import get_logger
from ..services.stats import StatsService

logger = get_logger(__name__)

router = APIRouter(prefix="/api/stats", tags=["stats"])
ethics_router = APIRouter(prefix="/api/ethics", tags=["ethics"])
stats_service = StatsService()


class EthicsEvent(BaseModel):
    id: str = Field(description="Unique identifier for the ethics event")
    severity: str = Field(description="Severity level of the ethics event (e.g., info, warning, critical)")
    event_type: str = Field(description="Type of ethics event")
    description: str | None = Field(default=None, description="Detailed description of the ethics event")
    raw_input: str | None = Field(default=None, description="Raw input text or prompt that triggered the event")
    created_at: datetime = Field(description="Timestamp when the event occurred")


@ethics_router.get("/events", response_model=list[EthicsEvent])
async def get_ethics_events(
    limit: int = 20, current_user: dict[str, Any] = Depends(requires_permission(TASK_READ_TEAM))
) -> list[EthicsEvent]:
    """Get recent ethics violation events for Managers/Admins."""
    try:
        from ..services.ethics_service import ethics_service

        raw_events = await ethics_service.get_ethics_events(limit=limit)
        return [EthicsEvent.model_validate(event) for event in raw_events]
    except Exception as e:
        logger.error(f"API: Failed to fetch ethics events | error={str(e)}")
        raise HTTPException(status_code=500, detail=str(e)) from e


class ActiveAgentDTO(BaseModel):
    id: str = Field(description="Agent ID")
    name: str = Field(description="Agent display name")
    role: str | None = Field(default=None, description="Agent role")
    status: str = Field(description="Agent status (e.g., active, standby)")


class KnowledgeStatsDTO(BaseModel):
    total_nodes: int = Field(description="Total number of nodes")
    total_chunks: int | None = Field(default=None, description="Total number of chunks")


class SystemOverviewResponse(BaseModel):
    status: str = Field(description="System health status")
    rag: dict[str, Any] = Field(description="RAG integrity check details")
    integrity_score: int | None = Field(default=None, description="Integrity score")
    errors_24h: int = Field(description="Number of errors in the last 24 hours")
    active_agents: list[ActiveAgentDTO] = Field(description="List of active agents")
    cost_24h: float = Field(description="Cost incurred in the last 24 hours")
    knowledge_stats: KnowledgeStatsDTO | None = Field(default=None, description="Knowledge graph stats")
    timestamp: str = Field(description="Timestamp of the data")
    error: str | None = Field(default=None, description="Error message if any")


@router.get("/system-overview", response_model=SystemOverviewResponse, dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_system_overview() -> SystemOverviewResponse:
    try:
        overview = await stats_service.get_system_health_overview()
    except Exception as e:
        logger.error(f"Failed system overview: {e}")
        raise HTTPException(status_code=503, detail=f"System overview unavailable: {e}") from e
    if overview.get("status") in ("error", "unknown") or overview.get("error"):
        err_detail = str(overview.get("error") or f"Invalid system overview status: {overview.get('status')}")
        logger.error(f"System overview returned degraded error state: {err_detail}")
        raise HTTPException(status_code=503, detail=err_detail)
    return SystemOverviewResponse(**overview)


class AIUsageResponse(BaseModel):
    total_monthly_tokens: int = Field(default=0)
    total_cost_usd: float = Field(default=0.0)
    usage_percentage: float = Field(default=0.0)
    model_config = ConfigDict(extra="allow")


@router.get("/overview", response_model=AIUsageResponse, dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
@router.get("/ai-usage", response_model=AIUsageResponse, dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_ai_usage() -> AIUsageResponse:
    try:
        data = await stats_service.get_detailed_ai_usage(days=30)
        return AIUsageResponse(**data)
    except Exception as e:
        logger.error(f"Failed to get AI usage: {e}")
        return AIUsageResponse(total_monthly_tokens=0, total_cost_usd=0.0, usage_percentage=0.0)


class TokenUsageRecordDTO(BaseModel):
    id: str = Field(description="The unique identifier for the token usage record")
    timestamp: str = Field(description="The timestamp when the usage occurred")
    user_name: str | None = Field(default=None, description="The name of the entity that used the tokens")
    role: str | None = Field(default=None, description="The role of the entity")
    model: str = Field(description="The AI model that was queried")
    tokens: int = Field(description="The total tokens consumed")
    cost: float = Field(description="The cost in USD")
    context: str | None = Field(default=None, description="The context or feature triggering the usage")


@router.get("/token-usage/recent", response_model=list[TokenUsageRecordDTO], dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_recent_token_usage(limit: int = 20) -> list[TokenUsageRecordDTO]:
    try:
        results = await stats_service.get_recent_token_usage(limit=limit)
        return [TokenUsageRecordDTO(**r) for r in results]
    except Exception:
        return []


class AgentXPStats(BaseModel):
    name: str = Field(description="The display name of the agent")
    agent_id: str = Field(description="The unique identifier of the agent")
    total_xp: int = Field(description="The total experience points the agent has accumulated")
    success_count: int = Field(description="The total number of successful tasks completed by the agent")
    total_cost: float = Field(description="The total cost in USD incurred by the agent's operations")
    roi_ratio: float = Field(description="The Return on Investment ratio calculated for the agent")
    level: str = Field(description="The calculated skill or rank level of the agent")


@router.get("/agent-xp", response_model=list[AgentXPStats], dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_agent_xp() -> list[AgentXPStats]:
    """Agent Experience (XP) & Level Ranking HUD (Phase 4.6.8)."""
    try:
        results = await stats_service.get_agent_xp_stats()
        return [AgentXPStats(**result) for result in results]
    except Exception as e:
        logger.error(f"Failed to get agent xp stats: {e}")
        return []


class ConsolidatedStatsResponse(BaseModel):
    system_status: str | None = None
    health_score: int | None = None
    short_term_kpis: dict[str, Any] | None = None
    long_term_trends: dict[str, Any] | None = None
    main_bottleneck: str | None = None
    recommended_actions: list[Any] | None = None
    model_config = ConfigDict(extra="allow")


@router.get("/consolidated", response_model=ConsolidatedStatsResponse, dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_consolidated_stats() -> ConsolidatedStatsResponse:
    """Consolidated Strategic Nexus dashboard state (Phase 5.5.7)."""
    from ..services.stats.consolidated_service import get_consolidated_nexus_state

    data_dict = await get_consolidated_nexus_state()
    return ConsolidatedStatsResponse(**data_dict)

