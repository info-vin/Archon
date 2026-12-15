"""Research (RAG/Librarian/Website) & Quality Audit (Guardrail/E-E-A-T) helpers for BlogGenerator."""

from collections.abc import Awaitable, Callable
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.schemas.blog_quality_settings import extract_lead_rag_query_and_website
from src.server.services.guardrail_service import GuardrailService
from src.server.services.librarian_service import LibrarianService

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
) -> tuple[dict[str, Any], str, str, int, list[str]]:
    """Two-layer cascade: Layer 1 deterministic floor -> Layer 2 E-E-A-T judge, with guided rewrite."""
    t0, c0 = str(result.get("title", default_title)), str(result.get("content", ""))
    s0, reasons0 = GuardrailService.score_b2b_article(t0, c0, context_text=full_context, config=blog_config)
    feedback = list(reasons0) if s0 < blog_config.blog_min_send_score else []
    if not feedback:
        l2 = await evaluate_judge_fn(t0, c0, full_context, blog_config)
        if l2 is not None:
            s0, feedback = l2[0], (l2[1] if l2[0] < blog_config.blog_min_send_score else [])

    if feedback and blog_config.blog_max_rewrite_attempts > 0:
        rewrite_prompt = (
            f"Instruction:\n{full_context}\n\nPrevious JSON:\n{raw_text}\n\n"
            f"[Quality Gate Feedback (Score {s0}/{blog_config.blog_min_send_score}) — "
            f"Rewrite JSON once to fix all gaps]: {'; '.join(feedback)}"
        )
        _, rewritten = await generate_json_fn(
            rewrite_prompt, sys_prompt, "BlogGenerator.draft_daily_market_report.rewrite"
        )
        if rewritten:
            result = rewritten
    ft, fc = str(result.get("title", default_title)), str(result.get("content", ""))
    fs, freasons = GuardrailService.score_b2b_article(ft, fc, context_text=full_context, config=blog_config)
    if fs >= blog_config.blog_min_send_score and feedback:
        l2_final = await evaluate_judge_fn(ft, fc, full_context, blog_config)
        if l2_final is not None:
            fs, freasons = l2_final
    return result, ft, fc, fs, freasons
