"""
Projects Ops API - Handles Tasks, AI Dispatching, and Agent Callbacks.
"""

from typing import Any, NoReturn, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from src.server.models.auth_models import UserProfileDTO
from src.server.schemas.projects import (
    AgentCallbackResponse,
    AgentOutputUpdateRequest,
    AgentStatusUpdateRequest,
    ArchiveTaskResponse,
    CreateTaskRequest,
    CreateTaskResponse,
    GenerateTaskFromAlertRequest,
    GenerateTaskFromAlertResponse,
    RefineTaskRequest,
    RefineTaskResponse,
    TaskDetails,
    TaskListPagination,
    TaskListResponse,
    UpdateTaskRequest,
    UpdateTaskResponse,
)

from ...auth.dependencies import get_current_user, requires_permission
from ...auth.permissions import AGENT_TRIGGER_DEV
from ...services.profile_service import ProfileService
from ...services.projects.task_service import TaskService
from ...services.rbac_service import RBACService
from ...services.shared_constants import RoleEnum
from ...utils.api_utils import handle_service_result
from ...utils.etag_utils import check_etag, generate_etag

router = APIRouter()


def _err(res: Any, code: int = 500) -> NoReturn:
    detail = res.get("error", res) if isinstance(res, dict) else res
    raise HTTPException(status_code=code, detail=detail)


@router.get("/projects/task-counts", response_model=dict[str, dict[str, int]])
async def get_all_task_counts(
    request: Request, response: Response, current_user: UserProfileDTO = Depends(get_current_user)
) -> Response | dict[str, dict[str, int]]:
    s, res = await TaskService().get_all_project_task_counts()
    if not s:
        _err(res)
    etag = generate_etag({"counts": res, "count": len(res if isinstance(res, dict) else [])})
    response.headers["ETag"] = etag
    if check_etag(request.headers.get("If-None-Match"), etag):
        return Response(status_code=304, headers=response.headers)
    return res


@router.get("/projects/{project_id}/tasks", response_model=list[TaskDetails])
async def list_project_tasks(
    project_id: str,
    req: Request,
    response: Response,
    include_archived: bool = False,
    exclude_large_fields: bool = False,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> Response | list[TaskDetails]:
    s, res = await TaskService().list_tasks(
        project_id=project_id,
        include_closed=True,
        exclude_large_fields=exclude_large_fields,
        include_archived=include_archived,
    )
    if not s or not isinstance(res, dict):
        _err(res)
    tasks = res.get("tasks", [])
    etag = generate_etag({"tasks": tasks, "project_id": project_id})
    response.headers["ETag"] = etag
    if check_etag(req.headers.get("If-None-Match"), etag):
        return Response(status_code=304, headers=response.headers)
    return [TaskDetails.model_validate(t) if isinstance(t, dict) else t for t in tasks]


@router.post("/tasks/refine-description", response_model=RefineTaskResponse)
async def refine_task_description(
    req: RefineTaskRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> RefineTaskResponse:
    res = await TaskService().refine_task_description(req.title, req.description)
    return RefineTaskResponse(refined_description=res)


@router.post("/tasks/generate-from-alert", response_model=GenerateTaskFromAlertResponse)
async def generate_task_from_alert(
    req: GenerateTaskFromAlertRequest, current_user: dict = Depends(requires_permission(AGENT_TRIGGER_DEV))
) -> GenerateTaskFromAlertResponse:
    s, res = await TaskService().generate_task_from_alert(alert_id=req.alert_id, assignee_id=req.assignee_id)
    if not s:
        _err(res, code=400)
    data = res if isinstance(res, dict) else {}
    return GenerateTaskFromAlertResponse.model_validate(data)


@router.post("/tasks", response_model=CreateTaskResponse)
async def create_task(
    req: CreateTaskRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> CreateTaskResponse:
    """Creates a new task. Includes cross-department assignment blocking."""
    u_role = current_user.role.lower()
    u_dept = current_user.department

    target_name, res_id = req.assignee, req.assignee_id
    if res_id:
        from src.server.services.shared_constants import AI_AGENT_ROLES

        if res_id in AI_AGENT_ROLES.values():
            res_id = None
            for n, aid in AI_AGENT_ROLES.items():
                if aid == req.assignee_id:
                    target_name = n.split(" ")[0]
                    break
        else:
            ok, p = ProfileService().get_profile(str(req.assignee_id))
            if ok and isinstance(p, dict):
                target_name = str(p.get("name"))
                if u_role not in [RoleEnum.SYSTEM_ADMIN, RoleEnum.ADMIN] and p.get("department") != u_dept:
                    _err(f"Cannot assign tasks to members outside your department ({p.get('department')})", 403)

    s, res = await TaskService().create_task(
        project_id=req.project_id,
        title=req.title,
        description=req.description or "",
        assignee=target_name or "User",
        assignee_id=res_id,
        priority=req.priority or "medium",
        task_order=req.task_order or 0,
        feature=req.feature,
        due_date=req.due_date,
        knowledge_source_ids=req.knowledge_source_ids,
        is_recurring=req.is_recurring or False,
        crawler_target_id=req.crawler_target_id,
        schedule_config=req.schedule_config,
    )
    if not s or not isinstance(res, dict):
        _err(res, 400)
    return CreateTaskResponse(message="Task created successfully", task=res.get("task"))


@router.get("/tasks", response_model=TaskListResponse)
async def list_tasks(
    status: str | None = None,
    project_id: str | None = None,
    assignee_id: str | None = None,
    include_closed: bool = False,
    include_unassigned: bool = False,
    page: int = 1,
    per_page: int = 50,
    exclude_large_fields: bool = False,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> TaskListResponse:
    u_role = current_user.role.lower()
    u_id = current_user.id

    if u_role in [RoleEnum.SYSTEM_ADMIN, RoleEnum.ADMIN, RoleEnum.MANAGER]:
        a_filter = assignee_id
    else:
        a_filter = u_id

    s, res = await TaskService().list_tasks(
        project_id=project_id if project_id and project_id.lower() != "all" else None,
        status=status or "",
        include_closed=include_closed,
        exclude_large_fields=exclude_large_fields,
        assignee_id=a_filter,
        include_unassigned=include_unassigned if u_role in [RoleEnum.ADMIN, RoleEnum.MANAGER] else False,
    )

    data = cast(dict[str, Any], handle_service_result(s, res))
    raw_tasks = data.get("tasks", [])
    task_models = [TaskDetails.model_validate(t) if isinstance(t, dict) else t for t in raw_tasks]

    return TaskListResponse(
        tasks=task_models if per_page <= 0 else task_models[(page - 1) * per_page : page * per_page],
        pagination=TaskListPagination(
            total=len(task_models),
            page=page,
            per_page=per_page,
            pages=1 if per_page <= 0 else (len(task_models) + per_page - 1) // per_page,
        ),
    )


@router.get("/tasks/{task_id}", response_model=TaskDetails | None)
async def get_task(task_id: str, current_user: UserProfileDTO = Depends(get_current_user)) -> TaskDetails | None:
    s, res = await TaskService().get_task(task_id)
    raw_task = cast(dict[str, Any], handle_service_result(s, res)).get("task")
    if raw_task is None:
        return None
    return TaskDetails.model_validate(raw_task) if isinstance(raw_task, dict) else raw_task


@router.put("/tasks/{task_id}", response_model=UpdateTaskResponse)
@router.patch("/tasks/{task_id}", response_model=UpdateTaskResponse)
async def update_task(
    task_id: str, req: UpdateTaskRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> UpdateTaskResponse:
    u_role = current_user.role.lower()
    fields = {k: v for k, v in req.model_dump().items() if v is not None}

    if "assignee" in fields or "assignee_id" in fields:
        name = fields.get("assignee")
        if name and name != "Unassigned":
            ok, r = ProfileService().get_user_role(str(name))
            if ok and r and not await RBACService().has_permission_to_assign(u_role, r):
                _err("Forbidden: Cannot reassign to this role", 403)

    s, res = await TaskService().update_task(task_id, fields)
    raw_task = cast(dict[str, Any], handle_service_result(s, res)).get("task")
    task_obj = TaskDetails.model_validate(raw_task) if isinstance(raw_task, dict) else raw_task
    return UpdateTaskResponse(
        message="Task updated successfully",
        task=task_obj,
    )


@router.delete("/tasks/{task_id}", response_model=ArchiveTaskResponse)
async def delete_task(task_id: str, current_user: UserProfileDTO = Depends(get_current_user)) -> ArchiveTaskResponse:
    if current_user.role.lower() not in [RoleEnum.SYSTEM_ADMIN, RoleEnum.ADMIN, RoleEnum.MANAGER]:
        _err("Forbidden: Only managers can archive tasks", 403)
    s, res = await TaskService().archive_task(task_id, archived_by=str(current_user.id))
    if not s:
        _err(res, 400)
    return ArchiveTaskResponse(message="Task archived successfully")


@router.post("/tasks/{task_id}/agent-status", response_model=AgentCallbackResponse, tags=["Agent Callback"])
async def report_task_status_from_agent(
    task_id: str,
    req: AgentStatusUpdateRequest,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> AgentCallbackResponse:
    s, res = await TaskService().update_task_status_from_agent(
        task_id=task_id, new_status=req.status, agent_id=req.agent_id
    )
    if not s:
        _err(res, 400)
    return AgentCallbackResponse(**res)


@router.post("/tasks/{task_id}/agent-output", response_model=AgentCallbackResponse, tags=["Agent Callback"])
async def report_task_output_from_agent(
    task_id: str,
    req: AgentOutputUpdateRequest,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> AgentCallbackResponse:
    s, res = await TaskService().save_agent_output(task_id=task_id, output=req.output, agent_id=req.agent_id)
    if not s:
        _err(res, 400)
    return AgentCallbackResponse(**res)
