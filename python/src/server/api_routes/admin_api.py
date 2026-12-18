from typing import Any

import aiofiles
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from src.server.models.auth_models import UserProfileDTO

from ..auth.dependencies import (
    get_current_user,
    verify_admin_role,
    verify_manager_role,
)
from ..config.logfire_config import get_logger
from ..services.admin_service import admin_service
from ..services.agent_service import agent_service
from ..services.shared_constants import RoleEnum

logger = get_logger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AdminLogResponse(BaseModel):
    id: str | None = Field(None, description="Unique log identifier")
    source: str | None = Field(None, description="Log source component")
    level: str | None = Field(None, description="Log severity level")
    message: str | None = Field(None, description="Log entry message")
    details: dict[str, Any] | None = Field(None, description="Additional structured log metadata")
    created_at: str | None = Field(None, description="ISO timestamp when log was created")
    type: str | None = Field(None, description="Type/category of log entry")


class UsersListResponse(BaseModel):
    profiles: list[UserProfileDTO] = Field(description="List of user profiles")


class TriggerJobResponse(BaseModel):
    status: str = Field(..., description="Job execution trigger status")
    job_id: str = Field(..., description="The ID of the triggered job")


class AdminDocumentVersionItem(BaseModel):
    id: str | None = Field(default=None, description="Version ID")
    document_id: str | None = Field(default=None, description="Associated document ID")
    created_by: str | None = Field(default=None, description="User ID who created version")
    change_type: str | None = Field(default=None, description="Type of document change")
    field_name: str | None = Field(default=None, description="Document field name")
    old_value: str | None = Field(default=None, description="Old field value before change")
    new_value: str | None = Field(default=None, description="New field value after change")
    change_summary: str | None = Field(default=None, description="Summary of changes in version")
    version_number: int | None = Field(default=None, description="Version sequence number")
    created_at: str | None = Field(default=None, description="Creation timestamp ISO string")
    project_id: str | None = Field(default=None, description="Associated project ID")
    task_id: str | None = Field(default=None, description="Associated task ID")
    content: dict[str, Any] | None = Field(default=None, description="Document snapshot content")
    status: str | None = Field(default=None, description="Status of the version entry")


class AdminDocumentVersionsResponse(BaseModel):
    versions: list[AdminDocumentVersionItem] = Field(description="List of historical document versions")


@router.post("/scheduler/job/{job_id}/run", dependencies=[Depends(verify_manager_role)], response_model=TriggerJobResponse)
async def trigger_scheduler_job(
    job_id: str, background_tasks: BackgroundTasks, current_user: UserProfileDTO = Depends(get_current_user)
) -> TriggerJobResponse:
    """
    Phase 5.1.15: Manually trigger a specific Clockwork job from the Admin UI.
    Requires Manager or Admin role.
    """
    from ..services.scheduler_service import SchedulerService, scheduler_service

    job_map = SchedulerService.build_manual_job_map(scheduler_service)

    if job_id not in job_map:
        raise HTTPException(status_code=400, detail=f"Unknown job_id: {job_id}")

    background_tasks.add_task(job_map[job_id])
    logger.info(f"Admin {current_user.email} manually triggered Clockwork job: {job_id}")
    return TriggerJobResponse(status="triggered", job_id=job_id)


@router.post("/upload")
async def admin_upload_file(
    file: UploadFile = File(...),
    knowledge_type: str = Form("technical"),
    tags: str = Form("[]"),
    current_user: UserProfileDTO = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Compatibility endpoint for enduser-ui-fe upload feature.
    Delegates to the standard document upload logic.
    """
    from .knowledge.upload import upload_document

    return await upload_document(file=file, knowledge_type=knowledge_type, tags=tags, current_user=current_user)


class UpdateRoleRequest(BaseModel):
    role: str


class DiagnoseRequest(BaseModel):
    file_path: str = Field(..., description="Path to the file to diagnose")


class DiagnoseResponse(BaseModel):
    file_path: str | None = Field(None, description="Path to the diagnosed file")
    line_count: int | None = Field(None, description="Number of lines in the file")
    has_direct_sql: bool | None = Field(None, description="Whether direct SQL calls were detected")
    severity_level: int | None = Field(None, description="Severity grade (1=Green, 2=Yellow, 3=Red)")
    advice: str | None = Field(None, description="Diagnostic advice or refactoring recommendation")
    timestamp: str | None = Field(None, description="Diagnostic trace ID or timestamp")
    error: str | None = Field(None, description="Error message if diagnosis failed")


@router.post("/diagnose", dependencies=[Depends(verify_admin_role)], response_model=DiagnoseResponse)
async def diagnose_file(
    request: DiagnoseRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> DiagnoseResponse:
    """
    Triggers a technical debt diagnostic for a specific file (Admin only).
    """
    report = await agent_service.dev_ops.diagnose_file_health(request.file_path)
    return DiagnoseResponse(**report)


@router.get("/david/read", dependencies=[Depends(verify_admin_role)], response_class=Response)
async def david_read_file(
    path: str, current_user: UserProfileDTO = Depends(get_current_user)
) -> Response:
    """
    Allows David Agent to read codebase files for self-evolution (Admin only).
    """
    # Basic security check: ensure the path is within the app directory
    # (The container itself is already limited by Docker mounts)
    if ".." in path or path.startswith("/"):
        raise HTTPException(status_code=400, detail="Invalid path or traversal attempt")

    try:
        async with aiofiles.open(path, encoding="utf-8") as f:
            content = await f.read()
            return Response(content=content, media_type="text/plain")
    except Exception as e:
        logger.error(f"David Read: Failed to read {path}: {e}")
        raise HTTPException(status_code=404, detail=f"File not found or unreadable: {str(e)}") from e


@router.get("/document-versions", response_model=AdminDocumentVersionsResponse)
async def get_document_versions(
    limit: int = 100, current_user: dict = Depends(verify_admin_role)
) -> AdminDocumentVersionsResponse:
    """
    Get document versions for the Admin audit trail.
    """
    try:
        versions = await admin_service.get_document_versions(limit=limit)
        return AdminDocumentVersionsResponse(
            versions=[AdminDocumentVersionItem(**v) for v in versions]
        )
    except Exception as e:
        logger.error(f"Admin API: Failed to fetch document versions: {e}")
        return AdminDocumentVersionsResponse(versions=[])


@router.get("/users", response_model=UsersListResponse)
async def get_users(limit: int = 100, role: str | None = None, current_user: UserProfileDTO = Depends(get_current_user)) -> UsersListResponse:
    """
    Get all users (Admin & Manager).
    """
    user_role = str(current_user.role).lower()
    if user_role not in [RoleEnum.ADMIN, RoleEnum.SYSTEM_ADMIN, RoleEnum.MANAGER]:
        logger.warning(
            f"Admin API: Unauthorized access attempt to /users by {current_user.email} with role {user_role}"
        )
        raise HTTPException(status_code=403, detail="Insufficient permissions to view team members")

    try:
        from typing import cast
        users = await admin_service.get_all_users(limit=limit, role_filter=role)
        return UsersListResponse(profiles=cast(list[UserProfileDTO], users))
    except Exception as e:
        logger.error(f"Admin API: Failed to fetch users: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Database error while fetching users: {str(e)}") from e


class AdminUpdateUserRequest(BaseModel):
    role: str | None = None
    status: str | None = None
    department: str | None = None
    name: str | None = None
    permission_overrides: dict[str, bool] | None = None


class AdminUpdateUserResponse(BaseModel):
    profile: UserProfileDTO


@router.patch("/users/{user_id}", dependencies=[Depends(verify_admin_role)], response_model=AdminUpdateUserResponse)
async def update_admin_user(
    user_id: str, request: AdminUpdateUserRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> AdminUpdateUserResponse:
    """Update user role, status, and permission overrides (Admin only, aligned with FE PATCH /api/admin/users/{id})."""
    from ..services.profile_service import ProfileService

    updates = request.model_dump(exclude_none=True)
    updated_dto: UserProfileDTO | None = None
    if "role" in updates and updates["role"]:
        role_res = await admin_service.update_user_role(
            user_id=user_id, new_role=str(updates.pop("role")), current_admin_email=str(current_user.email)
        )
        updated_dto = UserProfileDTO.model_validate(role_res)
    if updates:
        ok, res = ProfileService().update_profile(user_id, updates)
        if not ok or isinstance(res, str):
            raise HTTPException(status_code=400, detail=str(res))
        updated_dto = res
    if updated_dto is None:
        ok_get, got = ProfileService().get_profile(user_id)
        if not ok_get or not isinstance(got, UserProfileDTO):
            raise HTTPException(status_code=404, detail="User not found")
        updated_dto = got
    return AdminUpdateUserResponse(profile=updated_dto)


@router.patch("/users/{user_id}/role", dependencies=[Depends(verify_admin_role)], response_model=UserProfileDTO)
async def update_user_role(user_id: str, request: UpdateRoleRequest, current_user: UserProfileDTO = Depends(get_current_user)) -> UserProfileDTO:
    """
    Update a user's role (Admin only).
    """
    try:
        email = str(current_user.email)
        updated_user = await admin_service.update_user_role(
            user_id=user_id, new_role=request.role, current_admin_email=email
        )
        return UserProfileDTO.model_validate(updated_user)
    except Exception as e:
        logger.error(f"Admin API: Failed to update role: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


# --- RBAC MATRIX MANAGEMENT (Phase 5.4 / Phase 4.6.31 Dynamic) ---


class RBACRoleUpdate(BaseModel):
    role: str
    permissions: list[str]
    description: str | None = None


class RBACRoleResponse(BaseModel):
    role: str = Field(..., description="The role name")
    permissions: list[str] = Field(..., description="List of permissions assigned to this role")
    description: str | None = Field(None, description="Optional description of the role")


@router.get("/rbac/matrix", dependencies=[Depends(verify_manager_role)], response_model=list[RBACRoleResponse])
async def get_rbac_matrix(current_user: UserProfileDTO = Depends(get_current_user)) -> list[RBACRoleResponse]:
    """Fetch the full role-permission matrix (Managers & Admins)."""
    try:
        data = await admin_service.get_rbac_matrix()
        return [RBACRoleResponse(**role) for role in data]
    except Exception as e:
        logger.error(f"Admin API: Failed to fetch RBAC matrix: {e}")
        raise HTTPException(status_code=500, detail="Internal server error while fetching matrix") from e


@router.post("/rbac/role", dependencies=[Depends(verify_admin_role)], response_model=RBACRoleResponse)
async def update_rbac_role(request: RBACRoleUpdate, current_user: UserProfileDTO = Depends(get_current_user)) -> RBACRoleResponse:
    """Update permissions for a specific role (Admin only)."""
    try:
        data = await admin_service.update_rbac_role(
            role=request.role, permissions=request.permissions, description=request.description
        )
        return RBACRoleResponse(**data)
    except Exception as e:
        logger.error(f"Admin API: Failed to update RBAC role: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


# --- CRAWLER TARGET MANAGEMENT (Phase 1.7 / Phase 4.6.24 Hardened) ---


class CrawlerTargetCreate(BaseModel):
    target_url: str
    max_depth: int = 5
    description: str | None = None


class CrawlerTargetResponse(CrawlerTargetCreate):
    id: str
    department: str | None
    created_at: str


class DeleteCrawlerTargetResponse(BaseModel):
    success: bool = Field(..., description="Indicates whether deletion was successful")


@router.get("/crawler-targets", dependencies=[Depends(verify_manager_role)], response_model=list[CrawlerTargetResponse])
async def list_crawler_targets(current_user: UserProfileDTO = Depends(get_current_user)) -> list[CrawlerTargetResponse]:
    """List specialized crawler targets (Respects Department Isolation)."""
    dept = None
    if current_user.role not in [RoleEnum.ADMIN, RoleEnum.SYSTEM_ADMIN]:
        dept = current_user.department
    from typing import cast
    res = await admin_service.list_crawler_targets(department=dept)
    return cast(list[CrawlerTargetResponse], res)


@router.post("/crawler-targets", dependencies=[Depends(verify_manager_role)], response_model=CrawlerTargetResponse, status_code=201)
async def create_crawler_target(request: CrawlerTargetCreate, current_user: UserProfileDTO = Depends(get_current_user)) -> CrawlerTargetResponse:
    """Add a new target associated with the manager's department."""
    data = request.model_dump()
    data["department"] = current_user.department
    try:
        from typing import cast
        res = await admin_service.create_crawler_target(data)
        return cast(CrawlerTargetResponse, res)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete("/crawler-targets/{target_id}", dependencies=[Depends(verify_manager_role)], response_model=DeleteCrawlerTargetResponse)
async def delete_crawler_target(target_id: str, current_user: UserProfileDTO = Depends(get_current_user)) -> DeleteCrawlerTargetResponse:
    """Remove a target (Protected by DB RLS for Managers)."""
    await admin_service.delete_crawler_target(target_id)
    return DeleteCrawlerTargetResponse(success=True)


@router.get("/logs", dependencies=[Depends(verify_manager_role)], response_model=list[AdminLogResponse])
async def get_admin_logs(
    type: str | None = None, time_range: str | None = "7d", current_user: UserProfileDTO = Depends(get_current_user)
) -> list[AdminLogResponse]:
    """Fetch system logs (e.g., AI_CORRECTION)."""
    raw_logs = await admin_service.get_admin_logs(type=type, time_range=time_range)
    return [AdminLogResponse(**log) for log in raw_logs]
