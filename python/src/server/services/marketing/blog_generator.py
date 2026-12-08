import asyncio
import uuid
from datetime import datetime
from typing import Any

from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...repositories.base_repository import BaseRepository
from ...utils import safe_json_loads
from ..guardrail_service import GuardrailService
from ..librarian_service import LibrarianService
from ..prompt_service import prompt_service
from ..token_usage_service import TokenUsageService
from .content_handler import get_logger

logger = get_logger(__name__)




class BlogGenerator(BaseRepository):
    """Handles blog drafting and automated generation from leads using RAG."""

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)

    async def draft_blog(
        self, topic: str, industry: list[str] | None, keywords: str | None, preview_only: bool = False
    ) -> tuple[bool, dict]:
        is_valid, err = GuardrailService.validate_input(f"{topic} {keywords or ''}")
        if not is_valid:
            return False, {"error_code": 400, "message": f"Guardrail Violation: {err}"}

        try:
            context_text = await self._get_expert_style_context(f"{topic} {industry}")
            from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                return False, {"error_code": 401, "message": "API Key missing"}

            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
            google_search_tool = types.Tool(google_search=types.GoogleSearch())

            prompt_contents = f"Topic: {topic}\nContext: {context_text}"
            if industry:
                prompt_contents += f"\nTarget Industry: {', '.join(industry)}"
            if keywords:
                prompt_contents += f"\nInstruction / Keywords: {keywords}"

            response = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=prompt_contents,
                config=types.GenerateContentConfig(
                    system_instruction=sys_prompt, response_mime_type="application/json", tools=[google_search_tool]
                ),
                candidate_keys=candidate_keys,
                client_cls=genai.Client,
                context_label="BlogGenerator.draft_blog",
            )

            # Token Usage
            try:
                from ..agent_registry import get_agent_uuid

                agent_uuid = get_agent_uuid("market-bot")
                asyncio.create_task(
                    TokenUsageService.log_usage(
                        request_id=f"blog-{uuid.uuid4().hex[:8]}",
                        user_id=agent_uuid,
                        model=SYSTEM_MODELS["DEFAULT_TEXT"],
                        provider="google",
                        input_tokens=getattr(response.usage_metadata, "prompt_token_count", 0) or 0,
                        output_tokens=getattr(response.usage_metadata, "candidates_token_count", 0) or 0,
                        context_type="blog_generation",
                    )
                )
            except Exception as log_err:
                logger.warning(f"BlogGenerator: Failed to log blog tokens: {log_err}")

            if not response.text:
                return False, {"error": "AI Empty response"}

            result = safe_json_loads(response.text)
            is_safe, audit = GuardrailService.audit_output(str(result.get("content", "")), context_text)
            if not is_safe:
                return False, {"error_code": 422, "message": f"AI Output Blocked: {audit}"}

            new_post = {
                "title": str(result.get("title", "Untitled")),
                "content": str(result.get("content", "")),
                "excerpt": str(result.get("excerpt", "")),
                "status": "review",
                "ai_score": self.calculate_ai_score(str(result.get("content", ""))),
                "image_url": "https://picsum.photos/seed/market/1024/1024", # 合法
            }
            if not preview_only:
                self.execute_query(self.supabase_client.table("blog_posts").insert(new_post), "Insert new post") # 合法
            return True, {
                "title": new_post["title"],
                "content": new_post["content"],
                "excerpt": new_post["excerpt"],
                "status": "review",
            }
        except Exception as e:
            logger.error(f"BlogGenerator: Blog drafting failed: {e}")
            return False, {"error_code": 500, "message": str(e)}

    async def draft_from_leads(self, lead_ids: list[str]) -> tuple[bool, dict]:
        """Creates a background task for Bob's 'Draft From Leads' action."""
        try:
            from ..projects.task_service import task_service
            from ..shared_constants import AgentNames, AgentUUIDs

            # 1. Fetch lead names for the task title
            success, leads_res = self.execute_query(self.supabase_client.table("leads").select("company_name").in_("id", lead_ids), "Fetch leads") # 合法
            lead_names = [L["company_name"] for L in (leads_res.get("data", []) if success else [])]
            title = f"AI Draft from Leads: {', '.join(lead_names[:2])}"
            if len(lead_names) > 2:
                title += f" (+{len(lead_names) - 2})"

            # 2. Create Task assigned to MarketBot
            success, res = await task_service.create_task(
                project_id="marketing_ops",
                title=title,
                description=f"AI is drafting blog posts for {len(lead_ids)} leads.",
                assignee=AgentNames.MARKET_BOT,
                assignee_id=AgentUUIDs.MARKET_BOT,
                priority="high",
                feature="blog_drafting",
            )

            if not success:
                return False, res

            task_id = res["task"]["id"]

            # 3. Store lead_ids in metadata (or fallback to description if column missing)
            try:
                self.execute_query(self.supabase_client.table("archon_tasks").update({"metadata": {"lead_ids": lead_ids}}).eq( # 合法
                    "id", task_id
                ), "Update task metadata")
            except Exception:
                # Fallback to description suffix if metadata column is not yet migrated
                self.execute_query(self.supabase_client.table("archon_tasks").update( # 合法
                    {"description": res["task"]["description"] + f"\n\n[PARAM:LEAD_IDS:{','.join(lead_ids)}]"}
                ).eq("id", task_id), "Update task description")

            return True, {"task_id": task_id, "status": "dispatched"}

        except Exception as e:
            logger.error(f"BlogGenerator: Async draft from leads failed: {e}")
            return False, {"error_code": 500, "message": str(e)}


    def _find_existing_daily_blog_post_id(self) -> str | None:
        """Return an existing non-archived blog_post id created today in system timezone, if any."""
        from ..scheduler.utils import get_system_timezone
        from ..shared_constants import StatusEnum, TaskStatusEnum

        today_start = datetime.now(get_system_timezone()).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        ok, res = self.execute_query(
            self.supabase_client.table("blog_posts")
            .select("id")
            .in_("status", [TaskStatusEnum.REVIEW.value, StatusEnum.PUBLISHED.value])
            .gte("created_at", today_start)
            .limit(1),
            "Check existing daily blog post",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return str(rows[0].get("id") or "")
        return None

    async def draft_daily_market_report_physical(self, task_id: str, task_data: dict) -> str:
        """Physical execution of the daily market report blog drafting."""
        try:
            existing_post_id = self._find_existing_daily_blog_post_id()
            if existing_post_id:
                logger.info(
                    "BlogGenerator: Daily market report already exists for today (%s); skipping duplicate draft.",
                    existing_post_id,
                )
                return f"Skipped duplicate daily market report (existing post: {existing_post_id})."

            from ..llm.gemini_client import generate_content_with_fallback

            # Use BLOG_DRAFT prompt to enforce JSON
            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")

            task_desc = task_data.get("description", "")

            response = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=f"Generate the daily market report based on this instruction:\n\n{task_desc}",
                config=types.GenerateContentConfig(
                    system_instruction=sys_prompt, response_mime_type="application/json"
                ),
                client_cls=genai.Client,
                context_label="BlogGenerator.draft_daily_market_report",
            )
            if not response.text:
                return "Failed to generate market report."

            result = safe_json_loads(response.text)
            issues = GuardrailService.find_b2b_quality_issues(
                f"{result.get('title', '')}\n{result.get('content', '')}",
                context_text=task_desc,
            )
            if issues:
                rewrite_resp = await generate_content_with_fallback(
                    model=SYSTEM_MODELS["DEFAULT_TEXT"],
                    contents=(
                        f"Instruction:\n{task_desc}\n\nPrevious JSON:\n{response.text}\n\n"
                        f"[Quality Gate Feedback — Rewrite JSON once to fix]: {'; '.join(issues)}"
                    ),
                    config=types.GenerateContentConfig(
                        system_instruction=sys_prompt, response_mime_type="application/json"
                    ),
                    client_cls=genai.Client,
                    context_label="BlogGenerator.draft_daily_market_report.rewrite",
                )
                if rewrite_resp.text:
                    rewritten = safe_json_loads(rewrite_resp.text)
                    if rewritten:
                        result = rewritten
            new_post = {
                "title": str(result.get("title", task_data.get("title", "Daily Market Intelligence"))),
                "content": str(result.get("content", "")),
                "excerpt": str(result.get("excerpt", "")),
                "status": "review",
                "ai_score": self.calculate_ai_score(str(result.get("content", ""))),
            }

            ok, insert_res = self.execute_query(
                self.supabase_client.table("blog_posts").insert(new_post), "Insert daily market report"
            )  # 合法
            if not ok:
                logger.error(f"BlogGenerator: Failed to insert daily market report: {insert_res}")
                return "Failed to insert Daily Market Intelligence blog post."

            inserted_rows = insert_res.get("data", []) if isinstance(insert_res, dict) else []
            post_id = str(inserted_rows[0].get("id") or "") if isinstance(inserted_rows, list) and inserted_rows else ""
            if post_id:
                try:
                    from ..system.telegram_bot_gateway import telegram_bot_gateway

                    raw_score = new_post.get("ai_score")
                    raw_points = result.get("key_points")
                    raw_refs = result.get("used_references")
                    await telegram_bot_gateway.send_blog_approval_card(
                        post_id=post_id,
                        title=str(new_post["title"]),
                        excerpt=str(new_post["excerpt"]),
                        content=str(new_post["content"]),
                        ai_score=raw_score if isinstance(raw_score, int) else None,
                        key_points=[str(p) for p in raw_points] if isinstance(raw_points, list) else None,
                        used_references=[str(r) for r in raw_refs] if isinstance(raw_refs, list) else None,
                    )
                except Exception as tg_err:
                    logger.warning(f"BlogGenerator: Failed to send Telegram blog approval card: {tg_err}")

            return "Successfully generated Daily Market Intelligence blog post."

        except Exception as e:
            logger.error(f"Error drafting daily market report physical: {e}", exc_info=True)
            return f"Failed to draft daily market report: {e}"

    async def draft_from_leads_physical(self, task_id: str, lead_ids: list[str]) -> str:
        """Physical execution of the blog drafting."""
        try:
            success, leads_res = self.execute_query(self.supabase_client.table("leads").select("*").in_("id", lead_ids), "Fetch leads physical") # 合法
            leads = leads_res.get("data", []) if success else []
            if not leads:
                return "No leads found for enrichment."

            from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")

            generated_count = 0
            new_posts = []
            for lead in leads:
                response = await generate_content_with_fallback(
                    model=SYSTEM_MODELS["DEFAULT_TEXT"],
                    contents=f"Generate a blog post. Target Company: {lead.get('company_name')}. Identified Need: {lead.get('identified_need')}. Job Title: {lead.get('job_title')}",
                    config=types.GenerateContentConfig(
                        system_instruction=sys_prompt, response_mime_type="application/json"
                    ),
                    candidate_keys=candidate_keys,
                    client_cls=genai.Client,
                    context_label="BlogGenerator.draft_from_leads",
                )
                if not response.text:
                    continue

                result = safe_json_loads(response.text)
                new_post = {
                    "title": str(result.get("title", f"Draft for {lead.get('company_name')}")),
                    "content": str(result.get("content", "")),
                    "excerpt": str(result.get("excerpt", "")),
                    "status": "draft",
                    "ai_score": self.calculate_ai_score(str(result.get("content", ""))),
                    "lead_id": lead.get("id"),
                }
                new_posts.append(new_post)
                generated_count += 1

            if new_posts:
                self.execute_query(self.supabase_client.table("blog_posts").insert(new_posts), "Insert generated posts") # 合法

            return f"Successfully generated {generated_count} blog drafts from {len(lead_ids)} leads."

        except Exception as e:
            logger.error(f"BlogGenerator: Physical draft from leads failed: {e}")
            raise e

    async def submit_blog(self, post_id: str) -> tuple[bool, dict]:
        success, res = self.execute_query(self.supabase_client.table("blog_posts").select("*").eq("id", post_id), "Select post") # 合法
        post = res.get("data", [None])[0] if success and res.get("data") else None
        if not post:
            return False, {"error": "Post not found"}
        score = self.calculate_ai_score(post.get("content", ""))
        status = "changes_requested" if score < 50 else "review"
        self.execute_query(self.supabase_client.table("blog_posts").update({"status": status, "ai_score": score}).eq( # 合法
            "id", post_id
        ), "Update post status")
        return True, {"status": status, "ai_score": score}

    async def get_content_context(self, source_id: str, source_type: str) -> dict:
        context_text = ""
        if source_type == "lead":
            success, logs_res = self.execute_query(self.supabase_client.table("visit_logs").select("*").eq("lead_id", source_id), "Fetch visit logs") # 合法
            logs = logs_res.get("data", []) if success else []
            for log_item in logs or []:
                context_text += f"\n[Log]: {log_item.get('summary') or 'No summary'}\n"
        from ..search.rag_service import RAGService
        success, res = await RAGService().perform_rag_query(query=context_text[:1000] or "General", match_count=3)
        return {
            "source_id": source_id,
            "source_type": source_type,
            "rag_refs": res.get("results", []) if success else [],
            "context_summary": context_text,
        }

    async def _get_expert_style_context(self, query: str) -> str:
        from ..search.rag_service import RAGService
        success, rag = await RAGService().perform_rag_query(query=query, match_count=5, min_score=0.15)
        context_text = ""
        if success:
            for r in rag.get("results", []):
                context_text += f"\n[RAG]: {r['content']}\n"
        try:
            constraints = await LibrarianService().get_style_constraints(category="marketing")
            if constraints:
                context_text += f"\n[BRAND VOICE CONSTRAINTS]:\n{constraints}\n"
        except Exception as e:
            logger.warning(f"BlogGenerator: Failed to retrieve constraints: {e}")
        return context_text

    def calculate_ai_score(self, content: str) -> int:
        if len(content) < 100:
            return 30
        if "Archon" in content:
            return 85
        return 75
