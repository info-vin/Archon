import uuid
from datetime import datetime
from typing import Any

from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...repositories.base_repository import BaseRepository
from ...repositories.blog_daily_receipt_repository import DailyCandidateReceiptUnavailableError
from ...schemas.blog_quality_settings import BlogQualityConfig
from ...utils import safe_json_loads
from ..guardrail_service import GuardrailService
from ..prompt_service import prompt_service
from ..settings_service import load_settings_model
from .blog_daily_outcomes import aggregate_usage_summaries
from .blog_daily_runner import draft_grounded_lead_posts, run_daily_market_report
from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    get_active_blog_usage_tracker,
)
from .blog_research_audit import (
    evaluate_eeat_judge,
    fetch_expert_style_context,
    score_and_rewrite_draft,
)
from .content_handler import get_logger

logger = get_logger(__name__)


class BlogGenerator(BaseRepository):
    """Handles blog drafting and automated generation from leads using RAG."""

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)
        self.last_skip_reasons: list[dict[str, Any]] = []
        self.last_run_result: dict[str, Any] = {}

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

            usage_tracker = BlogUsageTracker(correlation_id=f"blog:manual:{uuid.uuid4().hex[:8]}")
            with blog_usage_scope(usage_tracker):
                _, raw_text, result = await self._invoke_gemini_json(
                    prompt_contents, sys_prompt, "BlogGenerator.draft_blog",
                    candidate_keys=candidate_keys, tools=[types.Tool(google_search=types.GoogleSearch())],
                )

            if not raw_text:
                return False, {"error": "AI Empty response"}

            is_safe, audit = GuardrailService.audit_output(str(result.get("content", "")), context_text)
            if not is_safe:
                return False, {"error_code": 422, "message": f"AI Output Blocked: {audit}"}

            title_str, content_str, excerpt_str = str(result.get("title", "Untitled")), str(result.get("content", "")), str(result.get("excerpt", ""))
            ai_score = self.calculate_ai_score(content_str, title=title_str, context_text=context_text)
            post_status = self._resolve_post_status(ai_score)
            cover_url = await self._resolve_cover_url(title_str, excerpt_str)
            new_post = {
                "title": title_str, "content": content_str, "excerpt": excerpt_str,
                "status": post_status, "ai_score": ai_score, "image_url": cover_url,
                "generation_metadata": build_blog_generation_metadata(entry_point="draft_blog", usage_tracker=usage_tracker),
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

            # 2. Create Task assigned to MarketBot with atomic lead_ids metadata (no post-create race)
            success, res = await task_service.create_task(
                project_id="marketing_ops", title=title, description=f"AI is drafting blog posts for {len(lead_ids)} leads.",
                assignee=AgentNames.MARKET_BOT, assignee_id=AgentUUIDs.MARKET_BOT, priority="high", feature="blog_drafting",
                metadata={"lead_ids": list(lead_ids)},
            )
            if not success:
                return False, res

            task_id = res["task"]["id"]
            return True, {"task_id": task_id, "status": "dispatched"}
        except Exception as e:
            logger.error(f"BlogGenerator: Async draft from leads failed: {e}")
            return False, {"error_code": 500, "message": str(e)}


    def _find_existing_daily_blog_post_id(self, *, exclude_task_id: str | None = None) -> str | None:
        """Return an existing non-archived review/published blog_post id created today by another task, if any."""
        from ..scheduler.utils import get_system_timezone
        from ..shared_constants import BlogStatusEnum

        today_start = datetime.now(get_system_timezone()).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        ok, res = self.execute_query(
            self.supabase_client.table("blog_posts")
            .select("id, generation_metadata")
            .in_("status", [BlogStatusEnum.REVIEW.value, BlogStatusEnum.PUBLISHED.value])
            .gte("created_at", today_start)
            .limit(10),
            "Check existing daily blog post",
        )
        if not ok:
            raise DailyCandidateReceiptUnavailableError(
                f"Failed to check existing daily blog post: {res.get('error') if isinstance(res, dict) else res}"
            )
        rows = res.get("data", []) if isinstance(res, dict) else []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw_meta = row.get("generation_metadata")
                meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
                if exclude_task_id and str(meta.get("task_id") or "") == exclude_task_id:
                    continue
                pid = str(row.get("id") or "")
                if pid:
                    return pid
        return None

    async def _log_blog_tokens(self, response: Any, *, model: str, context_label: str) -> dict[str, Any]:
        """Log token usage once per LLM response via TokenUsageService with stage correlation."""
        tracker = get_active_blog_usage_tracker() or BlogUsageTracker(
            correlation_id=f"blog:single:{uuid.uuid4().hex[:8]}"
        )
        return await tracker.log_response(response, requested_model=model, context_label=context_label)

    async def _invoke_gemini_json(
        self, contents: str, sys_prompt: str, context_label: str,
        candidate_keys: list[str] | None = None, tools: list[types.Tool] | None = None,
    ) -> tuple[Any, str, dict[str, Any]]:
        """Invoke Gemini with JSON output mode, log tokens once, and return (response, raw_text, parsed_dict)."""
        from ..llm.gemini_client import generate_content_with_fallback

        cfg_kw: dict[str, Any] = {"system_instruction": sys_prompt}
        if tools:
            cfg_kw["tools"] = tools
        else:
            cfg_kw["response_mime_type"] = "application/json"
        requested_model = SYSTEM_MODELS["GROUNDING_TEXT"] if tools else SYSTEM_MODELS["DEFAULT_TEXT"]
        kw: dict[str, Any] = {
            "model": requested_model,
            "contents": contents,
            "config": types.GenerateContentConfig(**cfg_kw),
            "client_cls": genai.Client,
            "context_label": context_label,
        }
        if candidate_keys is not None:
            kw["candidate_keys"] = candidate_keys
        try:
            response = await generate_content_with_fallback(**kw)
        except Exception as exc:
            tracker = get_active_blog_usage_tracker()
            if tracker is not None:
                tracker.record_invocation_error(
                    requested_model=requested_model, context_label=context_label, error=exc
                )
            raise
        await self._log_blog_tokens(response, model=requested_model, context_label=context_label)
        raw_text = response.text or ""
        return response, raw_text, safe_json_loads(raw_text) if raw_text else {}

    async def _generate_json_with_prompt(
        self, contents: str, sys_prompt: str, context_label: str,
        candidate_keys: list[str] | None = None, *, tools: list[types.Tool] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Invoke Gemini with JSON output mode and parse the response payload safely."""
        _, raw_text, parsed = await self._invoke_gemini_json(
            contents, sys_prompt, context_label, candidate_keys, tools=tools
        )
        return raw_text, parsed

    async def _evaluate_eeat_judge(
        self, title: str, content: str, context_text: str, blog_config: Any
    ) -> tuple[int, list[str]] | None:
        """Layer 2 E-E-A-T + B2B marketing voice judge (delegated to blog_research_audit)."""
        return await evaluate_eeat_judge(
            self._generate_json_with_prompt, title, content, context_text, blog_config
        )

    async def _score_and_rewrite_draft(
        self, result: dict[str, Any], raw_text: str, full_context: str,
        sys_prompt: str, default_title: str, blog_config: Any,
    ) -> tuple[dict[str, Any], str, str, int, list[str]]:
        """Two-layer cascade: Layer 1 deterministic floor -> Layer 2 E-E-A-T judge, with 1 guided rewrite."""
        return await score_and_rewrite_draft(
            result, raw_text, full_context, sys_prompt, default_title, blog_config,
            generate_json_fn=self._generate_json_with_prompt,
            evaluate_judge_fn=self._evaluate_eeat_judge,
        )

    async def _notify_approval_card(
        self, post_id: str, new_post: dict[str, Any], result: dict[str, Any]
    ) -> tuple[str, str | None]:
        """Send Telegram approval card and return truthful delivery status ('sent' | 'failed' | 'unknown')."""
        try:
            from ..system.telegram_bot_gateway import telegram_bot_gateway

            raw_score, raw_points, raw_refs = new_post.get("ai_score"), result.get("key_points"), result.get("used_references")
            sent = await telegram_bot_gateway.send_blog_approval_card(
                post_id=post_id, title=str(new_post["title"]), excerpt=str(new_post["excerpt"]),
                content=str(new_post["content"]), ai_score=raw_score if isinstance(raw_score, int) else None,
                key_points=[str(p) for p in raw_points] if isinstance(raw_points, list) else None,
                used_references=[str(r) for r in raw_refs] if isinstance(raw_refs, list) else None,
                image_url=str(new_post.get("image_url") or "") or None,
            )
            if sent is False or sent is None:
                logger.warning("BlogGenerator: Approval card gateway returned %r for post %s.", sent, post_id)
                return "failed", "telegram_approval_card_returned_false"
            return "sent", None
        except Exception as tg_err:
            logger.warning(f"BlogGenerator: Failed to send Telegram blog approval card: {tg_err}")
            return "unknown", f"telegram_approval_card_error:{type(tg_err).__name__}"

    async def draft_daily_market_report_physical(self, task_id: str, task_data: dict) -> str:
        """Physical execution of daily market report drafting with persistent idempotency & strict evidence gate."""
        blog_config = load_settings_model(BlogQualityConfig, self.supabase_client)
        sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
        return await run_daily_market_report(
            self, task_id=task_id, task_data=task_data, sys_prompt=sys_prompt, blog_config=blog_config
        )

    async def draft_from_leads_physical(self, task_id: str, lead_ids: list[str]) -> str:
        """Physical execution of lead-driven blog drafting with strict grounded evidence gate."""
        self.last_skip_reasons = []
        self.last_run_result = {}
        try:
            success, leads_res = self.execute_query(self.supabase_client.table("leads").select("*").in_("id", lead_ids), "Fetch leads physical")  # 合法
            if not success:
                self.last_run_result = {
                    "outcome": "failed", "task_id": task_id, "reason": "fetch_leads_failed",
                    "usage_audit": aggregate_usage_summaries([]),
                }
                return "Failed to fetch leads for blog drafting."
            leads = leads_res.get("data", []) if isinstance(leads_res, dict) else []
            if not leads:
                self.last_run_result = {
                    "outcome": "skipped_no_evidence", "task_id": task_id, "reason": "no_leads_found",
                    "usage_audit": aggregate_usage_summaries([]),
                }
                return "No leads found for enrichment."
            from ..llm.gemini_client import get_gemini_api_keys

            new_posts, skipped_evidence = await draft_grounded_lead_posts(
                self,
                task_id,
                leads,
                sys_prompt=prompt_service.get_prompt("BLOG_DRAFT"),
                candidate_keys=await get_gemini_api_keys(),
                blog_cfg=load_settings_model(BlogQualityConfig, self.supabase_client),
            )
            self.last_skip_reasons = skipped_evidence
            usage_summaries = [
                p["generation_metadata"]["token_usage"]
                for p in new_posts
                if isinstance(p.get("generation_metadata"), dict)
                and isinstance(p["generation_metadata"].get("token_usage"), dict)
            ]
            if new_posts:
                ins_ok, _ = self.execute_query(self.supabase_client.table("blog_posts").insert(new_posts), "Insert generated posts")  # 合法
                if not ins_ok:
                    self.last_run_result = {
                        "outcome": "failed", "task_id": task_id, "reason": "insert_generated_posts_failed",
                        "drafts_attempted": len(new_posts),
                        "usage_audit": aggregate_usage_summaries(usage_summaries, has_unknown_side_effect=True),
                    }
                    return "Failed to insert generated blog drafts."
                self.last_run_result = {
                    "outcome": "held_below_gate", "task_id": task_id,
                    "drafts_created": len(new_posts), "skipped_count": len(skipped_evidence),
                    "usage_audit": aggregate_usage_summaries(usage_summaries),
                }
                return f"Successfully generated {len(new_posts)} blog drafts from {len(lead_ids)} leads (skipped {len(skipped_evidence)} without evidence)."
            if skipped_evidence:
                self.last_run_result = {
                    "outcome": "skipped_no_evidence", "task_id": task_id,
                    "drafts_created": 0, "skipped_count": len(skipped_evidence),
                    "usage_audit": aggregate_usage_summaries([]),
                }
                return f"Skipped draft_from_leads: no grounded evidence pack for {len(skipped_evidence)} lead(s) (0 drafts, 0 LLM calls)."
            self.last_run_result = {
                "outcome": "failed", "task_id": task_id, "drafts_created": 0,
                "reason": "empty_llm_output", "usage_audit": aggregate_usage_summaries(usage_summaries, has_unknown_side_effect=True),
            }
            return f"Failed draft_from_leads: generated 0 blog drafts from {len(lead_ids)} lead(s)."
        except Exception as e:
            logger.error(f"BlogGenerator: Physical draft from leads failed: {e}")
            raise e

    async def submit_blog(self, post_id: str) -> tuple[bool, dict]:
        from .blog_lifecycle_service import BlogLifecycleService

        success, res = self.execute_query(self.supabase_client.table("blog_posts").select("*").eq("id", post_id), "Select post") # 合法
        post = res.get("data", [None])[0] if success and res.get("data") else None
        if not post:
            return False, {"error": "Post not found"}
        raw_meta = post.get("generation_metadata") if isinstance(post.get("generation_metadata"), dict) else {}
        raw_shape = raw_meta.get("data_shape")
        data_shape = [str(s) for s in raw_shape if isinstance(s, str)] if isinstance(raw_shape, list) else None
        score = self.calculate_ai_score(post.get("content", ""), title=str(post.get("title", "")), data_shape=data_shape)
        _, status, _ = BlogLifecycleService(self.supabase_client).submit_for_review(post_id, score=score)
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
        return await fetch_expert_style_context(query)

    def _resolve_post_status(self, score: int, *, low_status: str = "draft") -> str:
        from .blog_lifecycle_service import BlogLifecycleService

        return BlogLifecycleService(self.supabase_client).resolve_status_for_score(score, low_status=low_status)

    async def _resolve_cover_url(self, title: str, excerpt: str = "") -> str:
        from .blog_lifecycle_service import generate_branded_cover_url
        return await generate_branded_cover_url(self.supabase_client, title, excerpt, fallback_url=self._build_cover_image_url(title))

    @staticmethod
    def _build_cover_image_url(seed_text: str) -> str:
        import hashlib
        digest = hashlib.sha256((seed_text or "archon-market").encode("utf-8")).hexdigest()[:12]
        return f"https://picsum.photos/seed/archon-{digest}/1024/640"  # 合法

    async def recover_daily_candidate_from_checkpoint(
        self,
        *,
        task_id: str,
        candidate_key: str,
        consumer_id: str,
        expected_lead_id: str | None = None,
        expected_company_name: str | None = None,
        expected_candidate_index: int | None = None,
    ) -> dict[str, Any]:
        """Explicit single-consumer recovery from a verified draft/audit checkpoint."""
        from .blog_daily_recovery import recover_daily_candidate_from_checkpoint as _recover

        return await _recover(
            self,
            task_id=task_id,
            candidate_key=candidate_key,
            consumer_id=consumer_id,
            sys_prompt=prompt_service.get_prompt("BLOG_DRAFT"),
            blog_config=load_settings_model(BlogQualityConfig, self.supabase_client),
            expected_lead_id=expected_lead_id,
            expected_company_name=expected_company_name,
            expected_candidate_index=expected_candidate_index,
        )

    def calculate_ai_score(
        self, content: str, *, title: str = "", context_text: str = "", data_shape: list[str] | None = None
    ) -> int:
        score, _ = GuardrailService.score_b2b_article(
            title, content, context_text=context_text, config=load_settings_model(BlogQualityConfig, self.supabase_client),
            data_shape=data_shape,
        )
        return score
