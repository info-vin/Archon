import asyncio
import uuid
from datetime import datetime
from typing import Any

from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...repositories.base_repository import BaseRepository
from ...schemas.blog_quality_settings import BlogQualityConfig
from ...utils import safe_json_loads
from ..guardrail_service import GuardrailService
from ..librarian_service import LibrarianService
from ..prompt_service import prompt_service
from ..settings_service import load_settings_model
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
            from ..llm.gemini_client import get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                return False, {"error_code": 401, "message": "API Key missing"}

            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
            prompt_contents = f"Topic: {topic}\nContext: {context_text}"
            if industry:
                prompt_contents += f"\nTarget Industry: {', '.join(industry)}"
            if keywords:
                prompt_contents += f"\nInstruction / Keywords: {keywords}"

            response, raw_text, result = await self._invoke_gemini_json(
                prompt_contents, sys_prompt, "BlogGenerator.draft_blog",
                candidate_keys=candidate_keys, tools=[types.Tool(google_search=types.GoogleSearch())],
            )
            self._log_blog_tokens(response)

            if not raw_text:
                return False, {"error": "AI Empty response"}

            is_safe, audit = GuardrailService.audit_output(str(result.get("content", "")), context_text)
            if not is_safe:
                return False, {"error_code": 422, "message": f"AI Output Blocked: {audit}"}

            title_str, content_str = str(result.get("title", "Untitled")), str(result.get("content", ""))
            ai_score = self.calculate_ai_score(content_str, title=title_str, context_text=context_text)
            post_status = self._resolve_post_status(ai_score)
            new_post = {
                "title": title_str, "content": content_str, "excerpt": str(result.get("excerpt", "")),
                "status": post_status, "ai_score": ai_score, "image_url": "https://picsum.photos/seed/market/1024/1024",  # 合法
            }
            if not preview_only:
                self.execute_query(self.supabase_client.table("blog_posts").insert(new_post), "Insert new post")  # 合法
            return True, {"title": title_str, "content": content_str, "excerpt": new_post["excerpt"], "status": post_status}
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
                project_id="marketing_ops", title=title, description=f"AI is drafting blog posts for {len(lead_ids)} leads.",
                assignee=AgentNames.MARKET_BOT, assignee_id=AgentUUIDs.MARKET_BOT, priority="high", feature="blog_drafting",
            )
            if not success:
                return False, res

            task_id = res["task"]["id"]
            # 3. Store lead_ids in metadata (or fallback to description if column missing)
            try:
                self.execute_query(self.supabase_client.table("archon_tasks").update({"metadata": {"lead_ids": lead_ids}}).eq("id", task_id), "Update task metadata")  # 合法
            except Exception:
                self.execute_query(self.supabase_client.table("archon_tasks").update({"description": res["task"]["description"] + f"\n\n[PARAM:LEAD_IDS:{','.join(lead_ids)}]"}).eq("id", task_id), "Update task description")  # 合法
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

    def _log_blog_tokens(self, response: Any) -> None:
        """Best-effort async token usage logging for blog generation."""
        try:
            from ..agent_registry import get_agent_uuid

            asyncio.create_task(TokenUsageService.log_usage(
                request_id=f"blog-{uuid.uuid4().hex[:8]}", user_id=get_agent_uuid("market-bot"),
                model=SYSTEM_MODELS["DEFAULT_TEXT"], provider="google",
                input_tokens=getattr(response.usage_metadata, "prompt_token_count", 0) or 0,
                output_tokens=getattr(response.usage_metadata, "candidates_token_count", 0) or 0,
                context_type="blog_generation",
            ))
        except Exception as log_err:
            logger.warning(f"BlogGenerator: Failed to log blog tokens: {log_err}")

    async def _invoke_gemini_json(
        self, contents: str, sys_prompt: str, context_label: str,
        candidate_keys: list[str] | None = None, tools: list[types.Tool] | None = None,
    ) -> tuple[Any, str, dict[str, Any]]:
        """Invoke Gemini with JSON output mode and return (response, raw_text, parsed_dict)."""
        from ..llm.gemini_client import generate_content_with_fallback

        cfg_kw: dict[str, Any] = {"system_instruction": sys_prompt, "response_mime_type": "application/json"}
        if tools:
            cfg_kw["tools"] = tools
        kw: dict[str, Any] = {
            "model": SYSTEM_MODELS["DEFAULT_TEXT"], "contents": contents, "config": types.GenerateContentConfig(**cfg_kw),
            "client_cls": genai.Client, "context_label": context_label,
        }
        if candidate_keys is not None:
            kw["candidate_keys"] = candidate_keys
        response = await generate_content_with_fallback(**kw)
        raw_text = response.text or ""
        return response, raw_text, safe_json_loads(raw_text) if raw_text else {}

    async def _generate_json_with_prompt(
        self, contents: str, sys_prompt: str, context_label: str, candidate_keys: list[str] | None = None
    ) -> tuple[str, dict[str, Any]]:
        """Invoke Gemini with JSON output mode and parse the response payload safely."""
        _, raw_text, parsed = await self._invoke_gemini_json(contents, sys_prompt, context_label, candidate_keys)
        return raw_text, parsed

    async def _evaluate_eeat_judge(
        self, title: str, content: str, context_text: str, blog_config: Any
    ) -> tuple[int, list[str]] | None:
        """Layer 2 E-E-A-T + B2B marketing voice judge (1-5 weighted to 0-100); returns None on offline/fallback."""
        if not getattr(blog_config, "blog_enable_eeat_judge", True):
            return None
        from src.server.schemas.blog_quality_settings import EEAT_JUDGE_SYSTEM_PROMPT

        judge_input = f"Target Context:\n{context_text[:900]}\n\nTitle: {title}\nContent:\n{content[:1800]}"
        try:
            raw_judge, parsed = await self._generate_json_with_prompt(
                judge_input, EEAT_JUDGE_SYSTEM_PROMPT, "BlogGenerator.eeat_judge"
            )
            if not raw_judge or not isinstance(parsed, dict) or not any(k in parsed for k in ("expertise", "trust")):
                return None
            score = blog_config.compute_eeat_score(parsed)
            return score, [str(w).strip() for w in (parsed.get("weaknesses") or []) if str(w).strip()]
        except Exception as judge_err:
            logger.warning("BlogGenerator: Layer 2 E-E-A-T judge skipped (%s); using Layer 1 score.", judge_err)
            return None

    async def _score_and_rewrite_draft(
        self, result: dict[str, Any], raw_text: str, full_context: str,
        sys_prompt: str, default_title: str, blog_config: Any,
    ) -> tuple[dict[str, Any], str, str, int, list[str]]:
        """Two-layer cascade: Layer 1 deterministic floor -> Layer 2 E-E-A-T judge, with 1 guided rewrite."""
        t0, c0 = str(result.get("title", default_title)), str(result.get("content", ""))
        s0, reasons0 = GuardrailService.score_b2b_article(t0, c0, context_text=full_context, config=blog_config)
        feedback = list(reasons0) if s0 < blog_config.blog_min_send_score else []
        if not feedback:
            l2 = await self._evaluate_eeat_judge(t0, c0, full_context, blog_config)
            if l2 is not None:
                s0, feedback = l2[0], (l2[1] if l2[0] < blog_config.blog_min_send_score else [])

        if feedback and blog_config.blog_max_rewrite_attempts > 0:
            rewrite_prompt = (
                f"Instruction:\n{full_context}\n\nPrevious JSON:\n{raw_text}\n\n"
                f"[Quality Gate Feedback (Score {s0}/{blog_config.blog_min_send_score}) — "
                f"Rewrite JSON once to fix all gaps]: {'; '.join(feedback)}"
            )
            _, rewritten = await self._generate_json_with_prompt(
                rewrite_prompt, sys_prompt, "BlogGenerator.draft_daily_market_report.rewrite"
            )
            if rewritten:
                result = rewritten
        ft, fc = str(result.get("title", default_title)), str(result.get("content", ""))
        fs, freasons = GuardrailService.score_b2b_article(ft, fc, context_text=full_context, config=blog_config)
        if fs >= blog_config.blog_min_send_score and feedback:
            l2_final = await self._evaluate_eeat_judge(ft, fc, full_context, blog_config)
            if l2_final is not None:
                fs, freasons = l2_final
        return result, ft, fc, fs, freasons

    async def _notify_approval_card(self, post_id: str, new_post: dict[str, Any], result: dict[str, Any]) -> None:
        """Send Telegram approval card for a quality-passing daily market report."""
        try:
            from ..system.telegram_bot_gateway import telegram_bot_gateway

            raw_score, raw_points, raw_refs = new_post.get("ai_score"), result.get("key_points"), result.get("used_references")
            await telegram_bot_gateway.send_blog_approval_card(
                post_id=post_id, title=str(new_post["title"]), excerpt=str(new_post["excerpt"]),
                content=str(new_post["content"]), ai_score=raw_score if isinstance(raw_score, int) else None,
                key_points=[str(p) for p in raw_points] if isinstance(raw_points, list) else None,
                used_references=[str(r) for r in raw_refs] if isinstance(raw_refs, list) else None,
            )
        except Exception as tg_err:
            logger.warning(f"BlogGenerator: Failed to send Telegram blog approval card: {tg_err}")

    async def draft_daily_market_report_physical(self, task_id: str, task_data: dict) -> str:
        """Physical execution of the daily market report blog drafting."""
        try:
            existing_post_id = self._find_existing_daily_blog_post_id()
            if existing_post_id:
                logger.info("BlogGenerator: Daily market report already exists (%s); skipping.", existing_post_id)
                return f"Skipped duplicate daily market report (existing post: {existing_post_id})."

            from src.server.schemas.blog_quality_settings import BlogQualityConfig, extract_lead_rag_query_and_website
            from src.server.services.marketing.sales_pitch import _fetch_company_website_snippet
            from src.server.services.settings_service import load_settings_model

            blog_config = load_settings_model(BlogQualityConfig, self.supabase_client)
            sys_prompt, task_desc = prompt_service.get_prompt("BLOG_DRAFT"), task_data.get("description", "")
            rag_query, website_url = extract_lead_rag_query_and_website(task_desc)
            rag_context = await self._get_expert_style_context(rag_query)
            site_snippet = await _fetch_company_website_snippet(website_url) if website_url else ""
            site_block = f"\n[官網實證摘要]: {site_snippet}" if site_snippet else ""
            full_context = f"{task_desc}\n{rag_context}{site_block}".strip()

            raw_text, result = await self._generate_json_with_prompt(
                f"Generate the daily market report based on this instruction:\n\n{full_context}",
                sys_prompt, "BlogGenerator.draft_daily_market_report",
            )
            if not raw_text:
                return "Failed to generate market report."

            default_title = str(task_data.get("title", "Daily Market Intelligence"))
            result, final_title, final_content, final_score, final_reasons = await self._score_and_rewrite_draft(
                result, raw_text, full_context, sys_prompt, default_title, blog_config
            )
            passes_gate = final_score >= blog_config.blog_min_send_score
            new_post = {
                "title": final_title, "content": final_content, "excerpt": str(result.get("excerpt", "")),
                "status": "review" if passes_gate else "draft", "ai_score": final_score,
            }
            ok, insert_res = self.execute_query(self.supabase_client.table("blog_posts").insert(new_post), "Insert daily market report")  # 合法
            if not ok:
                logger.error(f"BlogGenerator: Failed to insert daily market report: {insert_res}")
                return "Failed to insert Daily Market Intelligence blog post."
            inserted_rows = insert_res.get("data", []) if isinstance(insert_res, dict) else []
            post_id = str(inserted_rows[0].get("id") or "") if isinstance(inserted_rows, list) and inserted_rows else ""
            if post_id and passes_gate:
                await self._notify_approval_card(post_id, new_post, result)
            elif not passes_gate:
                logger.warning("BlogGenerator: Draft %s scored %s (< %s); held as 'draft'. Reasons: %s", post_id, final_score, blog_config.blog_min_send_score, "; ".join(final_reasons))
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
            from ..llm.gemini_client import get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
            new_posts = []
            for lead in leads:
                prompt = f"Generate a blog post. Target Company: {lead.get('company_name')}. Identified Need: {lead.get('identified_need')}. Job Title: {lead.get('job_title')}"
                raw_text, result = await self._generate_json_with_prompt(prompt, sys_prompt, "BlogGenerator.draft_from_leads", candidate_keys)
                if not raw_text:
                    continue
                title_str, content_str = str(result.get("title", f"Draft for {lead.get('company_name')}")), str(result.get("content", ""))
                new_posts.append({
                    "title": title_str, "content": content_str,
                    "excerpt": str(result.get("excerpt", "")), "status": "draft",
                    "ai_score": self.calculate_ai_score(content_str, title=title_str, context_text=prompt), "lead_id": lead.get("id"),
                })
            if new_posts:
                self.execute_query(self.supabase_client.table("blog_posts").insert(new_posts), "Insert generated posts") # 合法
            return f"Successfully generated {len(new_posts)} blog drafts from {len(lead_ids)} leads."
        except Exception as e:
            logger.error(f"BlogGenerator: Physical draft from leads failed: {e}")
            raise e

    async def submit_blog(self, post_id: str) -> tuple[bool, dict]:
        success, res = self.execute_query(self.supabase_client.table("blog_posts").select("*").eq("id", post_id), "Select post") # 合法
        post = res.get("data", [None])[0] if success and res.get("data") else None
        if not post:
            return False, {"error": "Post not found"}
        score = self.calculate_ai_score(post.get("content", ""), title=str(post.get("title", "")))
        status = self._resolve_post_status(score, low_status="changes_requested")
        self.execute_query(self.supabase_client.table("blog_posts").update({"status": status, "ai_score": score}).eq("id", post_id), "Update post status")  # 合法
        return True, {"status": status, "ai_score": score}

    async def get_content_context(self, source_id: str, source_type: str) -> dict:
        context_text = ""
        if source_type == "lead":
            success, logs_res = self.execute_query(self.supabase_client.table("visit_logs").select("*").eq("lead_id", source_id), "Fetch visit logs") # 合法
            for log_item in (logs_res.get("data", []) if success else []) or []:
                context_text += f"\n[Log]: {log_item.get('summary') or 'No summary'}\n"
        from ..search.rag_service import RAGService
        success, res = await RAGService().perform_rag_query(query=context_text[:1000] or "General", match_count=3)
        return {"source_id": source_id, "source_type": source_type, "rag_refs": res.get("results", []) if success else [], "context_summary": context_text}

    async def _get_expert_style_context(self, query: str) -> str:
        from ..search.rag_service import RAGService
        success, rag = await RAGService().perform_rag_query(query=query, match_count=5, min_score=0.15)
        context_text = "".join(f"\n[RAG]: {r['content']}\n" for r in rag.get("results", [])) if success else ""
        try:
            constraints = await LibrarianService().get_style_constraints(category="marketing")
            if constraints:
                context_text += f"\n[BRAND VOICE CONSTRAINTS]:\n{constraints}\n"
        except Exception as e:
            logger.warning(f"BlogGenerator: Failed to retrieve constraints: {e}")
        return context_text

    def _resolve_post_status(self, score: int, *, low_status: str = "draft") -> str:
        cfg = load_settings_model(BlogQualityConfig, self.supabase_client)
        return low_status if score < cfg.blog_min_send_score else "review"

    def calculate_ai_score(self, content: str, *, title: str = "", context_text: str = "") -> int:
        score, _ = GuardrailService.score_b2b_article(title, content, context_text=context_text, config=load_settings_model(BlogQualityConfig, self.supabase_client))
        return score
