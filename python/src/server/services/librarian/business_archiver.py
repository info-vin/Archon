import uuid
from datetime import datetime
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from supabase import Client

from ...config.logfire_config import get_logger
from ...repositories.knowledge_repository import KnowledgeRepository
from ...services.embeddings.embedding_service import create_embedding
from ...services.source_management_service import update_source_info
from ...utils import get_supabase_client
from ..shared_constants import AgentUUIDs

logger = get_logger(__name__)


class FailureCaseMetadataDTO(TypedDict, total=False):
    outcome: str
    reason: str
    company: str
    job: str
    lead_id: str



class BusinessArchiver:
    def __init__(
        self,
        supabase: "Client | None" = None,
        repo: KnowledgeRepository | None = None,
    ) -> None:
        self.supabase = supabase or get_supabase_client()
        self.repo = repo or KnowledgeRepository(self.supabase)

    async def _generate_valid_embedding(self, text: str, context: str) -> list[float]:
        """Generate a non-empty, non-zero embedding vector; fail fast to avoid storing null/corrupted embeddings."""
        vector = await create_embedding((text or "")[:8000])
        if not vector or not any(v != 0 for v in vector):
            raise ValueError(f"Invalid or empty embedding generated for {context}")
        return vector

    async def archive_sales_pitch(self, company: str, job_title: str, content: str, references: list[str]) -> str:
        """
        Archives a generated sales pitch into the knowledge base.
        """
        try:
            # 1. Generate unique Source ID
            safe_company = "".join(c for c in company if c.isalnum()).lower()
            unique_suffix = str(uuid.uuid4())[:8]
            source_id = f"pitch-{safe_company}-{unique_suffix}"

            # 2. Prepare Metadata
            title = f"Pitch: {company} - {job_title}"
            summary = f"Auto-generated sales pitch for {job_title} at {company}."
            word_count = len(content.split())
            tags = ["sales_pitch", "outbound", "email"] # 合法
            if references:
                tags.append("has_references")

            metadata = {
                "knowledge_type": "sales_pitch",
                "tags": tags,
                "references": references,
                "target_company": company,
                "target_job": job_title,
                "source_type": "generated",
                "auto_generated": True,
                "created_at": datetime.now().isoformat(),
            }

            logger.info(f"Librarian: Archiving pitch | source_id={source_id} | company={company}")

            # 3. Generate valid embedding BEFORE writing source/page (fail-fast: never store null/zero embeddings)
            embedding_vector = await self._generate_valid_embedding(content, f"pitch:{source_id}")

            # 4. Create Source Info (archon_sources)
            await update_source_info(
                client=self.supabase,
                source_id=source_id,
                summary=summary,
                word_count=word_count,
                content=content,
                knowledge_type="sales_playbook",
                tags=tags,
                source_display_name=title,
            )

            # 5. Insert Content (archon_crawled_pages)
            page_data = {
                "source_id": source_id,
                "url": f"generated://pitch/{source_id}",
                "chunk_number": 0,
                "content": content,
                "embedding": embedding_vector,
                "metadata": {**metadata, "title": title, "category": "sales_playbook", "department": "Sales"},
            }

            self.repo.execute_query(
                self.supabase.table("archon_crawled_pages").delete().eq("source_id", source_id),  # 合法
                f"Clear prior chunks for {source_id}",
            )
            self.repo.insert_crawled_page(page_data)

            # 5. Record version
            self.repo.insert_document_version(
                document_id=source_id,
                field_name="sales_pitch",
                change_summary=f"Archived generated pitch for {company}",
                content={"source_id": source_id, "company": company, "job": job_title},
                created_by=AgentUUIDs.LIBRARIAN,
            )

            logger.info(f"Librarian: Pitch archived successfully | source_id={source_id}")
            return source_id

        except Exception as e:
            logger.error(f"Librarian: Failed to archive pitch | error={str(e)}")
            return ""

    async def get_style_constraints(self, category: str = "marketing") -> str:
        """
        Retrieves physical brand voice constraints and style rules from the knowledge base.
        Fulfills EXP-03 (Creative Resilience) requirements for Phase 4.6.46.
        """
        try:
            # Query for style lessons and brand voice rules
            success, res_dict = self.repo.execute_query(
                self.supabase.table("archon_sources") # 合法
                .select("title, summary")
                .ilike("source_id", "style-lesson-%")
                .limit(5),
                error_context="Failed to fetch style constraints"
            )

            rules = []
            if success and res_dict.get("data"):
                for entry in res_dict["data"]:
                    rules.append(f"Rule: {entry.get('title')}\nConstraint: {entry.get('summary')}")

            if not rules:
                return "No specific brand voice constraints found. Use professional, data-driven tone."

            return "\n---\n".join(rules)
        except Exception as e:
            logger.warning(f"Librarian: Failed to fetch style constraints: {e}")
            return ""

    async def archive_failure_case(
        self,
        content: str,
        reason: str,
        company: str,
        job_title: str,
        metadata: FailureCaseMetadataDTO | None = None,
    ) -> str:
        """
        Archives a failed sales lead or rejected content as negative expertise.
        """
        try:
            unique_id = str(uuid.uuid4())[:8]
            source_id = f"fail-{company.lower().replace(' ', '-')}-{unique_id}"

            tags = ["failure_case", "risk_factor", "lesson_learned"] # 合法
            title = f"Failure Analysis: {company} - {job_title}"
            summary = f"Loss analysis for {company}. Reason: {reason}"

            full_content = (
                f"# Failure Analysis Report\n"
                f"**Entity**: {company} | **Context**: {job_title}\n"
                f"**Root Cause**: {reason}\n\n"
                f"## Full Context\n{content}"
            )

            embedding_vector = await self._generate_valid_embedding(full_content, f"failure:{source_id}")
            await update_source_info(
                client=self.supabase,
                source_id=source_id,
                summary=summary,
                word_count=len(full_content.split()),
                content=full_content,
                knowledge_type="sales_playbook",
                tags=tags,
                source_display_name=title,
            )

            page_data = {
                "source_id": source_id,
                "url": f"analysis://failure/{source_id}",
                "chunk_number": 0,
                "content": full_content,
                "embedding": embedding_vector,
                "metadata": {
                    "outcome": "failure",
                    "reason": reason,
                    "company": company,
                    "job": job_title,
                    **(metadata or {}),
                },
            }
            self.repo.execute_query(
                self.supabase.table("archon_crawled_pages").delete().eq("source_id", source_id),  # 合法
                f"Clear prior chunks for {source_id}",
            )
            self.repo.insert_crawled_page(page_data)

            return source_id

        except Exception as e:
            logger.error(f"Librarian: Failed to archive failure case: {e}")
            return ""

    async def archive_style_critique(self, post_title: str, original_content: str, review_notes: str) -> str:
        """
        Processes manager's review notes to extract reusable style constraints.
        """
        source_id = ""
        try:
            from google import genai
            from google.genai import types

            from src.server.services.prompt_service import prompt_service

            from ...config.model_ssot import SYSTEM_MODELS
            from ..llm.gemini_client import generate_content_with_fallback

            prompt_template = prompt_service.get_prompt("AI_STYLE_AUDITOR")
            extraction_prompt = prompt_template.format(post_title=post_title, review_notes=review_notes)

            response = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=extraction_prompt,
                config=types.GenerateContentConfig(temperature=0.1),
                client_cls=genai.Client,
                context_label="BusinessArchiver",
            )
            extracted_rules = response.text

            unique_id = str(uuid.uuid4())[:8]
            source_id = f"style-lesson-{unique_id}"
            tags = ["brand_voice_constraint", "style_lesson", "bob_feedback"] # 合法

            summary = f"Style lesson learned from rejection of '{post_title}'"
            full_lesson = (
                f"# Style Lesson: {post_title}\n"
                f"## Feedback Received\n{review_notes}\n\n"
                f"## Extracted Constraints\n{extracted_rules}\n"
            )

            embedding_vector = await self._generate_valid_embedding(full_lesson, f"style:{source_id}")
            await update_source_info(
                client=self.supabase,
                source_id=source_id,
                summary=summary,
                word_count=len(full_lesson.split()),
                content=full_lesson,
                knowledge_type="editorial_constraint",
                tags=tags,
                source_display_name=f"Style Lesson: {post_title}",
            )

            page_data = {
                "source_id": source_id,
                "url": f"lesson://style/{source_id}",
                "chunk_number": 0,
                "content": full_lesson,
                "embedding": embedding_vector,
                "metadata": {
                    "type": "style_constraint",
                    "category": "editorial_constraint",
                    "department": "Marketing",
                    "tags": tags,
                    "post_title": post_title,
                },
            }
            self.repo.execute_query(
                self.supabase.table("archon_crawled_pages").delete().eq("source_id", source_id),  # 合法
                f"Clear prior chunks for {source_id}",
            )
            self.repo.insert_crawled_page(page_data)

            return source_id

        except Exception as e:
            logger.error(f"Librarian: Failed to archive style critique: {e}")
            return ""

    async def archive_verified_case_study(
        self, post_id: str, title: str, content: str, excerpt: str = ""
    ) -> str:
        """Archive an approved published blog post into RAG as a verified B2B case study."""
        try:
            safe_id = "".join(c for c in post_id if c.isalnum() or c == "-")[:24]
            source_id = f"case-{safe_id}"
            summary = (excerpt or title)[:240]
            tags = ["verified_case_study", "published_blog", "b2b_case"]  # 合法
            full_text = f"# {title}\n\n{content}".strip()

            embedding_vector = await self._generate_valid_embedding(full_text, f"case:{source_id}")
            await update_source_info(
                client=self.supabase,
                source_id=source_id,
                summary=summary,
                word_count=len(full_text.split()),
                content=full_text,
                knowledge_type="verified_case_study",
                tags=tags,
                source_display_name=title,
            )
            self.repo.execute_query(
                self.supabase.table("archon_crawled_pages").delete().eq("source_id", source_id),  # 合法
                f"Clear prior chunks for {source_id}",
            )
            self.repo.insert_crawled_page(
                {
                    "source_id": source_id,
                    "url": f"blog://verified/{post_id}",
                    "chunk_number": 0,
                    "content": full_text,
                    "embedding": embedding_vector,
                    "metadata": {
                        "category": "verified_case_study",
                        "department": "Marketing",
                        "post_id": post_id,
                        "title": title,
                        "tags": tags,
                        "verified": True,
                    },
                }
            )
            return source_id
        except Exception as e:
            logger.error(f"Librarian: Failed to archive verified case study {post_id}: {e}")
            return ""
