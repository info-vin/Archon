from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth.dependencies import requires_permission
from ..auth.permissions import TASK_READ_TEAM
from ..config.logfire_config import get_logger

logger = get_logger(__name__)


class EthicsEvent(BaseModel):
    id: str = Field(description="Unique identifier for the ethics event")
    severity: str = Field(description="Severity level of the ethics event (e.g., info, warning, critical)")
    event_type: str = Field(description="Type of ethics event")
    description: str | None = Field(default=None, description="Detailed description of the ethics event")
    raw_input: str | None = Field(default=None, description="Raw input text or prompt that triggered the event")
    created_at: datetime = Field(description="Timestamp when the event occurred")

router = APIRouter(prefix="/api/ethics", tags=["ethics"])


@router.get("/events", response_model=list[EthicsEvent])
async def get_ethics_events(
    limit: int = 20, current_user: dict = Depends(requires_permission(TASK_READ_TEAM))
) -> list[EthicsEvent]:
    """
    Get recent ethics violation events.
    Accessible by roles with TASK_READ_TEAM scope (Managers/Admins).
    """
    try:
        from ..services.ethics_service import ethics_service

        raw_events = await ethics_service.get_ethics_events(limit=limit)
        return [EthicsEvent.model_validate(event) for event in raw_events]
    except Exception as e:
        logger.error(f"API: Failed to fetch ethics events | error={str(e)}")
        raise HTTPException(status_code=500, detail=str(e)) from e
