from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.server.models.auth_models import UserProfileDTO
from src.server.services.log_service import LogDataDTO, log_service
from src.server.utils.sse_manager import sse_manager

from ..auth.dependencies import get_current_user, requires_permission
from ..auth.permissions import MCP_MANAGE, TASK_READ_TEAM
from ..schemas.agent_outputs import LogEntry, RecordGeminiLogResponse, SystemAlert
from ..services.health_service import HealthService, HealthStatusResult
from ..services.scout_ingestion_service import ScoutIngestionResultDTO
from ..services.system_service import ConnectivityLogDTO, SystemSettingDTO


class FallbackStatusDTO(BaseModel):
    active_tier: int = Field(description="The currently active fallback model tier.")
    internet_connected: bool = Field(description="Indicates whether the system has active internet connectivity.")


class AIModelHealthDetailDTO(BaseModel):
    model: str = Field(description="The internal model identifier.")
    agent: str = Field(description="The primary agent using this model.")
    provider: str = Field(description="The API provider for this model.")
    status: str = Field(description="The health status of the model (e.g., 'healthy', 'offline', 'config_missing').")
    error: str | None = Field(default=None, description="Detailed error message if the model is not healthy.")
    latency_ms: float | None = Field(default=None, description="The measured latency in milliseconds, if available.")


class AIModelHealthResponseDTO(BaseModel):
    status: str = Field(description="The overall health status ('healthy', 'degraded', 'unhealthy').")
    models: list[AIModelHealthDetailDTO] = Field(description="A list of health details for specific models.")
    timestamp: str | None = Field(default=None, description="The timestamp of the health check.")
    error: str | None = Field(default=None, description="Detailed error message if the overall check failed.")


router = APIRouter(prefix="/api/system", tags=["System"])


@router.post("/scout/ingest", response_model=ScoutIngestionResultDTO, dependencies=[Depends(requires_permission(MCP_MANAGE))])
async def ingest_scout_reports() -> ScoutIngestionResultDTO:
    """
    Manually triggers ingestion of Twin Scout diagnostic reports into the RAG Knowledge Base.
    Restricted to System Admin.
    """
    from ..services.scout_ingestion_service import scout_ingestion_service

    try:
        return await scout_ingestion_service.ingest_reports()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scout ingestion failed: {str(e)}") from e


@router.get("/health/rag", response_model=HealthStatusResult, dependencies=[Depends(requires_permission(MCP_MANAGE))])
async def get_rag_health_check() -> HealthStatusResult:
    """
    Performs a deep integrity check of the RAG system.
    Restricted to System Admin to prevent probe data pollution.
    """
    service = HealthService()
    return await service.check_rag_integrity()


@router.get("/health/ai", response_model=AIModelHealthResponseDTO, dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def get_ai_model_health() -> AIModelHealthResponseDTO:
    """
    Checks health/latency for critical AI models used by Agents.
    Returns: { "models": [...], "status": "healthy" | "degraded" }
    """
    from ..config.model_ssot import DEFAULT_MODEL_LATENCY_MS, get_target_models
    from ..services.discovery import provider_discovery_service

    # Models to explicitly monitor (Comprehensive Multi-Agent Dependencies)
    TARGET_MODELS = get_target_models()

    try:
        # Get all available models with latency checks
        # This calls the provider APIs
        providers_data = await provider_discovery_service.get_all_available_models()

        results = []
        overall_status = "healthy"

        # Flatten available models list for lookup
        available_models_map = {}
        for _provider, models in providers_data.items():
            for m in models:
                available_models_map[m.name] = m

        # Pre-fetch Google credentials for diagnostics if needed
        from ..services.credential_service import credential_service

        google_key = await credential_service.get_credential("GOOGLE_API_KEY")

        for target in TARGET_MODELS:
            model_info = available_models_map.get(target["id"])
            is_alive = model_info is not None

            status = "healthy"
            error_detail = None

            if not is_alive:
                overall_status = "degraded"
                status = "offline"

                # Diagnostic: Why is it offline?
                if target["provider"] == "google":
                    if not google_key:
                        status = "config_missing"  # Frontend can map this to "No API Key"
                    else:
                        # Check provider health explicitly to get the error message
                        # We use a dummy config as we already have the key
                        health = await provider_discovery_service.check_provider_health(
                            "google", {"api_key": google_key}
                        )
                        if not health.is_available:
                            status = "error"
                            error_detail = health.error_message

            results.append(
                AIModelHealthDetailDTO(
                    model=target["id"],
                    agent=target["agent"],
                    provider=target["provider"],
                    status=status,
                    error=error_detail,
                    latency_ms=getattr(model_info, "latency_ms", None) or (DEFAULT_MODEL_LATENCY_MS if is_alive else None),
                )
            )

        return AIModelHealthResponseDTO(
            status=overall_status,
            models=results
        )

    except Exception as e:
        return AIModelHealthResponseDTO(
            status="unhealthy",
            error=str(e),
            models=[]
        )


@router.get("/logs/connectivity", response_model=list[ConnectivityLogDTO], dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def list_connectivity_logs() -> list[ConnectivityLogDTO]:
    """
    Lists system-level connectivity alerts (404, 429, etc) for Admin monitoring.
    Restricted to System Admin.
    """

    from ..services.system_service import system_service
    return await system_service.list_connectivity_logs()


@router.get("/settings", response_model=list[SystemSettingDTO], dependencies=[Depends(requires_permission(TASK_READ_TEAM))])
async def list_system_settings(category: str | None = None) -> list[SystemSettingDTO]:
    """
    Lists system settings from the database.
    Requires TASK_READ_TEAM scope.
    """
    from ..services.system_service import system_service
    return await system_service.list_system_settings(category=category)


@router.patch("/settings/{key}", response_model=SystemSettingDTO, dependencies=[Depends(requires_permission(MCP_MANAGE))])
async def update_system_setting(
    key: str, request: dict[str, Any], current_user: UserProfileDTO = Depends(get_current_user)
) -> SystemSettingDTO:
    """
    Updates a specific system setting and records the change in the audit trail.
    Restricted to System Admin via MCP_MANAGE scope.
    """
    new_value = request.get("value")
    description = request.get("description")

    if new_value is None:
        raise HTTPException(status_code=400, detail="Setting value is required")

    from ..services.system_service import system_service
    try:
        return await system_service.update_system_setting(
            key=key,
            new_value=str(new_value),
            description=description,
            user_name=current_user.name or "System"
        )
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/fallback/status", dependencies=[Depends(requires_permission(TASK_READ_TEAM))], response_model=FallbackStatusDTO)
async def get_fallback_status() -> FallbackStatusDTO:
    """
    Returns the currently active fallback model tier and internet connectivity status.
    Requires TASK_READ_TEAM permission.
    """
    from ..services.credential_service import credential_service
    active_tier = credential_service.get_active_tier()

    # Check internet connectivity
    internet_connected = False
    try:
        import socket

        from ..config.model_ssot import DEFAULT_NETWORK_CHECK_IP
        from ..services.settings_service import SettingsService
        # Attempt to establish a lightweight connection to a public DNS
        socket.setdefaulttimeout(1.5)
        check_ip = SettingsService().get_setting("NETWORK_CHECK_IP", DEFAULT_NETWORK_CHECK_IP)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((check_ip, 53))
        internet_connected = True
    except Exception:
        pass

    return FallbackStatusDTO(
        active_tier=active_tier,
        internet_connected=internet_connected
    )


sse_router = APIRouter(prefix="/api/sse", tags=["sse"])
log_router = APIRouter(prefix="/api/logs", tags=["logs"])


@sse_router.get("/tasks")
async def task_stream() -> Any:
    """SSE stream for task status updates."""
    subscriber_id, queue = await sse_manager.subscribe()
    return StreamingResponse(
        sse_manager.event_generator(subscriber_id, queue),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@log_router.post("/record-gemini-log", status_code=status.HTTP_201_CREATED, response_model=RecordGeminiLogResponse)
async def record_gemini_log(
    log_data: dict[str, Any], current_user: UserProfileDTO = Depends(get_current_user)
) -> RecordGeminiLogResponse:
    """Logs an AI interaction. Available to all authenticated users/agents."""
    dto_data = cast(LogDataDTO, log_data)
    result = await log_service.record_interaction(str(current_user.id), dto_data)

    log_entry = LogEntry(**result["log"]) if "log" in result else None
    return RecordGeminiLogResponse(log=log_entry, error=result.get("error"))


@log_router.get("/alerts", response_model=list[SystemAlert])
async def get_system_alerts(current_user: dict = Depends(requires_permission(TASK_READ_TEAM))) -> list[SystemAlert]:
    """Charlie checks for system alerts and operational errors. Requires Manager visibility."""
    alerts = await log_service.get_active_alerts()
    return [SystemAlert.model_validate(a) for a in alerts]
