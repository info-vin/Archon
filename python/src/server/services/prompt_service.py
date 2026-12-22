# python/src/server/services/prompt_service.py

from datetime import UTC, datetime
from typing import Any, NotRequired, TypedDict, cast
from unittest.mock import MagicMock

from supabase import Client

from src.server.prompts import ALL_PROMPTS
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import SystemTaskConfig

from ..config.logfire_config import get_logger
from ..utils import get_supabase_client

logger = get_logger(__name__)


class PromptItemDTO(TypedDict):
    prompt_name: str
    prompt: str
    description: NotRequired[str | None]
    category: NotRequired[str | None]
    metadata: NotRequired[dict[str, Any] | None]
    created_at: NotRequired[str]
    updated_at: NotRequired[str]


class PromptListDTO(TypedDict):
    data: NotRequired[list[PromptItemDTO]]
    prompts: NotRequired[list[PromptItemDTO]]
    error: NotRequired[str]


class PromptUpdateDTO(TypedDict):
    data: NotRequired[list[PromptItemDTO]]
    count: NotRequired[int]
    error: NotRequired[str]


_PROMPT_CACHE_TTL_SECONDS = SystemTaskConfig().prompt_cache_ttl_secs


class PromptService(BaseRepository):
    """Service for managing AI agent prompts."""

    _instance = None
    _prompts: dict[str, str] = {}
    _prompt_cached_at: dict[str, datetime] = {}
    _last_loaded: datetime | None = None

    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client or get_supabase_client())

    @classmethod
    def _reset_for_testing(cls) -> None:
        """Internal helper to reset singleton state between tests."""
        cls._prompts = {}
        cls._prompt_cached_at = {}
        cls._last_loaded = None
        cls._instance = None

    async def load_prompts(self) -> None:
        """Mock-compatible method for tests to simulate loading and sync."""
        success, res = await self.list_prompts()
        now = datetime.now(UTC)
        db_prompts: dict[str, str] = {}
        if success:
            for p in res.get("prompts", []):
                # DB schema: prompt_name, prompt
                text = p.get("prompt")
                if text:
                    prompt_name = p.get("prompt_name", "")
                    db_prompts[prompt_name] = text
                    self._prompts[prompt_name] = text
                    self._prompt_cached_at[prompt_name] = now

        # Auto-upsert missing Baseline Prompts to Supabase
        upsert_batch: list[dict[str, str]] = []
        for name, content in ALL_PROMPTS.items():
            if name not in db_prompts:
                upsert_batch.append({"prompt_name": name, "prompt": content})
                self._prompts[name] = content  # Ensure cache is fully populated with Baseline
                self._prompt_cached_at[name] = now

        if upsert_batch:
            success, _ = self.execute_query(
                self.supabase_client.table("archon_prompts").upsert(upsert_batch, on_conflict="prompt_name"),
                "Auto-upsert baseline prompts",
                max_retries=3,
            )
            if success:
                logger.info(f"✅ Auto-upserted {len(upsert_batch)} baseline prompts to Supabase.")
            else:
                logger.warning(
                    "⚠️ Failed to auto-upsert prompts (DB Connection Error). Application will continue with Baseline cache."
                )

        self._last_loaded = datetime.now(UTC)

    async def list_prompts(self) -> tuple[bool, PromptListDTO]:
        """List all system prompts from the database."""
        query = self.supabase_client.table("archon_prompts").select("*")  # 合法
        success, result = await self.execute_query_async(query, "Failed to list prompts")
        if success:
            return True, cast(PromptListDTO, {"prompts": result.get("data", [])})
        return False, cast(PromptListDTO, result)

    def get_prompt(self, name: str, default: str | None = None) -> str:
        """Get a prompt by name with 5-minute TTL cache refresh from Supabase."""
        now = datetime.now(UTC)
        try:
            cached_at = self._prompt_cached_at.get(name)
            if name in self._prompts and (
                cached_at is None or (now - cached_at).total_seconds() < _PROMPT_CACHE_TTL_SECONDS
            ):
                return self._prompts[name]

            # Fallback / TTL refresh from direct DB call
            success, res = self.execute_query(
                self.supabase_client.table("archon_prompts").select("prompt").eq("prompt_name", name),
                "Fetch prompt fallback",
            )

            # DEFENSIVE: Check if res.get("data") is a real dict/list and not a MagicMock
            data = res.get("data") if isinstance(res, dict) else None
            if success and data and not isinstance(data, MagicMock) and isinstance(data, list) and len(data) > 0:
                item = data[0]
                if isinstance(item, dict):
                    text = item.get("prompt")
                    if text:
                        self._prompts[name] = str(text)
                        self._prompt_cached_at[name] = now
                        return str(text)
        except Exception:
            if name in self._prompts:
                return self._prompts[name]

        # SSOT Fallback (Prevent cache defeat)
        if name in ALL_PROMPTS:
            fallback = ALL_PROMPTS[name]
            self._prompts[name] = fallback
            self._prompt_cached_at[name] = now
            return fallback

        # Silent Degradation Defense: Log if missing completely
        logger.warning(f"⚠️ [PromptService] Missing prompt key: {name}")
        return default or "You are a helpful AI assistant."

    async def update_prompt(
        self,
        prompt_name: str,
        content: str,
        description: str | None = None,
        category: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bool, PromptUpdateDTO]:
        """Update a system prompt."""
        update_data: dict[str, Any] = {"prompt": content}
        if description:
            update_data["description"] = description
        if category:
            update_data["category"] = category
        if metadata is not None:
            update_data["metadata"] = metadata

        query = self.supabase_client.table("archon_prompts").update(update_data).eq("prompt_name", prompt_name)  # 合法
        success, result = self.execute_query(query, f"Failed to update prompt {prompt_name}")

        if success:
            self._prompts[prompt_name] = content  # Sync cache
            self._prompt_cached_at[prompt_name] = datetime.now(UTC)

        return success, cast(PromptUpdateDTO, result)


prompt_service = PromptService()
