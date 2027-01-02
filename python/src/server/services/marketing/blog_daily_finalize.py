"""Post-drafting persistence, notification truth tracking, and cross-round closure for Daily Market Report."""

from __future__ import annotations

from typing import Any

from ...config.logfire_config import get_logger
from ...repositories.blog_daily_receipt_repository import (
    DailyNotificationStatusEnum,
    close_daily_candidate_receipt,
    make_candidate_report,
)
from .blog_daily_outcomes import build_daily_run_result, compute_cross_round_stats
from .blog_research_audit import build_daily_failure_telegram_html

logger = get_logger(__name__)


async def finalize_review_candidate(
    generator: Any,
    *,
    sb: Any,
    task_id: str,
    cand_key: str,
    cand_lead_id: str | None,
    company_label: str,
    post_id: str,
    new_post: dict[str, Any],
    result: dict[str, Any],
    final_score: int,
    final_reasons: list[str],
    usage_meta: dict[str, Any],
    skipped_evidence: list[dict[str, Any]],
    candidate_reports: list[dict[str, Any]],
    usage_summaries: list[dict[str, Any]],
    has_unknown_side_effect: bool,
    this_round_unknown: bool,
    legacy_posts_cache: list[dict[str, Any]] | None,
    expected_lock_owner: str | None = None,
    enforce_lock_owner: bool = False,
) -> str:
    """Persist pending notification receipt, send approval card, record delivery truth, and return honest outcome."""
    close_daily_candidate_receipt(
        sb, task_id=task_id, candidate_key=cand_key, status="review",
        has_unknown_side_effect=bool(post_id), blog_post_id=post_id or None, ai_score=final_score,
        reasons=final_reasons, usage_summary=usage_meta,
        notification_status=DailyNotificationStatusEnum.PENDING.value if post_id else DailyNotificationStatusEnum.NOT_NEEDED.value,
        checkpoint_stage="review_notify",
        expected_lock_owner=expected_lock_owner, enforce_lock_owner=enforce_lock_owner,
    )
    notif_status, notif_err = (
        await generator._notify_approval_card(post_id, new_post, result)
        if post_id
        else (DailyNotificationStatusEnum.NOT_NEEDED.value, None)
    )
    notif_unknown = notif_status == DailyNotificationStatusEnum.UNKNOWN.value
    eff_this_unknown = bool(this_round_unknown or notif_unknown)
    eff_prior_or_notif_unknown = bool(has_unknown_side_effect or notif_unknown)
    close_daily_candidate_receipt(
        sb, task_id=task_id, candidate_key=cand_key, status="review",
        has_unknown_side_effect=notif_unknown, blog_post_id=post_id or None, ai_score=final_score,
        reasons=final_reasons, usage_summary=usage_meta,
        notification_status=notif_status, notification_error=notif_err,
        checkpoint_stage="review",
        expected_lock_owner=expected_lock_owner, enforce_lock_owner=enforce_lock_owner,
    )
    candidate_reports.append(make_candidate_report(
        cand_key, cand_lead_id, company_label, status="review", reused=False, unknown=notif_unknown,
        blog_post_id=post_id or None, ai_score=final_score, reasons=final_reasons,
        notification_status=notif_status, notification_error=notif_err,
    ))
    generator.last_skip_reasons = skipped_evidence
    cross_round = compute_cross_round_stats(
        sb, task_id, legacy_posts_cache, candidate_reports,
        current_usage_summaries=usage_summaries, current_unknown=eff_prior_or_notif_unknown,
    )
    eff_unknown = bool(eff_prior_or_notif_unknown or cross_round.get("has_unknown_side_effect"))
    if notif_unknown:
        outcome = "review_saved_notify_unknown"
        ret_msg = f"Saved Daily Market Intelligence post ({post_id}) for review, but approval card notification status is unknown."
    elif notif_status == DailyNotificationStatusEnum.FAILED.value:
        outcome = "review_saved_notify_failed"
        ret_msg = f"Saved Daily Market Intelligence post ({post_id}) for review, but approval card notification failed."
    elif eff_unknown:
        outcome = "partial_review_with_unknown_side_effect"
        ret_msg = f"Saved Daily Market Intelligence post ({post_id}) for review, but another candidate has unknown side effect."
    else:
        outcome = "submitted_for_review"
        ret_msg = "Successfully generated Daily Market Intelligence blog post."
    generator.last_run_result = build_daily_run_result(
        outcome=outcome, task_id=task_id, candidate_reports=candidate_reports,
        usage_summaries=usage_summaries, has_unknown_side_effect=eff_unknown,
        this_round_unknown=eff_this_unknown, cross_round=cross_round, reason=notif_err,
    )
    return ret_msg


async def finalize_daily_run(
    generator: Any,
    *,
    sb: Any,
    task_id: str,
    blog_config: Any,
    newly_held: list[tuple[str, int, list[str]]],
    reused_held_count: int,
    skipped_evidence: list[dict[str, Any]],
    candidate_reports: list[dict[str, Any]],
    usage_summaries: list[dict[str, Any]],
    has_unknown_side_effect: bool,
    this_round_unknown: bool,
    reused_review_post_id: str | None,
    reused_review_action: str | None,
    legacy_posts_cache: list[dict[str, Any]] | None,
) -> str:
    """Finalize end-of-loop cross-round outcome, send failure alert only for newly held drafts, and return summary."""
    generator.last_skip_reasons = skipped_evidence
    cross_round = compute_cross_round_stats(
        sb, task_id, legacy_posts_cache, candidate_reports,
        current_usage_summaries=usage_summaries, current_unknown=has_unknown_side_effect,
    )
    eff_unknown = bool(has_unknown_side_effect or cross_round.get("has_unknown_side_effect"))
    if reused_review_post_id is not None:
        if reused_review_action == "reused_review_notify_unknown":
            outcome = "review_saved_notify_unknown"
            msg = f"Blocked Daily Market Intelligence re-entry: review post ({reused_review_post_id}) has unknown approval notification state."
        elif reused_review_action == "reused_review_notify_failed":
            outcome = "review_saved_notify_failed"
            msg = f"Saved Daily Market Intelligence post ({reused_review_post_id}) for review, but approval card notification failed (not re-sent)."
        elif eff_unknown:
            outcome = "blocked_unknown_side_effect"
            msg = f"Blocked Daily Market Intelligence re-entry: review post ({reused_review_post_id}) paired with unknown side effect."
        else:
            outcome = "reused_review"
            msg = f"Skipped duplicate daily market report (existing task review post: {reused_review_post_id})."
        generator.last_run_result = build_daily_run_result(
            outcome=outcome, task_id=task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=eff_unknown,
            this_round_unknown=this_round_unknown, cross_round=cross_round, existing_post_id=reused_review_post_id,
        )
        return msg

    if newly_held:
        try:
            from ..system.telegram_service import telegram_service

            await telegram_service.send_message(
                build_daily_failure_telegram_html(newly_held, blog_config.blog_min_send_score), parse_mode="HTML"
            )
        except Exception as tg_err:
            logger.warning("BlogGenerator: Failed to send closed-loop summary: %s", tg_err)

    if eff_unknown:
        generator.last_run_result = build_daily_run_result(
            outcome="blocked_unknown_side_effect", task_id=task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=True,
            this_round_unknown=this_round_unknown, cross_round=cross_round,
            reason="pending_or_unknown_side_effect_blocked",
        )
        return f"Blocked Daily Market Intelligence re-entry due to unknown side effect (total saved across rounds: {cross_round['total_saved_posts']})."

    total_held = len(newly_held) + reused_held_count
    if total_held > 0:
        generator.last_run_result = build_daily_run_result(
            outcome="held_below_gate", task_id=task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=False,
            this_round_unknown=False, cross_round=cross_round,
        )
        if reused_held_count == 0:
            return f"Daily Market Intelligence held {len(newly_held)} draft(s) below quality gate."
        return (
            f"Daily Market Intelligence held {total_held} draft(s) across rounds "
            f"({len(newly_held)} new, {reused_held_count} reused; {cross_round['total_saved_posts']} total posts) below quality gate."
        )

    if any(c.get("status") == "failed" for c in candidate_reports):
        generator.last_run_result = build_daily_run_result(
            outcome="failed", task_id=task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=False,
            this_round_unknown=False, cross_round=cross_round,
        )
        return "Failed to generate market report."

    if skipped_evidence:
        generator.last_run_result = build_daily_run_result(
            outcome="skipped_no_evidence", task_id=task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=False,
            this_round_unknown=False, cross_round=cross_round,
        )
        return f"Skipped Daily Market Intelligence: no grounded evidence pack for {len(skipped_evidence)} candidate(s) (0 drafts, 0 LLM calls)."

    generator.last_run_result = build_daily_run_result(
        outcome="failed", task_id=task_id, candidate_reports=candidate_reports,
        usage_summaries=usage_summaries, has_unknown_side_effect=False,
        this_round_unknown=False, cross_round=cross_round,
    )
    return "Failed to generate market report."


_LEAD_DRAFT_GROUNDING_REMINDER = (
    "[Ground-Truth Alignment Rules]\n"
    "1. Explicitly cite the target company name from the context above.\n"
    "2. Never fabricate percentages or ROI ranges (e.g., unverified maintenance %); cite only verified figures.\n"
    "3. Keep general reference case studies clearly labeled as reference examples; never attribute them as the target company's own metrics.\n"
    "4. Provide substantive conditions for when NOT to adopt / when to defer adoption and concrete maintenance trade-offs (never heading-only labels)."
)


async def draft_grounded_lead_posts(
    generator: Any,
    task_id: str,
    leads: list[dict[str, Any]],
    *,
    sys_prompt: str,
    candidate_keys: list[str],
    blog_cfg: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Draft blog posts only for leads with verified grounded evidence, collecting traceable skip reasons."""
    from ..guardrail_service import GuardrailService
    from ..report_guardrail import build_quality_audit_payload
    from .blog_evidence import (
        BlogUsageTracker,
        blog_usage_scope,
        build_blog_generation_metadata,
        collect_grounded_research_evidence,
        has_grounded_evidence_pack,
        make_evidence_skip_entry,
    )

    new_posts: list[dict[str, Any]] = []
    skipped_evidence: list[dict[str, Any]] = []
    for lead in leads:
        company = str(lead.get("company_name") or "目標企業")
        lead_id = str(lead.get("id") or "") or None
        lead_desc = f"Target Company: {company}. Identified Need: {lead.get('identified_need')}. Job Title: {lead.get('job_title')}"
        evidence = await collect_grounded_research_evidence(
            lead_desc,
            supabase_client=generator.supabase_client,
            rag_query_override=f"{company} {lead.get('identified_need') or ''}".strip(),
            website_url_override=str(lead.get("company_website") or "").strip() or None,
            target_company_name=company,
        )
        full_context = str(evidence["full_context"])
        if not has_grounded_evidence_pack({}, full_context, evidence_bundle=evidence, supabase_client=generator.supabase_client):
            skipped_evidence.append(make_evidence_skip_entry(company, lead_id, evidence))
            continue
        usage_tracker = BlogUsageTracker(correlation_id=f"blog:{task_id}:{lead_id or company}")
        with blog_usage_scope(usage_tracker):
            raw_text, result = await generator._generate_json_with_prompt(
                f"Generate a blog post.\n\n{full_context}\n\n{_LEAD_DRAFT_GROUNDING_REMINDER}",
                sys_prompt, "BlogGenerator.draft_from_leads", candidate_keys,
            )
        if not raw_text:
            continue
        title_str = str(result.get("title", f"Draft for {company}"))
        content_str, excerpt_str = str(result.get("content", "")), str(result.get("excerpt", ""))
        lead_shape = evidence.get("data_shape")
        score, reasons = GuardrailService.score_b2b_article(
            title_str, content_str, context_text=full_context, config=blog_cfg, data_shape=lead_shape,
            target_company_aliases=evidence.get("target_company_aliases"),
            has_target_company_evidence=evidence.get("has_target_company_evidence"),
        )
        audit_payload = build_quality_audit_payload(
            initial_score=score, final_score=score, min_score=blog_cfg.blog_min_send_score,
            passed=False, rewritten=False, kept_rewrite=False, layer2_used=False, reasons=reasons,
        )
        audit_payload["unscored"] = True
        new_posts.append({
            "title": title_str, "content": content_str, "excerpt": excerpt_str, "status": "draft",
            "ai_score": score, "lead_id": lead_id, "image_url": await generator._resolve_cover_url(title_str, excerpt_str),
            "generation_metadata": build_blog_generation_metadata(
                entry_point="draft_from_leads", task_id=task_id, lead_id=lead_id, company_name=company,
                evidence_bundle=evidence, quality_audit=audit_payload, usage_tracker=usage_tracker,
                data_shape=lead_shape,
            ),
        })
    return new_posts, skipped_evidence
