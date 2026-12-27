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
from ..prompt_service import prompt_service
from ..settings_service import load_settings_model
from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    collect_grounded_research_evidence,
    draft_grounded_lead_posts,
    get_active_blog_usage_tracker,
    has_grounded_evidence_pack,
    make_evidence_skip_entry,
)
from .blog_research_audit import (
    build_daily_failure_telegram_html,
    evaluate_eeat_judge,
    fetch_expert_style_context,
    resolve_daily_candidate_entries,
    score_and_rewrite_draft,
)
from .content_handler import get_logger

logger = get_logger(__name__)


class BlogGenerator(BaseRepository):
    """Handles blog drafting and automated generation from leads using RAG."""

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)
        self.last_skip_reasons: list[dict[str, Any]] = []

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
        from ..shared_constants import BlogStatusEnum

        today_start = datetime.now(get_system_timezone()).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        ok, res = self.execute_query(
            self.supabase_client.table("blog_posts")
            .select("id")
            .in_("status", [BlogStatusEnum.REVIEW.value, BlogStatusEnum.PUBLISHED.value])
            .gte("created_at", today_start)
            .limit(1),
            "Check existing daily blog post",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return str(rows[0].get("id") or "")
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
        response = await generate_content_with_fallback(**kw)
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
                image_url=str(new_post.get("image_url") or "") or None,
            )
        except Exception as tg_err:
            logger.warning(f"BlogGenerator: Failed to send Telegram blog approval card: {tg_err}")

    async def draft_daily_market_report_physical(self, task_id: str, task_data: dict) -> str:
        """Physical execution of daily market report drafting with strict evidence gate & traceable metadata."""
        self.last_skip_reasons = []
        try:
            existing_post_id = self._find_existing_daily_blog_post_id()
            if existing_post_id:
                logger.info("BlogGenerator: Daily market report already exists (%s); skipping.", existing_post_id)
                return f"Skipped duplicate daily market report (existing post: {existing_post_id})."

            blog_config = load_settings_model(BlogQualityConfig, self.supabase_client)
            sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
            default_title = str(task_data.get("title", "Daily Market Intelligence"))
            candidates = resolve_daily_candidate_entries(task_data, default_title)[
                : max(1, blog_config.blog_candidate_fallback_limit)
            ]
            search_tools = [types.Tool(google_search=types.GoogleSearch())] if blog_config.blog_enable_search_grounding else None

            async def _gen_grounded(c: str, sp: str, lbl: str) -> tuple[str, dict[str, Any]]:
                return await self._generate_json_with_prompt(c, sp, lbl, tools=search_tools)

            failed_attempts: list[tuple[str, int, list[str]]] = []
            skipped_evidence: list[dict[str, Any]] = []
            for idx, cand in enumerate(candidates):
                company_label = str(cand["company_name"])
                cand_desc = str(cand["description"])
                cand_lead_id = cand.get("lead_id")
                cand_task_data = {**task_data, "metadata": cand.get("metadata", {})}
                evidence = await collect_grounded_research_evidence(
                    cand_desc, task_data=cand_task_data, supabase_client=self.supabase_client
                )
                full_context = str(evidence["full_context"])
                if not has_grounded_evidence_pack(
                    cand_task_data, full_context, evidence_bundle=evidence, supabase_client=self.supabase_client
                ):
                    skipped_evidence.append(make_evidence_skip_entry(company_label, cand_lead_id, evidence))
                    continue
                usage_tracker = BlogUsageTracker(correlation_id=f"blog:{task_id}:{idx}")
                with blog_usage_scope(usage_tracker):
                    raw_text, result = await _gen_grounded(
                        f"Generate the daily market report based on this instruction:\n\n{full_context}",
                        sys_prompt, "BlogGenerator.draft_daily_market_report",
                    )
                    if not raw_text:
                        failed_attempts.append((company_label, 0, ["AI 回傳空白內容"]))
                        continue
                    audit_payload: dict[str, Any] = {}
                    result, final_title, final_content, final_score, final_reasons = await score_and_rewrite_draft(
                        result, raw_text, full_context, sys_prompt, default_title, blog_config,
                        generate_json_fn=_gen_grounded, evaluate_judge_fn=self._evaluate_eeat_judge,
                        audit_out=audit_payload,
                    )
                passes_gate = bool(audit_payload.get("passed", final_score >= blog_config.blog_min_send_score))
                cover_url = await self._resolve_cover_url(final_title, str(result.get("excerpt", "")))
                new_post = {
                    "title": final_title, "content": final_content, "excerpt": str(result.get("excerpt", "")),
                    "status": "review" if passes_gate else "draft", "ai_score": final_score, "image_url": cover_url,
                    "generation_metadata": build_blog_generation_metadata(
                        entry_point="daily_market_report", task_id=task_id, lead_id=cand_lead_id,
                        company_name=company_label, evidence_bundle=evidence, quality_audit=audit_payload,
                        usage_tracker=usage_tracker, skip_reasons=skipped_evidence or None,
                    ),
                }
                ok, insert_res = self.execute_query(self.supabase_client.table("blog_posts").insert(new_post), "Insert daily market report")  # 合法
                if not ok:
                    logger.error(f"BlogGenerator: Failed to insert daily market report: {insert_res}")
                    return "Failed to insert Daily Market Intelligence blog post."
                inserted_rows = insert_res.get("data", []) if isinstance(insert_res, dict) else []
                post_id = str(inserted_rows[0].get("id") or "") if isinstance(inserted_rows, list) and inserted_rows else ""
                if passes_gate:
                    self.last_skip_reasons = skipped_evidence
                    if post_id:
                        await self._notify_approval_card(post_id, new_post, result)
                    return "Successfully generated Daily Market Intelligence blog post."
                failed_attempts.append((company_label, final_score, final_reasons))
                logger.warning("BlogGenerator: Draft %s (%s) scored %s (< %s); held as 'draft'.", post_id, company_label, final_score, blog_config.blog_min_send_score)

            self.last_skip_reasons = skipped_evidence
            if failed_attempts:
                try:
                    from ..system.telegram_service import telegram_service

                    await telegram_service.send_message(
                        build_daily_failure_telegram_html(failed_attempts, blog_config.blog_min_send_score), parse_mode="HTML"
                    )
                except Exception as tg_err:
                    logger.warning(f"BlogGenerator: Failed to send closed-loop summary: {tg_err}")
                return f"Daily Market Intelligence held {len(failed_attempts)} draft(s) below quality gate."
            if skipped_evidence:
                return f"Skipped Daily Market Intelligence: no grounded evidence pack for {len(skipped_evidence)} candidate(s) (0 drafts, 0 LLM calls)."
            return "Failed to generate market report."
        except Exception as e:
            logger.error(f"Error drafting daily market report physical: {e}", exc_info=True)
            return f"Failed to draft daily market report: {e}"

    async def draft_from_leads_physical(self, task_id: str, lead_ids: list[str]) -> str:
        """Physical execution of lead-driven blog drafting with strict grounded evidence gate."""
        self.last_skip_reasons = []
        try:
            success, leads_res = self.execute_query(self.supabase_client.table("leads").select("*").in_("id", lead_ids), "Fetch leads physical")  # 合法
            leads = leads_res.get("data", []) if success else []
            if not leads:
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
            if new_posts:
                self.execute_query(self.supabase_client.table("blog_posts").insert(new_posts), "Insert generated posts")  # 合法
            if not new_posts and skipped_evidence:
                return f"Skipped draft_from_leads: no grounded evidence pack for {len(skipped_evidence)} lead(s) (0 drafts, 0 LLM calls)."
            return f"Successfully generated {len(new_posts)} blog drafts from {len(lead_ids)} leads (skipped {len(skipped_evidence)} without evidence)."
        except Exception as e:
            logger.error(f"BlogGenerator: Physical draft from leads failed: {e}")
            raise e

    async def submit_blog(self, post_id: str) -> tuple[bool, dict]:
        from .blog_lifecycle_service import BlogLifecycleService

        success, res = self.execute_query(self.supabase_client.table("blog_posts").select("*").eq("id", post_id), "Select post") # 合法
        post = res.get("data", [None])[0] if success and res.get("data") else None
        if not post:
            return False, {"error": "Post not found"}
        score = self.calculate_ai_score(post.get("content", ""), title=str(post.get("title", "")))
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

    def calculate_ai_score(self, content: str, *, title: str = "", context_text: str = "") -> int:
        score, _ = GuardrailService.score_b2b_article(title, content, context_text=context_text, config=load_settings_model(BlogQualityConfig, self.supabase_client))
        return score
