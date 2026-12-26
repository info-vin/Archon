"""Consolidated Pydantic schemas for knowledge, visit logs, prompts, changes, and RAG APIs."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.server.services.crawling.clients.job104_client import JobData


class KnowledgeItemsResponse(BaseModel):
    items: list[dict[str, Any]] = Field(description="List of knowledge items")
    total: int = Field(description="Total number of items available")
    page: int = Field(description="Current page number")
    per_page: int = Field(description="Number of items per page")


class DatabaseMetricsResponse(BaseModel):
    sources_count: int = Field(description="Number of sources")
    pages_count: int = Field(description="Number of crawled pages")
    code_examples_count: int = Field(description="Number of code examples")
    timestamp: str = Field(description="Timestamp of the metrics snapshot")
    average_pages_per_source: float = Field(description="Average pages per source")


class VisitLogResponse(BaseModel):
    id: str | None = Field(default=None, description="Visit log ID")
    user_id: str | None = Field(default=None, description="User ID")
    customer_id: str | None = Field(default=None, description="Customer ID")
    lead_id: str | None = Field(default=None, description="Lead ID")
    latitude: float | None = Field(default=None, description="Latitude")
    longitude: float | None = Field(default=None, description="Longitude")
    location_address: str | None = Field(default=None, description="Location address")
    voice_transcript: str | None = Field(default=None, description="Voice transcript")
    summary: str | None = Field(default=None, description="AI summary")
    follow_up_tasks: list[str] | None = Field(default=None, description="Follow up tasks")
    audio_url: str | None = Field(default=None, description="Audio file URL")
    image_urls: list[str] | None = Field(default=None, description="Image URLs")
    created_at: str | datetime | None = Field(default=None, description="Created timestamp")
    updated_at: str | datetime | None = Field(default=None, description="Updated timestamp")
    visit_type: str | None = Field(default=None, description="Visit type")
    scheduling_recommendation: dict[str, Any] | None = Field(
        default=None, description="Dynamic scheduling recommendation"
    )


class AttendanceStatusResponse(BaseModel):
    status: str | None = Field(default=None, description="Attendance status")
    clock_in_time: str | datetime | None = Field(default=None, description="Clock in time")
    id: str | None = Field(default=None, description="Attendance log ID")
    user_id: str | None = Field(default=None, description="User ID")
    clock_out_time: str | datetime | None = Field(default=None, description="Clock out time")
    latitude: float | None = Field(default=None, description="Latitude")
    longitude: float | None = Field(default=None, description="Longitude")
    location_name: str | None = Field(default=None, description="Location name")
    created_at: str | datetime | None = Field(default=None, description="Created timestamp")
    updated_at: str | datetime | None = Field(default=None, description="Updated timestamp")


class PromptMetadata(BaseModel):
    group: str | None = None
    subgroup: str | None = None
    target_file: str | None = None
    theme: str | None = None

    class Config:
        extra = "allow"


class PromptResponse(BaseModel):
    id: str | None = None
    prompt_name: str
    prompt: str
    description: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    is_system_protected: bool = False
    category: str = "SYSTEM_AGENT"
    metadata: dict[str, Any] = Field(default_factory=dict)


class PromptUpdateRequest(BaseModel):
    content: str | None = None
    prompt: str | None = None
    description: str | None = None
    category: str | None = None
    metadata: dict[str, Any] | None = None


class PromptUpdateResponse(BaseModel):
    status: str = Field(description="Status of the update operation, e.g. 'success'")
    prompt: PromptResponse | dict[str, Any] = Field(description="Updated prompt details")


class FileChangePayload(BaseModel):
    file_path: str | None = Field(None, description="Path of the file being changed")
    old_content: str | None = Field(None, description="Original content of the file")
    new_content: str | None = Field(None, description="Proposed new content of the file")
    created_by: str | None = Field(None, description="User ID of the creator")
    created_by_dept: str | None = Field(None, description="Department of the creator")
    change_summary: str | None = Field(None, description="Summary description of the change")

    model_config = ConfigDict(extra="allow")


class ProposalResponse(BaseModel):
    id: str | None = Field(None, description="Unique identifier of the proposal")
    created_at: str | None = Field(None, description="Timestamp when proposal was created")
    status: str | None = Field(None, description="Status of the proposal (e.g. pending, approved, rejected)")
    type: str | None = Field(None, description="Type of change proposal")
    request_payload: FileChangePayload | dict[str, Any] | None = Field(
        None, description="Payload details of the proposal"
    )
    approved_by: str | None = Field(None, description="User ID who approved or rejected")
    approved_at: str | None = Field(None, description="Timestamp when decision was made")
    executed_at: str | None = Field(None, description="Timestamp when proposal was executed")
    execution_log: str | None = Field(None, description="Log output from execution")

    model_config = ConfigDict(from_attributes=True)


class CreateProposalRequest(BaseModel):
    file_path: str = Field(..., description="Path of the target file to modify")
    new_content: str = Field(..., description="New content for the target file")
    summary: str = Field("AI Generated Fix", description="Summary description of the proposed change")


class ProposalActionResultResponse(BaseModel):
    status: str = Field(..., description="Resulting status of the action")
    message: str = Field(..., description="Human-readable result message")
    details: ProposalResponse | dict[str, Any] = Field(..., description="Details of the updated proposal")


class RagSearchRequest(BaseModel):
    query: str = Field(..., description="The query string to search for")
    match_count: int = Field(default=10, description="Number of results to return")
    similarity_threshold: float = Field(
        default=0.82, description="Minimum similarity threshold for vector search (noise filtering)"
    )
    filter_dict: dict[str, Any] | None = Field(default_factory=dict, description="Metadata filter (JSONB)")
    source_filter: str | None = Field(default=None, description="Optional source ID filter")
    truncate_dim: int | None = Field(default=None, description="MRL truncate dimension to reduce AP cost")
    equipped_model: str | None = Field(default=None, description="Model equipped by the teammate")
    allow_react: bool = Field(default=False, description="Whether to allow ReAct multi-step reasoning")


class GraphSearchRequest(BaseModel):
    start_entity_name: str = Field(..., description="The starting entity name to begin traversal")
    max_hops: int = Field(default=2, description="Maximum number of hops for reasoning")


class GraphPathResponse(BaseModel):
    path: str
    hop_count: int
    final_entity: str


class GraphSearchResponse(BaseModel):
    status: str = "success"
    results: list[GraphPathResponse]


class RagChunkResponse(BaseModel):
    id: int
    url: str
    chunk_number: int
    content: str
    metadata: dict[str, Any]
    source_id: str
    similarity: float
    match_type: str
    cdn_content: Any = None


class RagSearchResponse(BaseModel):
    status: str = "success"
    results: list[RagChunkResponse]


class SearchCodeArgs(BaseModel):
    """Arguments for searching the codebase."""

    query: str = Field(..., description="The code pattern or keyword to search for (e.g., 'get_supabase_client').")
    source_id: str | None = Field(None, description="Optional source ID to filter search.")


class RagSearchArgs(BaseModel):
    """Arguments for searching the knowledge base."""

    query: str = Field(..., description="Technical query (e.g., 'FastAPI middleware CORS').")


class GenerateLogoArgs(BaseModel):
    """Arguments for generating an SVG logo."""

    prompt: str = Field(..., description="Detailed description of the logo (e.g., 'A minimalist geometric ant').")
    style: Literal["minimalist", "neon", "corporate", "geometric"] = Field(
        "minimalist", description="The visual style of the logo."
    )


def _validate_idempotency_token(value: str | None, field_name: str) -> str:
    if value is None:
        raise ValueError(f"{field_name} cannot be null when provided")
    if not value or value.strip() != value or len(value) > 128:
        raise ValueError(f"{field_name} must be 1..128 chars without leading/trailing whitespace")
    return value


class LeadsIngestRequest(BaseModel):
    """Batch job-listing payload pushed from external edge harvesters (e.g. Grok Cloud VM)."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, description="Stable run identifier for idempotency")
    batch_id: str | None = Field(default=None, description="Stable batch identifier within a run")
    jobs: list[JobData] = Field(..., min_length=1, max_length=100, description="Raw job listings to evaluate and save.")

    @model_validator(mode="after")
    def _validate_idempotency_pair(self) -> "LeadsIngestRequest":
        has_run = "run_id" in self.model_fields_set
        has_batch = "batch_id" in self.model_fields_set
        if has_run != has_batch:
            raise ValueError("run_id and batch_id must both be provided or both omitted")
        if has_run:
            _validate_idempotency_token(self.run_id, "run_id")
            _validate_idempotency_token(self.batch_id, "batch_id")
        return self


class LeadsIngestResponse(BaseModel):
    status: str = Field(default="success", description="Ingestion status")
    received: int = Field(..., description="Number of jobs received")
    saved: int = Field(..., description="Number of qualified/archived leads persisted")


class TriggerDownstreamRequest(BaseModel):
    """Optional idempotency payload for triggering downstream lead events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, description="Stable run identifier for downstream deduplication")

    @model_validator(mode="after")
    def _validate_run_id(self) -> "TriggerDownstreamRequest":
        if "run_id" in self.model_fields_set:
            _validate_idempotency_token(self.run_id, "run_id")
        return self


class CredentialCreate(BaseModel):
    key: str
    value: str
    is_encrypted: bool = False
    category: str = "ai"
    description: str | None = None


class CredentialResponse(BaseModel):
    key: str
    value: str | None = None
    encrypted_value: str | None = None
    is_encrypted: bool = False
    category: str | None = None
    description: str | None = None
    updated_at: str | None = None


class CredentialStatusItem(BaseModel):
    key: str
    has_value: bool


class CredentialStatusRequest(BaseModel):
    keys: list[str]


class UserUpdateRequest(BaseModel):
    name: str | None = None
    full_name: str | None = None
    avatar: str | None = None
    role: str | None = None
    department: str | None = None


class SettingsDatabaseMetricsResponse(BaseModel):
    status: str
    database: str
    tables: dict[str, Any]
    total_records: int
    timestamp: str


class UserPasswordResetResponse(BaseModel):
    success: bool
    message: str


class CredentialDeleteResponse(BaseModel):
    status: str
    success: bool


class CredentialUpdateResponse(BaseModel):
    success: bool
    message: str


class CredentialsByCategoryResponse(BaseModel):
    credentials: dict[str, Any]


class SingleCredentialResponse(BaseModel):
    key: str
    value: Any
    is_encrypted: bool | None = False
    category: str | None = None


class LeadReceiptStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["ingest", "trigger-downstream"]
    run_id: str
    batch_id: str | None = None
    jobs: list[JobData] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _validate_fields(self) -> "LeadReceiptStatusRequest":
        _validate_idempotency_token(self.run_id, "run_id")
        if self.action == "ingest":
            if self.batch_id is None:
                raise ValueError("batch_id is required when action is ingest")
            _validate_idempotency_token(self.batch_id, "batch_id")
            if self.jobs is None:
                raise ValueError("jobs is required when action is ingest")
        elif self.batch_id is not None or self.jobs is not None:
            raise ValueError("batch_id and jobs must be omitted when action is trigger-downstream")
        return self


class LeadReceiptStatusResponse(BaseModel):
    protocol_version: str
    status: Literal["not_found", "pending", "completed", "failed"]
    action: Literal["ingest", "trigger-downstream"]
    run_id: str
    batch_id: str
    response: dict[str, Any] | None = None
    items: list[dict[str, Any]] | None = None
