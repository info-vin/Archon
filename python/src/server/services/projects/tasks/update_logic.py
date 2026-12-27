"""
Update Logic Submodule for Task Service
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from src.server.config.logfire_config import get_logger
from src.server.services.agent_registry import resolve_ai_agent_id
from src.server.utils.sse_manager import sse_manager

if TYPE_CHECKING:
    from src.server.services.projects.task_service import TaskService

class TaskUpdateFieldsDTO(TypedDict):
    title: NotRequired[str]
    description: NotRequired[str]
    status: NotRequired[str]
    assignee: NotRequired[str]
    assignee_id: NotRequired[str]
    collaborator_agent_ids: NotRequired[list[str]]
    task_order: NotRequired[int]
    feature: NotRequired[str]
    attachments: NotRequired[list[dict[str, Any]]]
    due_date: NotRequired[Any]
    priority: NotRequired[str]
    is_recurring: NotRequired[bool]
    crawler_target_id: NotRequired[str]
    schedule_config: NotRequired[dict[str, Any]]
    completed_at: NotRequired[Any]
    retry_count: NotRequired[int]
    metadata: NotRequired[dict[str, Any]]

class TaskUpdateResponseDTO(TypedDict):
    task: NotRequired[dict[str, Any]]
    message: NotRequired[str]
    error: NotRequired[str]


logger = get_logger(__name__)


_PASSTHROUGH_UPDATE_FIELDS: tuple[str, ...] = (  # 合法
    "title",
    "description",
    "assignee_id",
    "collaborator_agent_ids",
    "task_order",
    "feature",
    "attachments",
    "priority",
    "is_recurring",
    "crawler_target_id",
    "schedule_config",
    "retry_count",
)
_TRANSITION_SKIP_STATUSES = frozenset({"dispatched", "processing", "doing", "done", "failed"})  # 合法


def _serialize_datetime_field(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _build_update_payload(
    task_service_instance: "TaskService",
    current_task: dict[str, Any],
    update_fields: TaskUpdateFieldsDTO,
) -> tuple[bool, dict[str, Any], str | None]:
    update_data: dict[str, Any] = {"updated_at": datetime.now().isoformat()}

    for field_name in _PASSTHROUGH_UPDATE_FIELDS:
        if field_name in update_fields:
            update_data[field_name] = update_fields[field_name]  # type: ignore[literal-required]

    if "status" in update_fields:
        new_status = update_fields["status"]
        is_valid, error_msg = task_service_instance.validate_status(new_status)
        if not is_valid:
            return False, {}, error_msg
        update_data["status"] = new_status
        if new_status == "done" and current_task.get("status") != "done":
            update_data["completed_at"] = datetime.now().isoformat()
        elif new_status != "done" and current_task.get("status") == "done":
            update_data["completed_at"] = None

    if "assignee" in update_fields:
        is_valid, error_msg = task_service_instance.validate_assignee(update_fields["assignee"])
        if not is_valid:
            return False, {}, error_msg
        update_data["assignee"] = update_fields["assignee"]

    for dt_field in ("due_date", "completed_at"):
        if dt_field in update_fields:
            update_data[dt_field] = _serialize_datetime_field(update_fields[dt_field])

    if "metadata" in update_fields:
        incoming_meta = update_fields["metadata"]
        if not isinstance(incoming_meta, dict):
            return False, {}, "Metadata must be a dictionary"
        existing_meta = current_task.get("metadata")
        merged_meta: dict[str, Any] = dict(existing_meta) if isinstance(existing_meta, dict) else {}
        merged_meta.update(incoming_meta)
        update_data["metadata"] = merged_meta

    return True, update_data, None


async def update_task_logic(
    task_service_instance: "TaskService", task_id: str, update_fields: TaskUpdateFieldsDTO
) -> tuple[bool, TaskUpdateResponseDTO]:
    """Update task with specified fields."""
    try:
        success, result = await task_service_instance.get_task(task_id)
        if not success:
            return False, {"error": str(result.get("error", "Task not found"))}

        ok, update_data, err_msg = _build_update_payload(
            task_service_instance, result["task"], update_fields
        )
        if not ok:
            return False, {"error": err_msg or "Validation failed"}

        success_update, update_result = task_service_instance.execute_query(
            task_service_instance.supabase_client.table("archon_tasks")  # 合法
            .update(update_data)
            .eq("id", task_id),
            error_context=f"Task with ID {task_id} not found",
        )
        if not success_update:
            return False, {"error": str(update_result.get("error", "Update failed"))}

        task = update_result["data"][0]
        if "assignee" in update_fields and update_fields.get("status") not in _TRANSITION_SKIP_STATUSES:
            agent_id = resolve_ai_agent_id(update_fields["assignee"])
            if agent_id:
                task_service_instance._notify_ai_agent_of_assignment(task_id=task_id, agent_id=agent_id)

        await sse_manager.broadcast(
            "task_updated", {"task_id": task_id, "status": task.get("status"), "task": task}
        )
        return True, {"task": task, "message": "Task updated successfully"}
    except Exception as e:
        logger.error(f"Error updating task: {e}")
        return False, {"error": f"Error updating task: {str(e)}"}
