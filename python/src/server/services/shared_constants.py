# python/src/server/services/shared_constants.py
from dataclasses import dataclass
from enum import StrEnum


class RoleEnum(StrEnum):
    ADMIN = "admin"
    SYSTEM_ADMIN = "system_admin"
    MANAGER = "manager"
    MARKETING = "marketing"
    SALES = "sales"
    EMPLOYEE = "employee"
    MEMBER = "member"
    AI_AGENT = "ai_agent"
    PM = "pm"
    ENGINEER = "engineer"

class BlogStatusEnum(StrEnum):
    DRAFT = "draft"
    REVIEW = "review"
    CHANGES_REQUESTED = "changes_requested"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class StatusEnum(StrEnum):
    DRAFT = "draft"
    REVIEW = "review"
    CHANGES_REQUESTED = "changes_requested"
    PUBLISHED = "published"
    ARCHIVED = "archived"
    STARTING = "starting"
    RUNNING = "running"
    CRAWLING = "crawling"
    PROCESSING = "processing"

class TaskStatusEnum(StrEnum):
    TODO = "todo"
    DOING = "doing"
    REVIEW = "review"
    DONE = "done"
    PROCESSING = "processing"
    DISPATCHED = "dispatched"
    ERROR = "error"
    FAILED = "failed"
    COMPLETED = "completed"
    COMPLETE = "complete"


class LeadStatusEnum(StrEnum):
    NEW = "new"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    SHORTLISTED = "shortlisted"
    CONVERTED = "converted"
    DORMANT = "dormant"
    ARCHIVED = "archived"


class LeadTrackEnum(StrEnum):
    DAVID = "david"
    ALICE = "alice"
    BOTH = "both"
    REJECTED = "rejected"


class TaskFeatureEnum(StrEnum):
    GENERAL = "general"
    DAILY_EXECUTIVE_SUMMARY = "daily_executive_summary"
    MARKETING_DATA_DEEP_DIVE = "marketing_data_deep_dive"
    INFORMATION_REQUEST = "information_request"
    SALES_FOLLOWUP = "sales_followup"
    CONTENT_MARKETING = "content_marketing"


class WorkflowStatusEnum(StrEnum):
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class GoTrueCredentialErrorCode(StrEnum):
    INVALID_CREDENTIALS = "invalid_credentials"
    INVALID_GRANT = "invalid_grant"
    USER_NOT_FOUND = "user_not_found"


class PromptNameEnum(StrEnum):
    MAP_REDUCE_ALICE_PROMPT = "MAP_REDUCE_ALICE_PROMPT"
    MAP_REDUCE_BOB_PROMPT = "MAP_REDUCE_BOB_PROMPT"
    MAP_REDUCE_SYSTEM_PROMPT = "MAP_REDUCE_SYSTEM_PROMPT"
    MAP_REDUCE_SUPERVISOR_PROMPT = "MAP_REDUCE_SUPERVISOR_PROMPT"
    MAP_REDUCE_MONTHLY_SYSTEM_PROMPT = "MAP_REDUCE_MONTHLY_SYSTEM_PROMPT"
    MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT = "MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT"
    WORKFLOW_SUPERVISOR_GENERAL = "WORKFLOW_SUPERVISOR_GENERAL"
    WORKFLOW_SUPERVISOR_DAILY = "WORKFLOW_SUPERVISOR_DAILY"
    WORKFLOW_STRATEGIST_BOB = "WORKFLOW_STRATEGIST_BOB"
    WORKFLOW_WORKER_MARKETBOT = "WORKFLOW_WORKER_MARKETBOT"
    WORKFLOW_WORKER_SUMMARY = "WORKFLOW_WORKER_SUMMARY"
    WORKFLOW_SCIENTIST_DEVBOT = "WORKFLOW_SCIENTIST_DEVBOT"
    WORKFLOW_DATA_DAVID = "WORKFLOW_DATA_DAVID"
    DOCUMENT_AGENT_PROMPT = "document_agent_prompt"
    NEXUS_ORACLE_AGENT_PROMPT = "nexus_oracle_agent_prompt"
    RAG_AGENT_PROMPT = "rag_agent_prompt"
    DAILY_VOICE_BRIEF_ZH = "DAILY_VOICE_BRIEF_ZH"
    DAILY_VOICE_BRIEF_EN = "DAILY_VOICE_BRIEF_EN"
    EMERGENCY_VOICE_ALERT = "EMERGENCY_VOICE_ALERT"
    SALES_PITCH = "SALES_PITCH"
    DAVID_JOB_PITCH = "DAVID_JOB_PITCH"
    DUAL_TRACK_PITCH = "DUAL_TRACK_PITCH"


@dataclass(frozen=True)
class AgentNames:
    SUPERVISOR = "Supervisor (Group Chat)"
    MARKET_BOT = "MarketBot (Sales)"
    LIBRARIAN = "Librarian (Knowledge)"
    DEV_BOT = "DevBot (Engineering)"
    PO_BOT = "POBot (Product)"
    CLOCKWORK = "Clockwork (Ops)"


@dataclass(frozen=True)
class AgentUUIDs:
    """
    Physical Source of Truth for AI Agent Identities (Phase 4.6.47 Grounded).
    Eliminates hardcoded strings while maintaining test stability.
    """

    SUPERVISOR = "f0f00000-0000-0000-0000-000000000000"
    MARKET_BOT = "a11ce000-0000-0000-0000-000000000000"
    LIBRARIAN = "b0b00000-0000-0000-0000-000000000000"
    DEV_BOT = "e1682371-0000-0000-0000-000000000000"
    PO_BOT = "c0a00000-0000-0000-0000-000000000000"
    CLOCKWORK = "e1bf7a99-44bf-44ce-a460-cb4e31e798f4"


class ProcessingMode(StrEnum):
    """Processing modes for different workload types"""

    CPU_INTENSIVE = "cpu_intensive"  # AI summaries, embeddings, heavy computation
    IO_BOUND = "io_bound"  # Database operations, file I/O
    NETWORK_BOUND = "network_bound"  # External API calls, web requests
    WEBSOCKET_SAFE = "websocket_safe"  # Operations that need to yield for WebSocket health


# Known AI agent roles that can be assigned tasks
# SSOT: Default assignee for unassigned tasks
DEFAULT_ASSIGNEE = "Charlie"

AI_AGENT_ROLES = {
    AgentNames.SUPERVISOR: AgentUUIDs.SUPERVISOR,
    AgentNames.MARKET_BOT: AgentUUIDs.MARKET_BOT,
    AgentNames.LIBRARIAN: AgentUUIDs.LIBRARIAN,
    AgentNames.DEV_BOT: AgentUUIDs.DEV_BOT,
    AgentNames.PO_BOT: AgentUUIDs.PO_BOT,
    AgentNames.CLOCKWORK: AgentUUIDs.CLOCKWORK,
}


def normalize_agent_identity(agent_id_or_name: str | None) -> tuple[str, str]:
    """
    Resolves any agent UUID or display name to (canonical_uuid, display_name) using AI_AGENT_ROLES SSOT.
    If not an AI agent in AI_AGENT_ROLES, returns (str(agent_id_or_name), str(agent_id_or_name)).
    """
    if not agent_id_or_name:
        return "", ""

    raw = str(agent_id_or_name).strip()
    for role_name, role_uuid in AI_AGENT_ROLES.items():
        if raw == role_uuid or raw == role_name:
            return role_uuid, role_name

    for role_name, role_uuid in AI_AGENT_ROLES.items():
        if role_name.startswith(raw) or raw in role_name:
            return role_uuid, role_name

    return raw, raw
