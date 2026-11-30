import traceback

from fastapi import Request
from fastapi.responses import JSONResponse

from src.server.config.logfire_config import api_logger

from .app_state import app_state
from .health import check_system_health
from .lifespan import lifespan


async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Global exception handler to capture all unhandled exceptions and return standardized JSON."""
    api_logger.error(f"🔥 Global Crash on {request.url.path}: {str(exc)}")
    api_logger.error(traceback.format_exc())
    return JSONResponse(
        status_code=500,
        content={"message": "Internal Server Error", "detail": str(exc)},
    )


__all__ = [
    "app_state",
    "global_exception_handler",
    "check_system_health",
    "lifespan",
]
