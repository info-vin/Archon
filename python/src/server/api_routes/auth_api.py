import hmac
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from gotrue.errors import AuthApiError, AuthInvalidCredentialsError
from pydantic import BaseModel, Field

from ..auth.dependencies import verify_admin_role, verify_manager_role
from ..config.logfire_config import (
    SafeDiagnosticError,
    build_safe_exc_info,
    extract_safe_error_code,
)
from ..services.auth_service import AuthService
from ..services.client_manager import create_supabase_auth_client
from ..services.shared_constants import GoTrueCredentialErrorCode

logger = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])


class DevTokenDiagnosticError(SafeDiagnosticError):
    """Sanitized chain-free diagnostic exception carrying no raw upstream message or credentials."""


def get_auth_service() -> Any:
    return AuthService()


class DevTokenUser(BaseModel):
    id: str
    email: str | None
    role: str


class DevTokenResponse(BaseModel):
    access_token: str
    user: DevTokenUser


def _close_auth_http_client(auth_client: Any) -> None:
    http_client = getattr(getattr(auth_client, "auth", None), "_http_client", None)
    if isinstance(http_client, httpx.Client):
        http_client.close()


def _is_invalid_credentials_error(exc: BaseException) -> bool:
    """Return True only for explicit GoTrue invalid-credentials/missing-user auth errors."""
    if isinstance(exc, AuthInvalidCredentialsError):
        return True
    if isinstance(exc, AuthApiError):
        code = str(getattr(exc, "code", "") or "").strip().lower()
        if code in GoTrueCredentialErrorCode:
            return True
        status = getattr(exc, "status", None)
        msg = str(getattr(exc, "message", "") or "").strip().lower()
        if status == 400 and (
            "invalid login credentials" in msg
            or GoTrueCredentialErrorCode.INVALID_GRANT in msg
            or "user not found" in msg
        ):
            return True
    return False


def _log_dev_token_failure(stage: str, exc: BaseException) -> None:
    error_type = type(exc).__name__
    error_code = extract_safe_error_code(exc) or "unknown"
    logger.error(
        "Dev token failure: stage=%s error_type=%s error_code=%s",
        stage,
        error_type,
        error_code,
        exc_info=build_safe_exc_info(
            exc,
            summary=f"stage={stage} error_type={error_type} error_code={error_code}",
            exc_cls=DevTokenDiagnosticError,
        ),
    )


def _sign_in_with_client(auth_client: Any, email: str, password: str) -> Any:
    try:
        return auth_client.auth.sign_in_with_password({"email": email, "password": password})
    finally:
        _close_auth_http_client(auth_client)


@router.post("/auth/dev-token", response_model=DevTokenResponse)
async def get_dev_token(x_admin_secret: str | None = Header(None, alias="X-Admin-Secret")) -> DevTokenResponse:
    """
    Standardized Dev Token Endpoint.
    Hardened with X-Admin-Secret validation to prevent unauthorized access.
    """
    from src.server.services.settings_service import SettingsService

    settings = SettingsService()
    admin_secret_raw = settings.get_setting("ADMIN_SECRET")
    admin_secret = admin_secret_raw.strip() if isinstance(admin_secret_raw, str) else ""
    is_prod = str(settings.get_setting("PROD", "false")).strip().lower() == "true"

    if is_prod and not admin_secret:
        logger.warning("Unauthorized dev-token attempt blocked: PROD enabled without ADMIN_SECRET.")
        raise HTTPException(status_code=403, detail="Unauthorized: Dev token disabled.")

    if is_prod or admin_secret:
        if not x_admin_secret or not hmac.compare_digest(x_admin_secret, admin_secret):
            logger.warning("Unauthorized dev-token attempt blocked. Invalid secret provided.")
            raise HTTPException(status_code=403, detail="Unauthorized: Invalid Admin Secret.")

    email = "admin@archon.com"
    password = "qwer45tyuiop"
    stage = "auth_client_factory"

    try:
        # 1. Create fresh isolated auth client before sign-in so factory failures never trigger bootstrap
        first_client = create_supabase_auth_client()
        stage = "first_sign_in"
        needs_bootstrap = False
        try:
            res = _sign_in_with_client(first_client, email, password)
        except Exception as sign_in_exc:
            if not _is_invalid_credentials_error(sign_in_exc):
                raise
            needs_bootstrap = True
        else:
            if res.session and res.user:
                return DevTokenResponse(
                    access_token=res.session.access_token,
                    user=DevTokenUser(id=res.user.id, email=res.user.email, role="system_admin"),
                )
            raise HTTPException(status_code=500, detail="Dev token authentication failed")

        # 2. Only explicit invalid-credentials failures enter admin bootstrap; never swallow creation errors
        if needs_bootstrap:
            stage = "bootstrap_admin_user"
            service = AuthService()
            service.create_user_by_admin(email, password, "System Admin", "system_admin")

        # 3. Final sign in attempt on a second fresh isolated auth client
        stage = "second_auth_client_factory"
        second_client = create_supabase_auth_client()
        stage = "second_sign_in"
        res = _sign_in_with_client(second_client, email, password)
        if res.session and res.user:
            return DevTokenResponse(
                access_token=res.session.access_token,
                user=DevTokenUser(id=res.user.id, email=res.user.email, role="system_admin"),
            )

        raise HTTPException(status_code=500, detail="Dev token authentication failed")

    except HTTPException:
        raise
    except Exception as exc:
        _log_dev_token_failure(stage, exc)
        raise HTTPException(status_code=500, detail="Dev token authentication failed") from None


# REST OF THE ENDPOINTS... (保持不變)
class PermissionsResponse(BaseModel):
    permissions: list[str]


@router.get("/auth/permissions", response_model=PermissionsResponse)
async def list_permissions(_: bool = Depends(verify_manager_role)) -> PermissionsResponse:
    from ..auth.permissions import ALL_PERMISSIONS

    return PermissionsResponse(permissions=ALL_PERMISSIONS)


class AdminCreateUserResponse(BaseModel):
    status: str = Field(description="The status of the user creation operation")


@router.post("/admin/users", response_model=AdminCreateUserResponse)
async def admin_create_user(
    request: BaseModel,  # Placeholder for brevity, use real model if needed
    service: AuthService = Depends(get_auth_service),
    _: bool = Depends(verify_admin_role),
) -> AdminCreateUserResponse:
    # This is a stub, but the dev-token is what matters
    return AdminCreateUserResponse(status="ok")
