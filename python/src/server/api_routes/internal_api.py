"""
Internal API endpoints for inter-service communication.

These endpoints are meant to be called only by other services in the Archon system,
not by external clients. They provide internal functionality like credential sharing.
"""

import logging
import uuid
from typing import Any

import aiofiles
import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..auth.internal_auth import INTERNAL_HEADER, internal_header_decision
from ..schemas.api_common import LeadsIngestRequest, LeadsIngestResponse
from ..services.credential_service import credential_service

logger = logging.getLogger(__name__)

# Create router with internal prefix
router = APIRouter(prefix="/internal", tags=["internal"])


def is_internal_request(request: Request) -> bool:
    """
    Check if a request is coming from within the internal network.
    This is a basic security check for internal API endpoints.
    """
    client_host = request.client.host if request.client else "unknown"

    # Allow requests from localhost/127.0.0.1
    if client_host in ("127.0.0.1", "localhost", "::1", "testclient"): # 合法
        return True

    # Allow requests from Docker internal network (typically 172.x.x.x)
    if client_host.startswith("172."):
        return True

    # Check for X-Internal-Key header (used for inter-service auth)
    from src.server.services.settings_service import SettingsService
    settings = SettingsService()
    internal_key = settings.get_setting("ARCHON_INTERNAL_KEY")
    request_key = request.headers.get("X-Internal-Key")
    if internal_key and request_key == internal_key:
        return True

    return False


class TriggerCronResponse(BaseModel):
    status: str = Field(description="The status of the triggered action")
    jobs: int = Field(description="The number of jobs triggered")
    job_id: str | None = Field(None, description="The ID of the triggered job, if a specific job was triggered")

class TokenUsageResponse(BaseModel):
    success: bool = Field(True, description="Indicates whether token usage was logged successfully")

class AgentCredentialsResponse(BaseModel):
    OPENAI_API_KEY: str | None = Field(None, description="OpenAI API key")
    GEMINI_API_KEY: str | None = Field(None, description="Gemini API key")
    GOOGLE_API_KEY: str | None = Field(None, description="Google API key")
    ANTHROPIC_API_KEY: str | None = Field(None, description="Anthropic API key")
    LOGFIRE_TOKEN: str | None = Field(None, description="Logfire token")
    AGENT_RATE_LIMIT_ENABLED: str | None = Field(None, description="Agent rate limit enabled setting")
    AGENT_MAX_RETRIES: str | None = Field(None, description="Agent max retries setting")
    MCP_SERVICE_URL: str | None = Field(None, description="MCP service URL")
    LOG_LEVEL: str | None = Field(None, description="Log level setting")
    SUPERVISOR_AGENT_MODEL: str = Field(description="Supervisor agent model")
    WORKER_AGENT_MODEL: str = Field(description="Worker agent model")
    DOCUMENT_AGENT_MODEL: str = Field(description="Document agent model")
    RAG_AGENT_MODEL: str = Field(description="RAG agent model")

class MCPCredentialsResponse(BaseModel):
    LOG_LEVEL: str | None = Field(None, description="Log level setting")

class TokenUsagePayload(BaseModel):
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    context_type: str = "agentic_workflow"


@router.post("/stats/token-usage", response_model=TokenUsageResponse)
async def log_token_usage(payload: TokenUsagePayload, request: Request) -> TokenUsageResponse:
    """
    Internal endpoint to log token usage from agents service.
    Phase 5.4: Fix Token Logging Gap.
    """
    if not is_internal_request(request):
        client_host = request.client.host if request.client else "unknown"
        logger.warning(f"Unauthorized access to internal token-usage from {client_host}")
        raise HTTPException(status_code=403, detail="Access forbidden")

    try:
        from ..services.token_usage_service import TokenUsageService

        await TokenUsageService.log_usage(
            request_id=str(uuid.uuid4()),
            model=payload.model,
            provider=payload.provider,
            input_tokens=payload.input_tokens,
            output_tokens=payload.output_tokens,
            context_type=payload.context_type,
        )
        return TokenUsageResponse(success=True)
    except Exception as e:
        logger.error(f"Error logging token usage: {e}")
        raise HTTPException(status_code=500, detail="Failed to log token usage") from e


@router.get("/credentials/agents", response_model=AgentCredentialsResponse)
async def get_agent_credentials(request: Request) -> AgentCredentialsResponse:
    """
    Get credentials needed by the agents service.
    """
    # Check if request is from internal source
    if not is_internal_request(request):
        client_host = request.client.host if request.client else "unknown"
        logger.warning(f"Unauthorized access to internal credentials from {client_host}")
        raise HTTPException(status_code=403, detail="Access forbidden")

    try:
        from ..config.model_ssot import SYSTEM_MODELS
        from ..schemas.settings import NetworkConfig
        from ..services.settings_service import SettingsService
        try:
            net_config = NetworkConfig.model_validate(SettingsService().get_all_settings())
            mcp_default = net_config.mcp_service_url
        except Exception:
            mcp_default = NetworkConfig().mcp_service_url

        credentials = {
            "OPENAI_API_KEY": await credential_service.get_credential("OPENAI_API_KEY"),
            "GEMINI_API_KEY": await credential_service.get_credential("GEMINI_API_KEY"),
            "GOOGLE_API_KEY": await credential_service.get_credential("GOOGLE_API_KEY"),
            "ANTHROPIC_API_KEY": await credential_service.get_credential("ANTHROPIC_API_KEY"),
            "LOGFIRE_TOKEN": await credential_service.get_credential("LOGFIRE_TOKEN"),
            "AGENT_RATE_LIMIT_ENABLED": await credential_service.get_credential(
                "AGENT_RATE_LIMIT_ENABLED", default="true"
            ),
            "AGENT_MAX_RETRIES": await credential_service.get_credential("AGENT_MAX_RETRIES", default="3"),
            "MCP_SERVICE_URL": await credential_service.get_credential(
                "MCP_SERVICE_URL", default=mcp_default
            ),
            "LOG_LEVEL": await credential_service.get_credential("LOG_LEVEL", default="INFO"),
            # Phase 5.4.5: Global Model SSOT Hardening
            "SUPERVISOR_AGENT_MODEL": SYSTEM_MODELS.get("SUPERVISOR_MODEL", SYSTEM_MODELS["DEFAULT_PRO"]).split("/")[-1],
            "WORKER_AGENT_MODEL": SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1],
            "DOCUMENT_AGENT_MODEL": SYSTEM_MODELS["DEFAULT_PRO"].split("/")[-1],
            "RAG_AGENT_MODEL": SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1],
        }

        logger.info(
            f"Provided credentials to agents service from {request.client.host if request.client else 'unknown'}"
        )
        return AgentCredentialsResponse(**credentials)

    except Exception as e:
        logger.error(f"Error retrieving agent credentials: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve credentials") from e


@router.get("/credentials/mcp", response_model=MCPCredentialsResponse)
async def get_mcp_credentials(request: Request) -> MCPCredentialsResponse:
    """
    Get credentials needed by the MCP service.
    """
    # Check if request is from internal source
    if not is_internal_request(request):
        client_host = request.client.host if request.client else "unknown"
        logger.warning(f"Unauthorized access to internal credentials from {client_host}")
        raise HTTPException(status_code=403, detail="Access forbidden")

    try:
        credentials = {
            "LOG_LEVEL": await credential_service.get_credential("LOG_LEVEL", default="INFO"),
        }

        logger.info(f"Provided credentials to MCP service from {request.client.host if request.client else 'unknown'}")
        return MCPCredentialsResponse(**credentials)

    except Exception as e:
        logger.error(f"Error retrieving MCP credentials: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve credentials") from e


# ... inside the file later ...

@router.post("/cron/trigger", response_model=TriggerCronResponse)
async def trigger_cron_jobs(
    request: Request,
    background_tasks: BackgroundTasks,
    api_key: str | None = None,
    job_id: str | None = Query(None, description="Trigger a specific job by its ID. If omitted, triggers all.")
) -> TriggerCronResponse:
    """
    Webhook to trigger scheduler jobs externally.
    Allows execution via internal IP or matching ARCHON_CRON_SECRET.
    Phase 5.1.15: Added support for single job triggering.
    """
    is_internal = is_internal_request(request)
    from src.server.services.settings_service import SettingsService
    settings = SettingsService()
    valid_api_key = settings.get_setting("ARCHON_CRON_SECRET")

    if not is_internal:
        if not valid_api_key or api_key != valid_api_key:
            auth_header = request.headers.get("Authorization")
            if not auth_header or auth_header != f"Bearer {valid_api_key}":
                logger.warning("Unauthorized access to trigger-jobs")
                raise HTTPException(status_code=403, detail="Access forbidden")

    try:
        from ..services.scheduler_service import scheduler_service

        job_map = {
            "system_probe": scheduler_service._run_system_probe,
            "log_patrol": scheduler_service._run_log_patrol,
            "task_dispatcher": scheduler_service._run_task_dispatcher,
            "model_verification": scheduler_service._run_model_verification,
            "system_probe_cleanup": scheduler_service._cleanup_system_probes,
            "alice_auto_fetch": scheduler_service._run_auto_fetch_leads,
            "bob_market_report": scheduler_service._run_market_report,
            "prune_stale_leads": scheduler_service._run_prune_stale_leads,
            "token_analysis": scheduler_service._analyze_token_usage,
            "business_sentinel": scheduler_service._run_business_sentinel,
            "daily_executive_summary": scheduler_service._run_daily_executive_summary,
            "tech_debt_audit": scheduler_service._run_tech_debt_audit,
            "api_deprecation_scan": scheduler_service._run_api_deprecation_scan,
            "meta_twin_audit": scheduler_service._run_meta_twin_audit,
            "monthly_agent_rules_compaction": scheduler_service._run_monthly_agent_rules_compaction,
        }

        if job_id:
            if job_id not in job_map:
                raise HTTPException(status_code=400, detail=f"Unknown job_id: {job_id}")
            background_tasks.add_task(job_map[job_id])
            return TriggerCronResponse(status="triggered", jobs=1, job_id=job_id)
        else:
            # Add all jobs to FastAPI BackgroundTasks for manual concurrent triggering
            for func in job_map.values():
                background_tasks.add_task(func)

            return TriggerCronResponse(status="triggered", jobs=len(job_map), job_id=None)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error triggering cron jobs: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to trigger cron jobs") from e


# --- David's Self-Evolution Endpoints (Phase 5.1.3) ---


@router.get("/david/read")
async def david_read_file(request: Request, path: str) -> str:
    """
    Internal endpoint for David to read codebase files.
    """
    if not is_internal_request(request):
        raise HTTPException(status_code=403, detail="Access forbidden")

    if ".." in path or path.startswith("/"):
        raise HTTPException(status_code=400, detail="Invalid path")

    try:
        async with aiofiles.open(path, encoding="utf-8") as f:
            return await f.read()
    except Exception as e:
        logger.error(f"Internal Read: Failed to read {path}: {e}")
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/david/propose")
async def david_create_proposal(request: Request, payload: dict[str, Any]) -> Any:
    """
    Internal endpoint for David to submit code change proposals.
    """
    if not is_internal_request(request):
        raise HTTPException(status_code=403, detail="Access forbidden")

    from ..services.propose_change_service import ProposeChangeService

    service = ProposeChangeService()

    file_path = payload.get("file_path")
    new_content = payload.get("new_content")
    summary = payload.get("summary", "AI Generated Fix")

    if not file_path or new_content is None:
        raise HTTPException(status_code=400, detail="Missing file_path or new_content")

    res = await service.create_file_proposal(
        file_path=file_path,
        new_content=new_content,
        summary=summary,
        user_id=None,  # David is a system agent
    )
    return res


internal_llm_router = APIRouter(prefix="/internal/llm", tags=["internal_llm"])


@internal_llm_router.post("/gemini/v1beta/{path:path}")
async def proxy_gemini_v1beta(path: str, request: Request) -> Response:
    """Transparent proxy for Gemini API to enforce centralized Rate Limiting."""
    body = await request.body()
    estimated_tokens = max(100, len(body) // 4)

    from ..services.threading_service import get_threading_service

    threading_service = get_threading_service()
    async with threading_service.rate_limited_operation(estimated_tokens=estimated_tokens):
        headers = dict(request.headers)
        headers.pop("host", None)

        if "x-goog-api-key" not in headers:
            from ..services.settings_service import SettingsService

            api_key = SettingsService().get_setting("GEMINI_API_KEY")
            if api_key:
                headers["x-goog-api-key"] = api_key

        target_url = f"https://generativelanguage.googleapis.com/v1beta/{path}"
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.post(target_url, content=body, headers=headers, timeout=120.0)
                excluded_headers = ["content-encoding", "content-length", "transfer-encoding", "connection"]
                resp_headers = {k: v for k, v in resp.headers.items() if k.lower() not in excluded_headers}
                return Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)
            except httpx.RequestError as exc:
                logger.error(f"LLM Gateway Network Error: {exc}")
                raise HTTPException(status_code=502, detail=f"Bad Gateway: {str(exc)}") from exc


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
    """Receive raw job listings from an edge harvester (e.g. Grok Cloud VM) and run Gemini lead triage."""
    from ..services.job_board_service import JobBoardService

    saved_count = await JobBoardService().identify_leads_and_save(payload.jobs)
    return LeadsIngestResponse(status="success", received=len(payload.jobs), saved=saved_count)
