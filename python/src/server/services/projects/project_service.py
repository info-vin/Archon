# python/src/server/services/projects/project_service.py

from dataclasses import asdict, dataclass, field
from typing import Any, NotRequired, TypedDict, cast

from src.server.repositories.base_repository import BaseRepository

from ...config.logfire_config import get_logger
from .task_service import TaskService


class ProjectStatsDTO(TypedDict):
    task_count: int
    completed_tasks: int
    docs_count: int
    features_count: int
    has_data: bool

class ProjectDTO(TypedDict):
    id: str
    title: str
    github_repo: NotRequired[str | None]
    status: str
    created_at: str
    updated_at: NotRequired[str]
    docs: NotRequired[dict[str, Any]]
    features: NotRequired[list[dict[str, Any]]]
    data: NotRequired[dict[str, Any]]
    stats: NotRequired[ProjectStatsDTO]
    department: NotRequired[str | None]

class ProjectUpdateDTO(TypedDict):
    title: NotRequired[str]
    github_repo: NotRequired[str | None]
    status: NotRequired[str]
    docs: NotRequired[dict[str, Any]]
    features: NotRequired[list[dict[str, Any]]]
    data: NotRequired[dict[str, Any]]


class ProjectListResultDTO(TypedDict):
    projects: list[ProjectDTO]

class ProjectResultDTO(TypedDict):
    project: ProjectDTO
    message: NotRequired[str]

logger = get_logger(__name__)


class ProjectService(BaseRepository):
    def __init__(self, supabase_client: Any = None) -> None:
        super().__init__(supabase_client)
        self.task_service = TaskService(self.supabase_client)

    async def list_projects(
        self, include_content: bool = True, include_computed_status: bool = False
    ) -> tuple[bool, ProjectListResultDTO | str]:

        import asyncio

        success, result = await asyncio.to_thread(
            self.execute_query,
            self.supabase_client.table("archon_projects").select("*").order("created_at", desc=True),  # 合法
            "Database operation failed",
        )
        if success:
            projects = result["data"]
            for p in projects:
                # Ensure 'stats' exists for UI/tests
                if "stats" not in p:
                    # Original logic expected docs_count for token optimization tests
                    docs = p.get("docs") or {}
                    docs_count = len(docs) if isinstance(docs, dict) else (len(docs) if isinstance(docs, list) else 0)

                    features = p.get("features") or []
                    features_count = len(features) if isinstance(features, list) else 0

                    # Correct field check for has_data
                    data_field = p.get("data") or {}
                    has_data = bool(data_field)

                    p["stats"] = {
                        "task_count": 0,
                        "completed_tasks": 0,
                        "docs_count": docs_count,
                        "features_count": features_count,
                        "has_data": has_data,
                    }

                if not include_content:
                    # LIGHTWEIGHT: Remove heavy fields
                    p.pop("docs", None)
                    p.pop("features", None)
                    p.pop("data", None)
            return True, cast(ProjectListResultDTO, {"projects": projects})
        return False, str(result)

    async def create_project(self, title: str, github_repo: str | None = None) -> tuple[bool, ProjectResultDTO | str]:
        project_data: dict[str, Any] = {
            "title": title,
            "github_repo": github_repo,
            "status": "planning",
            "docs": {},
            "features": [],
            "data": {},
        }

        # --- Phase 5.11.3: Lifecycle Provisioning Debt ---
        try:
            from notebooklm import NotebookLMClient

            from src.server.services.settings_service import SettingsService
            from src.server.utils.notebooklm_auth import sync_notebooklm_session

            settings = SettingsService()
            auth_json = settings.get_setting("notebooklm_auth_json", default=None)

            if auth_json:
                async with sync_notebooklm_session(settings):
                    ctx_client = NotebookLMClient.from_storage()
                    async with ctx_client as client:
                        nb = await client.notebooks.create(title=title)
                        nb_id = getattr(nb, "id", None) or (nb.get("id") if isinstance(nb, dict) else None)
                        if nb_id:
                            project_data["data"]["notebook_id"] = nb_id
                            logger.info(f"Provisioned NotebookLM (ID: {nb_id}) for project '{title}'")
        except Exception as e:
            logger.warning(f"Failed to provision NotebookLM during project creation: {e}")


        success, result = self.execute_query(self.supabase_client.table("archon_projects").insert(project_data), "Database operation failed") # 合法
        if success:
            return True, cast(ProjectResultDTO, {"project": result["data"][0] if result["data"] else {}})
        return False, str(result)

    async def get_project(self, project_id: str) -> tuple[bool, ProjectResultDTO | str]:

        success, result = self.execute_query(self.supabase_client.table("archon_projects").select("*").eq("id", project_id), "DB operation logged error") # 合法
        if success:
            return True, cast(ProjectResultDTO, {"project": result["data"][0] if result["data"] else {}})
        return False, str(result)

    async def update_project(self, project_id: str, project_data: ProjectUpdateDTO) -> tuple[bool, ProjectResultDTO | str]:

        success, result = self.execute_query(self.supabase_client.table("archon_projects").update(project_data).eq("id", project_id), "Database operation failed") # 合法
        if success:
            return True, cast(ProjectResultDTO, {"project": result["data"][0] if result["data"] else {}})
        return False, str(result)

    async def delete_project(self, project_id: str) -> tuple[bool, ProjectResultDTO | str]:

        success, result = self.execute_query(self.supabase_client.table("archon_projects").delete().eq("id", project_id), "Database operation failed") # 合法
        if success:
            return True, cast(ProjectResultDTO, {"message": "Project deleted successfully", "project": {}})
        return False, str(result)

    async def get_project_features(self, project_id: str) -> tuple[bool, dict[str, Any]]:
        """Retrieve features for a project."""

        query = self.supabase_client.table("archon_projects").select("features").eq("id", project_id) # 合法
        success, result = self.execute_query(query, f"Failed to fetch features for project {project_id}")
        if success:
            data = result.get("data", [])
            features_data = data[0] if isinstance(data, list) and data else (data if data else {})
            return True, features_data
        return False, result


@dataclass
class ProjectCreationResultDTO:
    data: list[dict[str, Any]]


@dataclass
class ProjectDataDTO:
    title: str
    description: str | None
    github_repo: str | None
    docs: list[Any] = field(default_factory=list)
    features: list[Any] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


class ProjectCreationService(BaseRepository):
    """Service class for advanced project creation with AI assistance."""

    def __init__(self, supabase_client: Any = None) -> None:
        super().__init__(supabase_client)

    async def create_project_with_ai(
        self,
        progress_id: str,
        title: str,
        description: str | None = None,
        github_repo: str | None = None,
        **kwargs: Any,
    ) -> tuple[bool, ProjectCreationResultDTO | dict[str, Any]]:
        """Create a project with AI-assisted documentation generation."""
        _ = kwargs
        project_logger = get_logger(__name__)
        project_logger.info(
            f"🏗️ [PROJECT-CREATION] Starting create_project_with_ai for progress_id: {progress_id}, title: {title}"
        )
        project_data = ProjectDataDTO(title=title, description=description, github_repo=github_repo)
        insert_payload = asdict(project_data)

        query = self.supabase_client.table("archon_projects").insert(insert_payload)  # 合法
        success, result = self.execute_query(query_func=query, error_context="DB operation logged error")
        if success:
            return True, ProjectCreationResultDTO(data=result.get("data", []))
        return False, result

    async def _generate_ai_documentation(
        self,
        progress_id: str,
        project_id: str,
        title: str,
        description: str | None,
        github_repo: str | None,
    ) -> bool:
        """Generate AI documentation for the project."""
        project_logger = get_logger(__name__)
        try:
            from ..credential_service import credential_service
            from ..credentials.provider_configs import get_active_provider

            provider_config = await get_active_provider(credential_service, "llm")
            if not provider_config:
                return False

            from ...agents.document_agent import DocumentAgent

            document_agent = DocumentAgent()
            prd_request = (
                f"Create a PRD document titled '{title} - Product Requirements Document' for a project called '{title}'"
            )
            if description:
                prd_request += f" with the following description: {description}"
            if github_repo:
                prd_request += f" (GitHub repo: {github_repo})"

            async def agent_progress_callback(update_data: dict[str, Any]) -> Any:
                pass

            agent_result = await document_agent.run_conversation(
                user_message=prd_request,
                project_id=project_id,
                user_id="system",
                progress_callback=agent_progress_callback,
            )
            return bool(agent_result.success)
        except Exception as ai_error:
            project_logger.warning(f"AI generation failed, continuing with basic project: {ai_error}")
            return False
