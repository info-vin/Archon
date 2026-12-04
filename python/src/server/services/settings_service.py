from typing import NotRequired, TypedDict

from pydantic import BaseModel
from supabase import Client

from src.server.repositories.base_repository import BaseRepository

from ..config.logfire_config import get_logger
from ..utils import get_supabase_client


class DatabaseStatisticsDict(TypedDict):
    projects: int
    tasks: int
    crawled_pages: int
    settings: int


class SettingPayloadDTO(TypedDict):
    key: str
    value: NotRequired[str | None]
    encrypted_value: NotRequired[str | None]
    is_encrypted: NotRequired[bool]
    category: NotRequired[str | None]
    description: NotRequired[str | None]
    is_system_protected: NotRequired[bool]
    updated_at: NotRequired[str]


class SettingDTO(TypedDict):
    id: NotRequired[str]
    key: str
    value: NotRequired[str | None]
    encrypted_value: NotRequired[str | None]
    is_encrypted: NotRequired[bool]
    category: NotRequired[str | None]
    description: NotRequired[str | None]
    created_at: NotRequired[str]
    updated_at: NotRequired[str]
    is_system_protected: NotRequired[bool]


class NotebookLMUsageDTO(TypedDict):
    date: str
    count: int


logger = get_logger(__name__)


class SettingsService(BaseRepository):
    """Service for handling business logic related to application settings and statistics."""

    def __init__(self, supabase_client: Client | None = None) -> None:
        """Initialize with optional supabase client."""
        client = supabase_client or get_supabase_client()
        super().__init__(client)

    def get_database_statistics(self) -> tuple[bool, DatabaseStatisticsDict | str]:
        """
        Retrieves record counts for various tables in the database.

        Returns:
            A tuple containing a success boolean and either a dictionary of table counts or an error message.
        """
        tables_info: DatabaseStatisticsDict = {
            "projects": 0,
            "tasks": 0,
            "crawled_pages": 0,
            "settings": 0,
        }

        # Get projects count
        query_projects = self.supabase_client.table("archon_projects").select("id", count="exact") # 合法
        success, result = self.execute_query(
            query_func=query_projects, error_context="Error getting projects count", require_data=False
        )
        if not success:
            return False, str(result.get("error", "Error getting projects count"))
        tables_info["projects"] = result.get("count", 0) or 0

        # Get tasks count
        query_tasks = self.supabase_client.table("archon_tasks").select("id", count="exact") # 合法
        success, result = self.execute_query(
            query_func=query_tasks, error_context="Error getting tasks count", require_data=False
        )
        if not success:
            return False, str(result.get("error", "Error getting tasks count"))
        tables_info["tasks"] = result.get("count", 0) or 0

        # Get crawled pages count
        query_pages = self.supabase_client.table("archon_crawled_pages").select("id", count="exact") # 合法
        success, result = self.execute_query(
            query_func=query_pages, error_context="Error getting pages count", require_data=False
        )
        if not success:
            return False, str(result.get("error", "Error getting pages count"))
        tables_info["crawled_pages"] = result.get("count", 0) or 0

        # Get settings count
        query_settings = self.supabase_client.table("archon_settings").select("id", count="exact") # 合法
        success, result = self.execute_query(
            query_func=query_settings, error_context="Error getting settings count", require_data=False
        )
        if not success:
            return False, str(result.get("error", "Error getting settings count"))
        tables_info["settings"] = result.get("count", 0) or 0

        return True, tables_info

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Retrieve a specific setting value."""

        query = self.supabase_client.table("archon_settings").select("value").eq("key", key) # 合法
        success, result = self.execute_query(
            query_func=query, error_context=f"Error fetching setting {key}", require_data=True
        )
        if success:
            data = result.get("data", [])
            setting_data = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else (data if isinstance(data, dict) else {})
            raw_val = setting_data.get("value")
            if raw_val is not None:
                return str(raw_val)
        return default

    def get_all_settings(self) -> dict[str, str]:
        """Retrieve all settings as a dictionary."""

        query = self.supabase_client.table("archon_settings").select("key, value") # 合法
        success, result = self.execute_query(
            query_func=query, error_context="Error fetching all settings", require_data=False
        )
        raw_items = result.get("data") if success and isinstance(result, dict) else None
        if isinstance(raw_items, list):
            settings_dict: dict[str, str] = {}
            for item in raw_items:
                if isinstance(item, dict):
                    k = item.get("key")
                    v = item.get("value")
                    if isinstance(k, str) and v is not None:
                        settings_dict[k] = str(v)
            return settings_dict
        return {}

    def set_setting(self, key: str, value: str) -> bool:
        """Upsert a specific setting value."""

        query = self.supabase_client.table("archon_settings").upsert( # 合法
            {"key": key, "value": value}, on_conflict="key"
        )
        success, _ = self.execute_query(
            query_func=query, error_context=f"Error setting {key}", require_data=False
        )
        return success

    async def upsert_setting(self, payload: SettingPayloadDTO) -> bool:
        """Async upsert a setting dictionary payload."""
        query = self.supabase_client.table("archon_settings").upsert(payload, on_conflict="key") # 合法
        success, _ = await self.execute_query_async(query, "Error upserting setting", require_data=False)
        return success

    def check_and_increment_notebooklm_quota(self) -> bool:
        """
        Checks if the daily limit (10) for NotebookLM generation has been reached.
        If not, increments the count and returns True.
        If reached, returns False.
        """
        import json
        from datetime import datetime

        current_date = datetime.now().strftime("%Y-%m-%d")
        setting_val = self.get_setting("notebooklm_daily_usage", default=None)

        usage_data: NotebookLMUsageDTO
        if setting_val:
            try:
                parsed = json.loads(setting_val)
                usage_data = {
                    "date": str(parsed.get("date", current_date)),
                    "count": int(parsed.get("count", 0)),
                }
            except (json.JSONDecodeError, ValueError, TypeError):
                usage_data = {"date": current_date, "count": 0}
        else:
            usage_data = {"date": current_date, "count": 0}

        if usage_data["date"] != current_date:
            # Reset for new day
            usage_data = {"date": current_date, "count": 0}

        if usage_data["count"] >= 9:
            return False

        usage_data["count"] += 1
        self.set_setting("notebooklm_daily_usage", json.dumps(usage_data))
        return True


def load_settings_model[TSettingsModel: BaseModel](
    model_cls: type[TSettingsModel], supabase: Client | None = None
) -> TSettingsModel:
    """SSOT/DRY helper to load any Pydantic settings model from archon_settings with safe defaults."""
    try:
        return model_cls.model_validate(SettingsService(supabase).get_all_settings())
    except Exception:
        return model_cls()
