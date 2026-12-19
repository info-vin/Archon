import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from supabase import Client

from ..config.logfire_config import get_logger
from ..repositories.knowledge_repository import KnowledgeRepository
from ..services.source_management_service import SourceManagementService, extract_source_summary, update_source_info
from ..utils import get_supabase_client
from .knowledge import KnowledgeChunkingService
from .librarian.business_archiver import BusinessArchiver, FailureCaseMetadataDTO
from .shared_constants import AgentUUIDs

logger = get_logger(__name__)


class FileArchiver:
    def __init__(
        self,
        supabase: "Client | None" = None,
        repo: KnowledgeRepository | None = None,
        chunker: KnowledgeChunkingService | None = None,
    ) -> None:
        self.supabase = supabase or get_supabase_client()
        self.repo = repo or KnowledgeRepository(self.supabase)
        self.chunker = chunker or KnowledgeChunkingService()

    async def archive_file(
        self,
        file_name: str,
        content: str,
        file_path: str,
        knowledge_type: str = "technical",
        authority_level: str = "normal",
    ) -> str:
        """Archives a local file into the knowledge base."""
        try:
            safe_name = "".join(c for c in file_name if c.isalnum()).lower()
            unique_suffix = str(uuid.uuid4())[:8]
            source_id = f"file-{safe_name}-{unique_suffix}"

            title = file_name
            word_count = len(content.split())
            tags = ["file_upload", "seeded_knowledge"]  # 合法
            if authority_level == "high":
                tags.append("policy")

            summary = await extract_source_summary(source_id, content)
            logger.info(f"Librarian: Archiving file | source_id={source_id} | file={file_name}")

            await update_source_info(
                client=self.supabase,
                source_id=source_id,
                summary=summary,
                word_count=word_count,
                content=content,
                knowledge_type=knowledge_type,
                tags=tags,
                source_display_name=title,
                original_url=f"file://{file_path}",
            )

            page_data_list = await self.chunker.process_document_into_pages(
                source_id=source_id,
                content=content,
                base_url=f"file://{file_path}",
                metadata={"knowledge_type": knowledge_type, "tags": tags, "file_path": file_path},
                title_prefix=title,
            )
            if page_data_list:
                self.repo.insert_crawled_page(page_data_list)

            self.repo.insert_document_version(
                document_id=source_id,
                field_name="knowledge_file",
                change_summary=f"Indexed local file: {file_name}",
                content={"source_id": source_id, "file": file_name, "path": file_path},
                created_by=AgentUUIDs.LIBRARIAN,
            )
            return source_id
        except Exception as e:
            logger.error(f"Librarian: Failed to archive file {file_name} | error={str(e)}")
            return ""


from .librarian.web_archiver import WebArchiver  # noqa: E402


class LibrarianService:
    """
    Facade for Librarian operations, delegating to specialized archivers.
    """

    def __init__(self, supabase: "Client | None" = None) -> None:
        self.supabase = supabase or get_supabase_client()
        self.source_service = SourceManagementService(self.supabase)
        self.repo = KnowledgeRepository(self.supabase)
        self.chunker = KnowledgeChunkingService()

        self.file_archiver = FileArchiver(self.supabase, self.repo, self.chunker)
        self.web_archiver = WebArchiver(self.supabase, self.repo, self.file_archiver)
        self.business_archiver = BusinessArchiver(self.supabase, self.repo)

    async def archive_any_url(self, url: str, user_role: str = "member", depth: int = 0, max_depth: int = 1) -> str:
        return await self.web_archiver.archive_any_url(url, user_role, depth, max_depth)

    async def archive_web_research(self, query: str, content: str, references: list[str]) -> str:
        return await self.web_archiver.archive_web_research(query, content, references)

    async def archive_file(
        self,
        file_name: str,
        content: str,
        file_path: str,
        knowledge_type: str = "technical",
        authority_level: str = "normal",
    ) -> str:
        return await self.file_archiver.archive_file(file_name, content, file_path, knowledge_type, authority_level)

    async def archive_sales_pitch(self, company: str, job_title: str, content: str, references: list[str]) -> str:
        return await self.business_archiver.archive_sales_pitch(company, job_title, content, references)

    async def get_style_constraints(self, category: str = "marketing") -> str:
        return await self.business_archiver.get_style_constraints(category)

    async def archive_failure_case(
        self,
        content: str,
        reason: str,
        company: str,
        job_title: str,
        metadata: FailureCaseMetadataDTO | None = None,
    ) -> str:
        return await self.business_archiver.archive_failure_case(content, reason, company, job_title, metadata)

    async def archive_style_critique(self, post_title: str, original_content: str, review_notes: str) -> str:
        return await self.business_archiver.archive_style_critique(post_title, original_content, review_notes)

    async def archive_verified_case_study(
        self, post_id: str, title: str, content: str, excerpt: str = ""
    ) -> str:
        return await self.business_archiver.archive_verified_case_study(post_id, title, content, excerpt)
