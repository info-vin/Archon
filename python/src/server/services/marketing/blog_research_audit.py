"""Research (RAG/Librarian/Website) & Quality Audit (Guardrail/E-E-A-T) helpers for BlogGenerator."""

from collections.abc import Awaitable, Callable
from html import escape
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.schemas.blog_quality_settings import BlogQualityConfig, extract_lead_rag_query_and_website
from src.server.services.guardrail_service import GuardrailService
from src.server.services.librarian_service import LibrarianService

from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    collect_grounded_research_evidence,
    has_grounded_evidence_pack,
    merge_revision_generation_metadata,
)

__all__ = [
    "BlogUsageTracker",
    "blog_usage_scope",
    "build_blog_generation_metadata",
    "build_daily_failure_telegram_html",
    "build_daily_research_context",
    "collect_grounded_research_evidence",
    "evaluate_eeat_judge",
    "fetch_expert_style_context",
    "has_grounded_evidence_pack",
    "merge_revision_generation_metadata",
    "resolve_daily_candidate_entries",
    "resolve_daily_candidates",
    "revise_rejected_blog_post",
    "score_and_rewrite_draft",
]

logger = get_logger(__name__)

GenerateJsonFn = Callable[[str, str, str], Awaitable[tuple[str, dict[str, Any]]]]
EvaluateJudgeFn = Callable[[str, str, str, Any], Awaitable[tuple[int, list[str]] | None]]


async def fetch_expert_style_context(query: str) -> str:
    """Gather RAG case evidence and Librarian brand-voice constraints for content drafting."""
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


async def build_daily_research_context(
    task_desc: str, style_context_fn: Callable[[str], Awaitable[str]]
) -> str:
    """Assemble grounded research context (RAG + Librarian constraints + official website snippet)."""
    from .sales_pitch import _fetch_company_website_snippet

    rag_query, website_url = extract_lead_rag_query_and_website(task_desc)
    rag_context = await style_context_fn(rag_query)
    site_snippet = await _fetch_company_website_snippet(website_url) if website_url else ""
    site_block = f"\n[官網實證摘要]: {site_snippet}" if site_snippet else ""
    return f"{task_desc}\n{rag_context}{site_block}".strip()


async def evaluate_eeat_judge(
    generate_json_fn: GenerateJsonFn,
    title: str,
    content: str,
    context_text: str,
    blog_config: Any,
) -> tuple[int, list[str]] | None:
    """Layer 2 E-E-A-T + B2B marketing voice judge (1-5 weighted to 0-100); returns None on offline/fallback."""
    if not getattr(blog_config, "blog_enable_eeat_judge", True):
        return None
    from src.server.schemas.blog_quality_settings import EEAT_JUDGE_SYSTEM_PROMPT

    judge_input = f"Target Context:\n{context_text[:900]}\n\nTitle: {title}\nContent:\n{content[:1800]}"
    try:
        raw_judge, parsed = await generate_json_fn(
            judge_input, EEAT_JUDGE_SYSTEM_PROMPT, "BlogGenerator.eeat_judge"
        )
        if not raw_judge or not isinstance(parsed, dict) or not any(k in parsed for k in ("expertise", "trust")):
            return None
        score = blog_config.compute_eeat_score(parsed)
        return score, [str(w).strip() for w in (parsed.get("weaknesses") or []) if str(w).strip()]
    except Exception as judge_err:
        logger.warning("BlogGenerator: Layer 2 E-E-A-T judge skipped (%s); using Layer 1 score.", judge_err)
        return None


async def score_and_rewrite_draft(
    result: dict[str, Any],
    raw_text: str,
    full_context: str,
    sys_prompt: str,
    default_title: str,
    blog_config: Any,
    *,
    generate_json_fn: GenerateJsonFn,
    evaluate_judge_fn: EvaluateJudgeFn,
    audit_out: dict[str, Any] | None = None,
    data_shape: list[str] | None = None,
    target_company_aliases: list[str] | None = None,
    has_target_company_evidence: bool | None = None,
) -> tuple[dict[str, Any], str, str, int, list[str]]:
    """Two-layer cascade: Layer 1 deterministic floor -> Layer 2 E-E-A-T judge, with guided rewrite."""
    t0, c0 = str(result.get("title", default_title)), str(result.get("content", ""))
    s0, reasons0 = GuardrailService.score_b2b_article(
        t0, c0, context_text=full_context, config=blog_config, data_shape=data_shape,
        target_company_aliases=target_company_aliases, has_target_company_evidence=has_target_company_evidence,
    )
    layer2_used = False
    feedback = list(reasons0) if s0 < blog_config.blog_min_send_score else []
    if not feedback:
        l2 = await evaluate_judge_fn(t0, c0, full_context, blog_config)
        if l2 is not None:
            layer2_used = True
            s0, feedback = l2[0], (l2[1] if l2[0] < blog_config.blog_min_send_score else [])

    did_rewrite = False
    kept_rewrite = False
    initial_layer2_used = layer2_used
    require_l2 = bool(getattr(blog_config, "blog_enable_eeat_judge", True))
    best_result, ft, fc, fs, freasons = result, t0, c0, s0, list(reasons0)
    if feedback and blog_config.blog_max_rewrite_attempts > 0:
        did_rewrite = True
        rewrite_prompt = (
            f"Instruction:\n{full_context}\n\nPrevious JSON:\n{raw_text}\n\n"
            f"[Quality Gate Feedback (Score {s0}/{blog_config.blog_min_send_score}) — "
            f"Rewrite JSON once to fix all gaps]: {'; '.join(feedback)}"
        )
        _, rewritten = await generate_json_fn(
            rewrite_prompt, sys_prompt, "BlogGenerator.draft_daily_market_report.rewrite"
        )
        if rewritten:
            rw_t, rw_c = str(rewritten.get("title", default_title)), str(rewritten.get("content", ""))
            rw_s, rw_reasons = GuardrailService.score_b2b_article(
                rw_t, rw_c, context_text=full_context, config=blog_config, data_shape=data_shape,
                target_company_aliases=target_company_aliases, has_target_company_evidence=has_target_company_evidence,
            )
            rw_l2_used = False
            if rw_s >= blog_config.blog_min_send_score:
                l2_final = await evaluate_judge_fn(rw_t, rw_c, full_context, blog_config)
                if l2_final is not None:
                    rw_l2_used = True
                    layer2_used = True
                    rw_s, rw_reasons = l2_final
            comparable = not (initial_layer2_used and not rw_l2_used)
            if comparable and rw_s > s0:
                best_result, ft, fc, fs, freasons = rewritten, rw_t, rw_c, rw_s, rw_reasons
                kept_rewrite = True
    unscored = require_l2 and not layer2_used
    passed = (fs >= blog_config.blog_min_send_score) and not unscored
    if audit_out is not None:
        from ..report_guardrail import build_quality_audit_payload

        audit_out.update(
            build_quality_audit_payload(
                initial_score=s0, final_score=fs, min_score=blog_config.blog_min_send_score,
                passed=passed, rewritten=did_rewrite,
                kept_rewrite=kept_rewrite, layer2_used=layer2_used, reasons=freasons,
            )
        )
        if unscored:
            audit_out["unscored"] = True
    return best_result, ft, fc, fs, freasons


def resolve_daily_candidate_entries(task_data: dict[str, Any], default_title: str) -> list[dict[str, Any]]:
    """Return structured candidate entries preserving lead_id and per-candidate metadata."""
    raw_meta = task_data.get("metadata")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    raw_cands = meta.get("candidate_leads")
    if isinstance(raw_cands, list):
        resolved: list[dict[str, Any]] = []
        for c in raw_cands:
            if not isinstance(c, dict) or not str(c.get("description") or "").strip():
                continue
            cand_meta = dict(meta)
            for key in ("source_id", "evidence_pack", "lead_id", "data_shape"):
                if key in c:
                    cand_meta[key] = c[key]
            resolved.append(
                {
                    "company_name": str(c.get("company_name") or default_title),
                    "description": str(c.get("description") or ""),
                    "lead_id": str(c.get("lead_id") or "") or None,
                    "metadata": cand_meta,
                }
            )
        if resolved:
            return resolved
    return [
        {
            "company_name": default_title,
            "description": str(task_data.get("description", "")),
            "lead_id": str(meta.get("lead_id") or "") or None if isinstance(meta, dict) else None,
            "metadata": dict(meta) if isinstance(meta, dict) else {},
        }
    ]


def resolve_daily_candidates(task_data: dict[str, Any], default_title: str) -> list[tuple[str, str]]:
    """Return [(company_label, description)] from task metadata.candidate_leads or single fallback."""
    return [
        (str(entry["company_name"]), str(entry["description"]))
        for entry in resolve_daily_candidate_entries(task_data, default_title)
    ]


def build_daily_failure_telegram_html(attempts: list[tuple[str, int, list[str]]], min_score: int) -> str:
    """Build a concise Telegram HTML closed-loop escalation summary when all candidates fail the gate."""
    lines = [
        f"<b>Bob 每日文章未達送審門檻</b> · 門檻 <code>{min_score}分</code>",
        f"今日共嘗試 <code>{len(attempts)}</code> 家候選潛客，均已留存為 <code>draft</code>：",
        "",
    ]
    for idx, (company, score, reasons) in enumerate(attempts, 1):
        reason_str = "；".join(reasons[:2]) if reasons else "未達品質標準"
        lines.append(
            f"{idx}. <b>{escape(company, quote=False)}</b> — <code>{score}分</code>\n"
            f"<blockquote>{escape(reason_str[:160], quote=False)}</blockquote>"
        )
    return "\n".join(lines)


async def revise_rejected_blog_post(supabase_client: Any, post_id: str, review_notes: str) -> bool:
    """Rewrite a rejected blog_posts row using reviewer feedback, re-score via BlogQualityConfig, and re-submit."""
    from ...repositories.base_repository import BaseRepository
    from ..llm.gemini_client import get_gemini_api_keys
    from ..prompt_service import prompt_service
    from ..settings_service import load_settings_model
    from .blog_generator import BlogGenerator

    repo = BaseRepository(supabase_client)
    ok, res = repo.execute_query(
        supabase_client.table("blog_posts")
        .select("id, title, content, excerpt, image_url, generation_metadata")
        .eq("id", post_id)
        .limit(1),  # 合法
        "Fetch rejected blog post for revision",
    )
    rows = res.get("data") if ok and isinstance(res, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return False
    orig = rows[0]
    orig_title = str(orig.get("title") or "Untitled")
    orig_content = str(orig.get("content") or "")
    if not orig_content.strip():
        return False

    blog_cfg = load_settings_model(BlogQualityConfig, supabase_client)
    raw_meta = orig.get("generation_metadata")
    meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    rev_count = int(meta.get("revision_count") or 0)
    if rev_count >= max(1, blog_cfg.blog_max_rewrite_attempts):
        logger.info("BlogGenerator: Post %s reached max revision count (%s); holding without loop.", post_id, rev_count)
        return False

    raw_shape = meta.get("data_shape")
    data_shape = [str(s) for s in raw_shape if isinstance(s, str)] if isinstance(raw_shape, list) else None
    gen = BlogGenerator(supabase_client)
    effective_notes = review_notes.strip()
    if not effective_notes or effective_notes == "Rejected via Telegram":
        _, auto_reasons = GuardrailService.score_b2b_article(
            orig_title, orig_content, config=blog_cfg, data_shape=data_shape
        )
        visual_gaps = GuardrailService.find_visual_structure_gaps(
            orig_content, data_shape=data_shape, config=blog_cfg
        )
        combined = [*auto_reasons, *visual_gaps]
        effective_notes = "；".join(combined) if combined else "消除樣板套話，補強具體工程架構邊界、實測數據與不適用條件"

    sys_prompt = prompt_service.get_prompt("BLOG_DRAFT")
    candidate_keys = await get_gemini_api_keys()
    revision_context = (
        f"Original Title: {orig_title}\n\nOriginal Draft:\n{orig_content}\n\n"
        f"[Human Reviewer Rejection Feedback — MUST resolve every point without template boilerplate]:\n{effective_notes}"
    )

    from google.genai import types

    search_tools = [types.Tool(google_search=types.GoogleSearch())] if blog_cfg.blog_enable_search_grounding else None

    async def _gen_rev(p: str, s: str, lbl: str) -> tuple[str, dict[str, Any]]:
        return await gen._generate_json_with_prompt(p, s, lbl, candidate_keys, tools=search_tools)

    usage_tracker = BlogUsageTracker(correlation_id=f"blog:post:{post_id}")
    with blog_usage_scope(usage_tracker):
        raw_text, draft_obj = await _gen_rev(
            f"Revise this rejected B2B article according to the reviewer feedback:\n\n{revision_context}",
            sys_prompt,
            "BlogGenerator.revise_rejected_blog",
        )
        if not raw_text:
            return False
        audit_payload: dict[str, Any] = {}
        result, final_title, final_content, final_score, final_reasons = await score_and_rewrite_draft(
            draft_obj,
            raw_text,
            revision_context,
            sys_prompt,
            orig_title,
            blog_cfg,
            generate_json_fn=_gen_rev,
            evaluate_judge_fn=gen._evaluate_eeat_judge,
            audit_out=audit_payload,
            data_shape=data_shape,
        )
    passes = bool(audit_payload.get("passed", final_score >= blog_cfg.blog_min_send_score))
    from ..shared_constants import BlogStatusEnum
    from .blog_lifecycle_service import BlogLifecycleService
    excerpt_str = str(result.get("excerpt") or orig.get("excerpt") or "")
    cover_url = str(orig.get("image_url") or "") or await gen._resolve_cover_url(final_title, excerpt_str)
    updated_post: dict[str, Any] = {
        "title": final_title,
        "content": final_content,
        "excerpt": excerpt_str,
        "status": BlogStatusEnum.REVIEW.value if passes else BlogStatusEnum.DRAFT.value,
        "ai_score": final_score,
        "image_url": cover_url,
        "generation_metadata": merge_revision_generation_metadata(
            meta,
            revision_count=rev_count + 1,
            revision_notes=effective_notes,
            quality_audit=audit_payload,
            usage_tracker=usage_tracker,
        ),
    }
    upd_ok, _ = BlogLifecycleService(supabase_client).apply_revision_result(post_id, payload=updated_post)
    if not upd_ok:
        return False
    if passes:
        await gen._notify_approval_card(post_id, updated_post, result)
    else:
        from ..system.telegram_service import telegram_service

        await telegram_service.send_message(
            build_daily_failure_telegram_html([(final_title, final_score, final_reasons)], blog_cfg.blog_min_send_score),
            parse_mode="HTML",
        )
    return passes
