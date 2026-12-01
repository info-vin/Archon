"""
Agent Registry: Maps AI Agent IDs to their Brains (Prompts) and Hands (MCP Tools).
Standardized with Physical UUID resolution for Phase 4.6.15.
"""

from functools import lru_cache
from typing import Any, NotRequired, TypedDict, cast

from src.server.config.logfire_config import get_logger
from src.server.services.prompt_service import prompt_service

from ..utils import get_supabase_client

logger = get_logger(__name__)


class ToolConfig(TypedDict):
    min_xp_level: int
    risk_level: str


TOOL_CONFIG_DEFAULT: dict[str, ToolConfig] = {
    "apply_modification": {"min_xp_level": 2, "risk_level": "write"},
    "perform_web_crawl": {"min_xp_level": 1, "risk_level": "write"},
    "search_job_market": {"min_xp_level": 0, "risk_level": "read"},
    "generate_sales_email": {"min_xp_level": 0, "risk_level": "write"},
    "rag_search_knowledge_base": {"min_xp_level": 0, "risk_level": "read"},
    "rag_get_available_sources": {"min_xp_level": 0, "risk_level": "read"},
    "rag_search_code_examples": {"min_xp_level": 0, "risk_level": "read"},
    "list_projects": {"min_xp_level": 0, "risk_level": "read"},
    "manage_task": {"min_xp_level": 0, "risk_level": "write"},
    "search_code_examples": {"min_xp_level": 0, "risk_level": "read"},
    "generate_logo": {"min_xp_level": 0, "risk_level": "write"},
    "execute_shell_command": {"min_xp_level": 2, "risk_level": "write"},
}


def get_tool_min_level(tool_name: str) -> int:
    """Returns the minimum XP level required to execute a tool. (Phase 4.6.46: Dynamic Support)"""
    config = cast(dict[str, Any], TOOL_CONFIG_DEFAULT.get(tool_name, {}))
    static_level = cast(int, config.get("min_xp_level", 0))

    # Physical Realization of Dynamic Feedback Loop
    try:
        from ..services.settings_service import SettingsService

        settings = SettingsService()
        overrides = settings.get_setting("AGENT_TOOL_OVERRIDES")
        if overrides and isinstance(overrides, dict):
            return int(overrides.get(tool_name, {}).get("min_xp_level", static_level))
    except Exception as e:
        logger.warning(f"AgentRegistry: DB fetch failed for get_tool_min_level (tool_name={tool_name}), falling back. Error: {repr(e)}")

    return static_level


class FallbackAgentConfig(TypedDict):
    name: str
    model_tier: str
    system_prompt: str
    tools: list[str]
    default_tool: NotRequired[str]


FALLBACK_AGENT_CONFIG: dict[str, FallbackAgentConfig] = {
    "supervisor": {
        "name": "Archon Supervisor",
        "model_tier": "pro",
        "system_prompt": "You are Charlie, the Supervisor. Review the conversation history. Decide which worker should act next.",
        "tools": [],
    },
    "market-bot": {
        "name": "Archon MarketBot",
        "model_tier": "lite",
        "system_prompt": "You are Archon MarketBot, an expert Marketing Content Writer and blog creator. Respond in Traditional Chinese (繁體中文).",
        "tools": ["search_job_market", "generate_sales_email"], # 合法
        "default_tool": "search_job_market",
    },
    "librarian": {
        "name": "Archon Librarian",
        "model_tier": "lite",
        "system_prompt": "You are the Librarian of Archon. Manage knowledge and respond in Traditional Chinese (繁體中文).",
        "tools": [
            "rag_search_knowledge_base",
            "rag_get_available_sources",
            "rag_search_code_examples",
            "perform_web_crawl",
        ],
    },
    "po-bot": {
        "name": "Archon POBot",
        "model_tier": "pro",
        "system_prompt": "You are an expert Product Owner. Refine task descriptions into User Stories.",
        "tools": ["list_projects", "manage_task"], # 合法
    },
    "dev-bot": {
        "name": "Archon DevBot",
        "model_tier": "pro",
        "system_prompt": "You are Archon DevBot, an expert software engineer. Solve tasks using tools.",
        "tools": ["rag_search_code_examples", "generate_logo", "apply_modification", "execute_shell_command"], # 合法
    },
    "clockwork": {
        "name": "Clockwork (Ops)",
        "model_tier": "lite",
        "system_prompt": "You are Clockwork, the automated operations and patrol scheduler for Archon.",
        "tools": [],
    },
}

PROMPT_NAME_MAP: dict[str, str] = {
    "supervisor": "WORKFLOW_SUPERVISOR_GENERAL",
    "market-bot": "MARKETBOT_SYSTEM_PROMPT",
    "librarian": "LIBRARIAN_SYSTEM_PROMPT",
    "po-bot": "POBOT_SYSTEM_PROMPT",
    "dev-bot": "DEVBOT_SYSTEM_PROMPT",
}


def resolve_ai_agent_id(assignee: str | None, assignee_id: str | None = None) -> str | None:
    """Resolve an AI agent UUID from explicit assignee_id or fuzzy assignee display name."""
    from src.server.services.shared_constants import AI_AGENT_ROLES

    if assignee_id and assignee_id in AI_AGENT_ROLES.values():
        return assignee_id
    if not assignee:
        return None
    for name, aid in AI_AGENT_ROLES.items():
        if name.startswith(assignee) or assignee in name:
            return aid
    return None


@lru_cache(maxsize=20)
def get_agent_uuid(agent_key: str) -> str | None:
    """
    Physically resolves an internal Agent Key to its current Supabase Auth UUID.
    Example: get_agent_uuid("dev-bot") -> "e1682371-..."
    """
    try:
        supabase = get_supabase_client()
        from src.server.repositories.base_repository import BaseRepository
        repo = BaseRepository(supabase)
        success, res = repo.execute_query(
            supabase.table("archon_agents").select("id").eq("agent_key", agent_key),
            "Get agent ID by key"
        )
        if success and res.get("data"):
            return str(res["data"][0]["id"])
    except Exception as e:
        logger.warning(f"AgentRegistry: DB fetch failed for get_agent_uuid by key (agent_key={agent_key}), falling back. Error: {repr(e)}")

    try:
        supabase = get_supabase_client()
        fallback_entry = FALLBACK_AGENT_CONFIG.get(agent_key)
        agent_name = fallback_entry["name"] if fallback_entry else agent_key
        from src.server.repositories.base_repository import BaseRepository
        repo = BaseRepository(supabase)
        success, res = repo.execute_query(
            supabase.table("profiles").select("id").eq("name", agent_name),
            "Get agent ID by profile name"
        )
        if success and res.get("data"):
            return str(res["data"][0]["id"])
    except Exception as e:
        logger.warning(f"AgentRegistry: DB fetch failed for get_agent_uuid by profile name (agent_name={agent_name}), falling back. Error: {repr(e)}")
    return None


class DynamicAgentConfig(TypedDict):
    name: str
    model_tier: str
    system_prompt: str
    tools: list[str]
    default_tool: NotRequired[str]


def get_agent_config(agent_id: str) -> DynamicAgentConfig | None:
    """
    Retrieves the configuration for a specific agent dynamically from database.
    Fallback to FALLBACK_AGENT_CONFIG if database is unavailable.
    """
    from .scheduler.utils import normalize_agent_identity
    from .shared_constants import AgentUUIDs

    canonical_id, _ = normalize_agent_identity(agent_id)

    mapping = {
        AgentUUIDs.SUPERVISOR: "supervisor",
        AgentUUIDs.MARKET_BOT: "market-bot",
        AgentUUIDs.LIBRARIAN: "librarian",
        AgentUUIDs.PO_BOT: "po-bot",
        AgentUUIDs.DEV_BOT: "dev-bot",
        AgentUUIDs.CLOCKWORK: "clockwork",
    }

    key = mapping.get(canonical_id, canonical_id)

    try:
        supabase = get_supabase_client()
        from src.server.repositories.base_repository import BaseRepository
        repo = BaseRepository(supabase)
        success, res = repo.execute_query(
            supabase.table("archon_agents").select("*").eq("agent_key", key),
            "Fetch agent config"
        )
        if success and res.get("data"):
            agent_data = res["data"][0]
            agent_uuid = agent_data["id"]

            t_success, tools_res = repo.execute_query(
                supabase.table("archon_agent_tools").select("tool_name").eq("agent_id", agent_uuid),
                "Fetch agent tools"
            )
            tools_list = [row["tool_name"] for row in tools_res["data"]] if t_success and tools_res.get("data") else []

            # Mypy inference failure on module-level dict constant
            prompt_key = PROMPT_NAME_MAP[key] if key in PROMPT_NAME_MAP else f"{key.upper()}_SYSTEM_PROMPT"
            fallback_agent = FALLBACK_AGENT_CONFIG.get(key)
            default_fallback = prompt_service.get_prompt("GLOBAL_DEFAULT_FALLBACK", "You are a helpful AI assistant.")
            fallback_prompt = fallback_agent.get("system_prompt", default_fallback) if fallback_agent else default_fallback
            # Ensure fallback_prompt is a string
            str_fallback = str(fallback_prompt) if isinstance(fallback_prompt, list) else str(fallback_prompt)
            system_prompt = prompt_service.get_prompt(prompt_key, str_fallback)

            config: DynamicAgentConfig = {
                "name": agent_data["name"],
                "model_tier": agent_data["model_tier"],
                "system_prompt": system_prompt,
                "tools": tools_list,
            }
            if agent_data.get("default_tool"):
                config["default_tool"] = agent_data["default_tool"]
            return config
    except Exception as e:
        logger.warning(f"AgentRegistry: DB fetch failed for get_agent_config (agent_id={agent_id}), falling back. Error: {repr(e)}")

    fallback = FALLBACK_AGENT_CONFIG.get(key)
    if fallback:
        return fallback
    return None
