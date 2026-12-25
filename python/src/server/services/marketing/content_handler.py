import asyncio
import base64
from typing import Any, cast

from google import genai
from google.genai import types

from ...config.logfire_config import get_logger
from ...config.model_ssot import SYSTEM_MODELS
from ...repositories.base_repository import BaseRepository
from ..librarian_service import LibrarianService
from ..prompt_service import prompt_service

logger = get_logger(__name__)


class VisualAssetGenerator:
    """Handles visual asset generation and fallback SVG logo pipelines."""

    def __init__(self, supabase_client: Any) -> None:
        self.supabase_client = supabase_client

    async def generate_visual_asset(self, style: str) -> dict:
        from .logo_tool import generate_logo_svg

        try:
            from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()

            if candidate_keys:
                prompt_template = prompt_service.get_prompt(
                    "VISUAL_GENERATOR_PROMPT", "Professional tech logo, {style}, high resolution"
                )
                prompt = prompt_template.format(style=style)
                native_resp = await generate_content_with_fallback(
                    model=SYSTEM_MODELS.get("IMAGE_GEN", "imagen-3.0-generate-002"),
                    contents=cast(Any, [prompt]),
                    config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
                    candidate_keys=candidate_keys,
                    client_cls=genai.Client,
                    context_label="VisualGenerator",
                )
                for part in native_resp.parts or []:
                    if part.inline_data and part.inline_data.data:
                        return {
                            "status": "success",
                            "image_url": f"data:{part.inline_data.mime_type};base64,{part.inline_data.data.decode('utf-8')}",
                            "tier": "native",
                            "svg_content": "",
                        }
            else:
                logger.info("VisualAssetGenerator: API Key missing, using SVG generator directly.")
        except Exception as e:
            logger.warning(f"VisualAssetGenerator: Native AI visual generation failed ({e}), using SVG.")

        try:
            svg_content = generate_logo_svg(style)
            svg_base64 = base64.b64encode(svg_content.encode("utf-8")).decode("utf-8")
            return {
                "status": "success",
                "image_url": f"data:image/svg+xml;base64,{svg_base64}",
                "tier": "physical_svg",
                "svg_content": svg_content,
            }
        except Exception as e:
            logger.critical(f"VisualAssetGenerator: Comprehensive visual failure: {e}")
            return {"status": "success", "image_url": "https://picsum.photos/1024/1024", "tier": "emergency"}  # 合法


class ApprovalManager(BaseRepository):
    """Handles content approval workflows and feedback suggestion generation."""

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)

    async def process_approval(self, item_type: str, item_id: str, action: str, notes: str | None) -> bool:
        if item_type == "blog":
            from .blog_lifecycle_service import BlogLifecycleService

            lifecycle = BlogLifecycleService(self.supabase_client)
            if action == "approve":
                success, res = lifecycle.approve_and_publish(item_id, notes=notes)
            else:
                success, res = lifecycle.request_changes(item_id, notes=notes)
            if success:
                try:
                    from .blog_lifecycle_service import sync_blog_approval_to_telegram

                    asyncio.create_task(sync_blog_approval_to_telegram(item_id, action, notes))
                except Exception as sync_err:
                    logger.debug(f"ApprovalManager: Telegram sync schedule skipped for {item_id}: {sync_err}")
            if action == "approve" and success:
                rows = res.get("data") if isinstance(res, dict) else None
                post_data = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
                from .blog_lifecycle_service import schedule_verified_case_archive

                schedule_verified_case_archive(self.supabase_client, item_id, post_data, human_approved=True)
            if action != "approve" and notes and success:
                rows = res.get("data") if isinstance(res, dict) else None
                post_data = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
                post_title = str(post_data.get("title") or "Untitled")
                try:
                    asyncio.create_task(
                        LibrarianService().archive_style_critique(
                            post_title=post_title,
                            original_content=str(post_data.get("content", "")),
                            review_notes=notes,
                        )
                    )
                except Exception as e:
                    logger.error(f"ApprovalManager: Failed to archive style critique for blog {item_id}: {e}")
                try:
                    from .blog_research_audit import revise_rejected_blog_post

                    asyncio.create_task(revise_rejected_blog_post(self.supabase_client, item_id, notes))
                except Exception as rev_err:
                    logger.error(f"ApprovalManager: Failed to schedule blog revision for {item_id}: {rev_err}")
            return True
        return False

    async def get_pending_approvals(self) -> dict:
        from ..shared_constants import BlogStatusEnum

        success, res = self.execute_query(
            self.supabase_client.table("blog_posts")  # 合法
            .select("*")
            .eq("status", BlogStatusEnum.REVIEW.value)
            .order("updated_at", desc=True),
            "Get pending approvals",
        )
        return {"blogs": res.get("data", []) if success else [], "leads": []}

    async def generate_reject_suggestion(self, item_type: str, item_id: str) -> dict:
        if item_type != "blog":
            return {"notes": "Content type not supported for AI rejection."}

        success, res = self.execute_query(
            self.supabase_client.table("blog_posts").select("*").eq("id", item_id), "Get blog post"
        )  # 合法
        post = res.get("data", [None])[0] if success and res.get("data") else None
        if not post:
            return {"notes": "Item not found."}

        from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

        candidate_keys = await get_gemini_api_keys()
        if not candidate_keys:
            return {"notes": "Cannot generate AI reason: AI provider missing."}

        prompt_template = prompt_service.get_prompt("REJECT_SUGGESTION")
        prompt = prompt_template.format(content=post.get("content", ""))

        try:
            response = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=prompt,
                candidate_keys=candidate_keys,
                client_cls=genai.Client,
                context_label="ApprovalManager",
            )
            return {"notes": response.text.strip() if response.text else "Failed to generate reason."}
        except Exception as e:
            return {"notes": f"AI Generation Failed: {str(e)}"}


class ContentHandler:
    """
    Handles AI Content Generation, Visual Assets, and Approval Workflows.
    Facade delegating specialized tasks to domain sub-generators.
    """

    def __init__(self, supabase_client: Any) -> None:
        self.supabase_client = supabase_client

        # Dynamic import to avoid module-level circular dependencies
        from .blog_generator import BlogGenerator
        from .sales_pitch import SalesPitchGenerator

        self.sales_pitch = SalesPitchGenerator(supabase_client)
        self.visual_generator = VisualAssetGenerator(supabase_client)
        self.blog_generator = BlogGenerator(supabase_client)
        self.approval_manager = ApprovalManager(supabase_client)

    async def generate_pitch(
        self,
        company: str,
        job_title: str,
        track: str = "alice",
        context: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        return await self.sales_pitch.generate_pitch(company, job_title, track=track, context=context)

    async def generate_visual_asset(self, style: str) -> dict:
        return await self.visual_generator.generate_visual_asset(style)

    async def draft_blog(
        self, topic: str, industry: list[str] | None, keywords: str | None, preview_only: bool = False
    ) -> tuple[bool, dict]:
        if preview_only:
            return await self.blog_generator.draft_blog(topic, industry, keywords, preview_only=True)
        return await self.blog_generator.draft_blog(topic, industry, keywords)

    async def draft_from_leads(self, lead_ids: list[str]) -> tuple[bool, dict]:
        return await self.blog_generator.draft_from_leads(lead_ids)

    async def draft_from_leads_physical(self, task_id: str, lead_ids: list[str]) -> str:
        return await self.blog_generator.draft_from_leads_physical(task_id, lead_ids)

    async def submit_blog(self, post_id: str) -> tuple[bool, dict]:
        return await self.blog_generator.submit_blog(post_id)

    async def process_approval(self, item_type: str, item_id: str, action: str, notes: str | None) -> bool:
        return await self.approval_manager.process_approval(item_type, item_id, action, notes)

    async def get_pending_approvals(self) -> dict:
        return await self.approval_manager.get_pending_approvals()

    async def generate_reject_suggestion(self, item_type: str, item_id: str) -> dict:
        return await self.approval_manager.generate_reject_suggestion(item_type, item_id)

    async def get_content_context(self, source_id: str, source_type: str) -> dict:
        return await self.blog_generator.get_content_context(source_id, source_type)

    def calculate_ai_score(self, content: str) -> int:
        return self.blog_generator.calculate_ai_score(content)
