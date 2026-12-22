# python/src/server/auth/dependencies.py

import asyncio
import base64
import hashlib
import json
import sys
import time
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..models.auth_models import UserProfileDTO
from ..services.profile_service import ProfileService
from .internal_auth import (
    INTERNAL_ACTOR_ID,
    INTERNAL_EXTRA_PERMISSIONS,
    INTERNAL_HEADER,
    internal_actor,
    internal_header_decision,
    internal_route_allowed,
)
from .utils import get_user_from_token

# Security scheme for OpenAPI docs
security = HTTPBearer()
security_optional = HTTPBearer(auto_error=False)


async def get_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security_optional)],
) -> str:
    """Extracts the Bearer token from the Authorization header.

    A present internal header is allowed through without a bearer so MCP can
    authenticate with X-Archon-Internal-Token alone. When neither credential is
    present, the response is 401 with WWW-Authenticate: Bearer.
    """
    if credentials is not None:
        return str(credentials.credentials)
    if request.headers.get(INTERNAL_HEADER) is not None:
        return ""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_token_optional(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security_optional)],
) -> str | None:
    """Extracts the Bearer token if present, otherwise returns None."""
    if not credentials:
        return None
    return str(credentials.credentials)


_AUTH_CACHE_TTL_SECONDS = 30.0
_AUTH_USER_CACHE: dict[str, tuple[float, UserProfileDTO]] = {}
_AUTH_INFLIGHT: dict[tuple[int, str], asyncio.Future[UserProfileDTO]] = {}


def _cache_enabled() -> bool:
    return "pytest" not in sys.modules


def _extract_unverified_jwt_sub(token: str) -> str | None:
    """Extract JWT 'sub' strictly as a read-only prefetch hint (never trusted for auth)."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload_b64 = parts[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        sub = payload.get("sub") if isinstance(payload, dict) else None
        return str(sub) if isinstance(sub, str) and sub.strip() else None
    except Exception:
        return None


def _fetch_profile_sync(user_id: str) -> tuple[bool, Any]:
    return ProfileService().get_profile(user_id)


async def _resolve_user_profile(token: str, cache_key: str) -> UserProfileDTO:
    # 1. Verify Identity (Authentication) in parallel with read-only Profile prefetch.
    # The prefetched profile is discarded unless Supabase Auth verifies the token AND
    # auth_user.id matches the hinted 'sub'.
    hint_sub = _extract_unverified_jwt_sub(token)
    profile_outcome: Any = None
    if hint_sub:
        auth_outcome, profile_outcome = await asyncio.gather(
            get_user_from_token(token),
            asyncio.to_thread(_fetch_profile_sync, hint_sub),
            return_exceptions=True,
        )
        if isinstance(auth_outcome, BaseException):
            raise auth_outcome
        auth_user = auth_outcome
    else:
        auth_user = await get_user_from_token(token)

    if not auth_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = auth_user.id

    # 2. Retrieve Context (Authorization)
    # We need the Role from the 'profiles' table, not just the Auth user
    try:
        if hint_sub and user_id == hint_sub:
            if isinstance(profile_outcome, BaseException):
                raise profile_outcome
            success, profile = profile_outcome
        else:
            success, profile = await asyncio.to_thread(_fetch_profile_sync, user_id)
        if success and profile:
            resolved: UserProfileDTO | None = None
            if isinstance(profile, dict):
                resolved = UserProfileDTO(**profile)
            elif isinstance(profile, UserProfileDTO):
                resolved = profile
            if resolved is not None:
                if cache_key and _cache_enabled():
                    _AUTH_USER_CACHE[cache_key] = (time.monotonic(), resolved)
                return resolved
    except Exception as e:
        import logging

        logging.getLogger(__name__).warning(f"⚠️ Profile fetch failed for {user_id}: {e}. Falling back to metadata.")

    # Fallback: If profile doesn't exist yet, never trust user-controlled user_metadata.role.
    # Fail-safe to the lowest privilege role ("employee") to prevent privilege escalation.
    import logging

    logging.getLogger(__name__).warning(
        f"⚠️ Security: No profile found for user {user_id}; assigning lowest privilege role 'employee'."
    )
    fallback_dto = UserProfileDTO(
        id=user_id, email=getattr(auth_user, "email", "system@archon.com") or "system@archon.com", role="employee"
    )
    if cache_key and _cache_enabled():
        _AUTH_USER_CACHE[cache_key] = (time.monotonic(), fallback_dto)
    return fallback_dto


async def get_current_user(request: Request, token: Annotated[str, Depends(get_token)]) -> UserProfileDTO:
    """
    Validates the token and retrieves the full user profile (including Role) from the database.
    This is the SSOT for "Who is this user?".
    """
    # MCP service calls present X-Archon-Internal-Token and no user session.
    decision = internal_header_decision(request.headers.get(INTERNAL_HEADER))
    if decision == "rejected":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if decision == "accepted":
        if not internal_route_allowed(request.method, request.url.path):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Internal credential is not permitted for this route",
            )
        return internal_actor()

    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
    if cache_key and _cache_enabled():
        cached = _AUTH_USER_CACHE.get(cache_key)
        if cached and (time.monotonic() - cached[0]) < _AUTH_CACHE_TTL_SECONDS:
            return cached[1]
        loop = asyncio.get_running_loop()
        inflight_key = (id(loop), cache_key)
        inflight = _AUTH_INFLIGHT.get(inflight_key)
        if inflight is not None:
            return await asyncio.shield(inflight)
        fut: asyncio.Future[UserProfileDTO] = loop.create_future()
        _AUTH_INFLIGHT[inflight_key] = fut
        try:
            result = await _resolve_user_profile(token, cache_key)
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            raise
        else:
            if not fut.done():
                fut.set_result(result)
            return result
        finally:
            _AUTH_INFLIGHT.pop(inflight_key, None)

    return await _resolve_user_profile(token, cache_key)


async def get_current_user_optional(
    request: Request,
    token: Annotated[str | None, Depends(get_token_optional)],
) -> UserProfileDTO | None:
    """
    Validates the token and retrieves the profile if a token is provided.
    If no token is provided, or the token is invalid, returns None instead of raising 401.
    Useful for endpoints that have public fallback behavior (e.g. public settings).
    """
    if not token and request.headers.get(INTERNAL_HEADER) is None:
        return None

    try:
        # We reuse get_current_user logic but catch the 401 to return None
        return await get_current_user(request, token or "")
    except HTTPException as e:
        if e.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise e


async def get_current_admin(current_user: Annotated[UserProfileDTO, Depends(get_current_user)]) -> UserProfileDTO:
    """Dependency that enforces Admin role and returns the user object."""
    from ..services.shared_constants import RoleEnum

    role = current_user.role.lower()
    if role not in [RoleEnum.ADMIN, RoleEnum.SYSTEM_ADMIN]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return current_user


async def verify_admin_role(current_user: Annotated[UserProfileDTO, Depends(get_current_user)]) -> bool:
    """Secure boolean-style dependency for Admin enforcement via JWT."""
    from ..services.shared_constants import RoleEnum

    role = current_user.role.lower()
    if role not in [RoleEnum.ADMIN, RoleEnum.SYSTEM_ADMIN]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return True


async def verify_manager_role(current_user: Annotated[UserProfileDTO, Depends(get_current_user)]) -> bool:
    """Secure dependency ensuring the user is at least a Manager or Admin."""
    from ..services.shared_constants import RoleEnum

    role = current_user.role.lower()
    if role not in [RoleEnum.ADMIN, RoleEnum.SYSTEM_ADMIN, RoleEnum.MANAGER]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Manager privileges or higher required")
    return True


async def get_current_user_id(current_user: Annotated[UserProfileDTO, Depends(get_current_user)]) -> str:
    """Extracts the user ID from the current authenticated user."""
    return current_user.id


async def get_propose_change_service() -> Any:
    """Dependency that provides an instance of ProposeChangeService."""
    from ..services.propose_change_service import ProposeChangeService

    return ProposeChangeService()


def requires_permission(permission: str) -> Any:
    """
    Factory for creating a dependency that checks if the user has a specific permission.
    Usage: @router.get("/", dependencies=[Depends(requires_permission(TASK_CREATE))])
    """

    async def permission_checker(current_user: Annotated[UserProfileDTO, Depends(get_current_user)]) -> UserProfileDTO:
        from ..services.rbac_service import RBACService

        role = current_user.role.lower()
        if current_user.id == INTERNAL_ACTOR_ID and permission in INTERNAL_EXTRA_PERMISSIONS:
            return current_user
        # Phase 4.6.31: Switch to Dynamic RBAC Matrix via RBACService
        user_permissions = await RBACService().get_role_permissions(role)

        import logging

        logger = logging.getLogger(__name__)
        logger.debug(f"🛡️ [RBAC Check] User: {current_user.email} | Role: {role} | Checking: {permission}")
        logger.debug(f"🔑 [RBAC Matrix] Available for {role}: {user_permissions}")

        if permission not in user_permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: User with role '{role}' lacks '{permission}'",
            )
        return current_user

    return permission_checker
