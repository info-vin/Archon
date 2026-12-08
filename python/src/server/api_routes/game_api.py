
from datetime import date
from enum import StrEnum
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator

from src.server.models.auth_models import UserProfileDTO

from ..auth.dependencies import get_current_user

router = APIRouter(prefix="/game", tags=["game"])


class GameSaveRequest(BaseModel):
    save_data: dict[str, Any]


class GameSaveResponse(BaseModel):
    status: str
    message: str


class GameLoadResponse(BaseModel):
    status: str
    message: str | None = None
    save_data: dict[str, Any] | None = None


class ChoiceSide(StrEnum):
    LEFT = "left"
    RIGHT = "right"


class ChoiceRecord(BaseModel):
    card_key: str = Field(..., min_length=1, max_length=80)
    side: ChoiceSide


class DailyRunResultRequest(BaseModel):
    seed_date: str = Field(..., min_length=8, max_length=16)
    player_key: str = Field(..., min_length=1, max_length=64)
    turns_survived: int = Field(..., ge=1, le=30)
    ending_key: str = Field(..., min_length=1, max_length=40)
    choices: list[ChoiceRecord] = Field(default_factory=list, max_length=30)


class DiagnosticReportRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    company_name: str | None = Field(default=None, max_length=100)
    turns_survived: int = Field(..., ge=1, le=30)
    ending_key: str = Field(..., min_length=1, max_length=40)
    choices: list[ChoiceRecord] = Field(default_factory=list, max_length=30)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("請輸入有效的企業電子郵件地址。")
        return cleaned


@router.get("/public/daily-deck")
async def get_public_daily_deck(
    seed_date: date | None = Query(default=None, description="Optional YYYY-MM-DD seed override"),
) -> dict[str, Any]:
    """Return SSOT Reigns config, active B2B cards, backlash cards, endings, and relics."""
    try:
        from ..services.reigns_deck_service import get_reigns_deck_service

        return await get_reigns_deck_service().get_public_daily_deck(seed_day=seed_date)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load daily deck: {e}",
        ) from e


@router.post("/public/run-result")
async def post_public_run_result(request: DailyRunResultRequest) -> dict[str, Any]:
    """Record completed run summary and return dynamic 4-axis behavioral diagnostic."""
    try:
        from ..services.reigns_deck_service import get_reigns_deck_service

        diagnostic = await get_reigns_deck_service().record_daily_run(
            seed_date_str=request.seed_date,
            player_key=request.player_key,
            turns_survived=request.turns_survived,
            ending_key=request.ending_key,
            choices=[c.model_dump() for c in request.choices],
        )
        return {"status": "success", "diagnostic": diagnostic}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record run result: {e}",
        ) from e


@router.post("/public/diagnostic-report")
async def post_public_diagnostic_report(request: DiagnosticReportRequest) -> dict[str, Any]:
    """Generate dynamic Swiss PDF diagnostic report via briefing_renderer and capture Inbound lead."""
    try:
        from ..services.reigns_deck_service import get_reigns_deck_service

        return await get_reigns_deck_service().generate_diagnostic_report_and_lead(
            email=request.email,
            company_name=request.company_name,
            turns_survived=request.turns_survived,
            ending_key=request.ending_key,
            choices=[c.model_dump() for c in request.choices],
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate diagnostic report: {e}",
        ) from e

@router.post("/save", response_model=GameSaveResponse)
async def save_game(request: GameSaveRequest, current_user: UserProfileDTO = Depends(get_current_user)) -> GameSaveResponse:
    user_id = str(current_user.id)
    try:
        from ..services.game_service import GameSaveDataDTO, game_service
        await game_service.save_game(user_id=user_id, save_data=cast(GameSaveDataDTO, request.save_data))
        return GameSaveResponse(status="success", message="Game state saved successfully.")
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error: {str(e)}"
        ) from e

@router.get("/load", response_model=GameLoadResponse)
async def load_game(current_user: UserProfileDTO = Depends(get_current_user)) -> GameLoadResponse:
    user_id = str(current_user.id)
    try:
        from ..services.game_service import game_service
        save_data = await game_service.load_game(user_id=user_id)
        if save_data is None:
            return GameLoadResponse(status="not_found", message="No save game found for this user.", save_data=None)
        return GameLoadResponse(status="success", save_data=cast(dict[str, Any], save_data))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error: {str(e)}"
        ) from e
