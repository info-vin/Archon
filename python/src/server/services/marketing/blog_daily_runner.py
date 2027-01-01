"""Daily Market Report & lead-driven blog drafting orchestration with persistent idempotency."""

from __future__ import annotations

from typing import Any

from google.genai import types

from ...config.logfire_config import get_logger
from ...repositories.blog_daily_receipt_repository import (
    DailyCandidateReceiptUnavailableError,
    DailyNotificationStatusEnum,
    build_candidate_key,
    claim_daily_candidate,
    close_daily_candidate_receipt,
    find_legacy_task_blog_posts,
    list_task_candidate_receipts,
    make_candidate_report,
    reconcile_existing_receipt,
    reconcile_legacy_posts,
)
from .blog_daily_finalize import finalize_daily_run, finalize_review_candidate
from .blog_daily_outcomes import build_daily_run_result, compute_cross_round_stats
from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    collect_grounded_research_evidence,
    has_grounded_evidence_pack,
    make_evidence_skip_entry,
)
from .blog_research_audit import resolve_daily_candidate_entries, score_and_rewrite_draft

logger = get_logger(__name__)

_RUNTIME_GROUNDING_REMINDER = (
    "[Ground-Truth Alignment Rules]\n"
    "1. Explicitly cite the target company name from the context above.\n"
    "2. Never fabricate percentages or ROI ranges (e.g., unverified maintenance %); cite only verified figures.\n"
    "3. Keep general reference case studies clearly labeled as reference examples; never attribute them as the target company's own metrics.\n"
    "4. Provide substantive conditions for when NOT to adopt / when to defer adoption and concrete maintenance trade-offs (never heading-only labels)."
)


def _try_close_receipt(supabase: Any, **kwargs: Any) -> None:
    try:
        close_daily_candidate_receipt(supabase, **kwargs)
    except Exception as close_err:
        logger.error("BlogGenerator: Failed to close daily candidate receipt: %s", close_err)


def _try_cross_round_stats(
    sb: Any, task_id: str, legacy_posts: list[dict[str, Any]] | None,
    candidate_reports: list[dict[str, Any]], usage_summaries: list[dict[str, Any]], unknown: bool,
) -> dict[str, Any]:
    try:
        return compute_cross_round_stats(
            sb, task_id, legacy_posts, candidate_reports,
            current_usage_summaries=usage_summaries, current_unknown=unknown,
        )
    except Exception:
        return {}


def _find_other_daily_post(generator: Any, task_id: str) -> str | None:
    try:
        res = generator._find_existing_daily_blog_post_id(exclude_task_id=task_id)
    except TypeError:
        res = generator._find_existing_daily_blog_post_id()
    return str(res) if res else None


async def run_daily_market_report(
    generator: Any,
    *,
    task_id: str,
    task_data: dict[str, Any],
    sys_prompt: str,
    blog_config: Any,
) -> str:
    """Execute Daily Market Report with persistent per-candidate receipts, notification truth, and cross-round usage."""
    generator.last_skip_reasons = []
    generator.last_run_result = {}
    clean_task_id = str(task_id or "").strip()
    if not clean_task_id:
        generator.last_run_result = build_daily_run_result(
            outcome="failed", task_id="", candidate_reports=[], usage_summaries=[],
            has_unknown_side_effect=False, reason="missing_task_id",
        )
        return "Failed to draft daily market report: missing task_id."

    sb = generator.supabase_client
    newly_held: list[tuple[str, int, list[str]]] = []
    reused_held_count = 0
    skipped_evidence: list[dict[str, Any]] = []
    candidate_reports: list[dict[str, Any]] = []
    usage_summaries: list[dict[str, Any]] = []
    has_unknown_side_effect = False
    this_round_unknown = False
    reused_review_post_id: str | None = None
    reused_review_action: str | None = None
    legacy_posts_cache: list[dict[str, Any]] | None = None

    try:
        existing_task_receipts = list_task_candidate_receipts(sb, clean_task_id)
        if not existing_task_receipts:
            existing_post_id = _find_other_daily_post(generator, clean_task_id)
            if existing_post_id:
                logger.info("BlogGenerator: Daily market report already exists (%s); skipping.", existing_post_id)
                generator.last_run_result = build_daily_run_result(
                    outcome="skipped_duplicate", task_id=clean_task_id, candidate_reports=[],
                    usage_summaries=[], has_unknown_side_effect=False, existing_post_id=existing_post_id,
                )
                return f"Skipped duplicate daily market report (existing post: {existing_post_id})."

        default_title = str(task_data.get("title", "Daily Market Intelligence"))
        candidates = resolve_daily_candidate_entries(task_data, default_title)[
            : max(1, blog_config.blog_candidate_fallback_limit)
        ]
        search_tools = (
            [types.Tool(google_search=types.GoogleSearch())] if blog_config.blog_enable_search_grounding else None
        )

        async def _gen_grounded(c: str, sp: str, lbl: str) -> tuple[str, dict[str, Any]]:
            raw_out, parsed_out = await generator._generate_json_with_prompt(c, sp, lbl, tools=search_tools)
            return str(raw_out), parsed_out if isinstance(parsed_out, dict) else {}

        def _get_legacy_posts() -> list[dict[str, Any]]:
            nonlocal legacy_posts_cache
            if legacy_posts_cache is None:
                legacy_posts_cache = find_legacy_task_blog_posts(sb, clean_task_id)
            return legacy_posts_cache

        for idx, cand in enumerate(candidates):
            company_label = str(cand["company_name"])
            cand_desc = str(cand["description"])
            cand_lead_id = cand.get("lead_id")
            cand_meta = cand.get("metadata", {}) if isinstance(cand.get("metadata"), dict) else {}
            cand_task_data = {**task_data, "metadata": cand_meta}
            cand_key = build_candidate_key(idx, cand_lead_id, company_label)

            claim_state, receipt_row = claim_daily_candidate(
                sb, task_id=clean_task_id, candidate_key=cand_key, candidate_index=idx,
                lead_id=cand_lead_id, company_name=company_label,
            )

            if claim_state == "existing":
                rec = reconcile_existing_receipt(
                    receipt_row, cand_key=cand_key, cand_lead_id=cand_lead_id,
                    company_label=company_label, cand_index=idx, get_legacy_posts=_get_legacy_posts,
                )
                has_unknown_side_effect = has_unknown_side_effect or bool(rec["unknown"])
                candidate_reports.append(rec["report"])
                if str(rec["action"]).startswith("reused_review"):
                    reused_review_post_id = str(rec["post_id"])
                    reused_review_action = str(rec["action"])
                    break
                if rec["action"] == "reused_draft":
                    reused_held_count += 1
                elif rec["action"] == "reused_skip":
                    skipped_evidence.append(rec["skip_entry"])
                continue

            legacy_rec = reconcile_legacy_posts(
                sb, task_id=clean_task_id, cand_key=cand_key, cand_lead_id=cand_lead_id,
                company_label=company_label, cand_index=idx, legacy_posts=_get_legacy_posts(),
            )
            if legacy_rec is not None:
                candidate_reports.append(legacy_rec["report"])
                if legacy_rec["action"] == "reused_review":
                    reused_review_post_id = str(legacy_rec["post_id"])
                    reused_review_action = "reused_review"
                    break
                reused_held_count += 1
                continue

            evidence = await collect_grounded_research_evidence(
                cand_desc, task_data=cand_task_data, supabase_client=sb, target_company_name=company_label
            )
            full_context = str(evidence["full_context"])
            if not has_grounded_evidence_pack(cand_task_data, full_context, evidence_bundle=evidence, supabase_client=sb):
                skip_entry = make_evidence_skip_entry(company_label, cand_lead_id, evidence)
                skipped_evidence.append(skip_entry)
                close_daily_candidate_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="skipped_no_evidence",
                    has_unknown_side_effect=False, skip_reason=skip_entry["reason"],
                )
                candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="skipped_no_evidence", reused=False,
                    unknown=False, skip_reason=skip_entry["reason"],
                ))
                continue

            cand_data_shape = evidence.get("data_shape")
            target_aliases = evidence.get("target_company_aliases")
            has_target_ev = evidence.get("has_target_company_evidence")
            usage_tracker = BlogUsageTracker(correlation_id=f"blog:{clean_task_id}:{idx}")
            prompt_payload = (
                f"Generate the daily market report based on this instruction:\n\n"
                f"{full_context}\n\n{_RUNTIME_GROUNDING_REMINDER}"
            )
            try:
                with blog_usage_scope(usage_tracker):
                    raw_text, result = await _gen_grounded(
                        prompt_payload, sys_prompt, "BlogGenerator.draft_daily_market_report",
                    )
                    if not raw_text:
                        usage_meta = usage_tracker.to_metadata()
                        usage_summaries.append(usage_meta)
                        close_daily_candidate_receipt(
                            sb, task_id=clean_task_id, candidate_key=cand_key, status="failed",
                            has_unknown_side_effect=False, reasons=["AI 回傳空白內容"], usage_summary=usage_meta,
                        )
                        candidate_reports.append(make_candidate_report(
                            cand_key, cand_lead_id, company_label, status="failed", reused=False,
                            unknown=False, reasons=["AI 回傳空白內容"],
                        ))
                        continue
                    audit_payload: dict[str, Any] = {}
                    result, final_title, final_content, final_score, final_reasons = await score_and_rewrite_draft(
                        result, raw_text, full_context, sys_prompt, default_title, blog_config,
                        generate_json_fn=_gen_grounded, evaluate_judge_fn=generator._evaluate_eeat_judge,
                        audit_out=audit_payload, data_shape=cand_data_shape,
                        target_company_aliases=target_aliases, has_target_company_evidence=has_target_ev,
                    )
            except Exception as llm_err:
                has_unknown_side_effect = True
                this_round_unknown = True
                usage_meta = usage_tracker.to_metadata()
                usage_summaries.append(usage_meta)
                _try_close_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="failed",
                    has_unknown_side_effect=True, reasons=[f"llm_error:{type(llm_err).__name__}"],
                    usage_summary=usage_meta,
                )
                candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="blocked_unknown_side_effect", reused=False,
                    unknown=True, reason=f"llm_error:{type(llm_err).__name__}",
                ))
                continue

            usage_meta = usage_tracker.to_metadata()
            usage_summaries.append(usage_meta)
            passes_gate = bool(audit_payload.get("passed", final_score >= blog_config.blog_min_send_score))
            cover_url = await generator._resolve_cover_url(final_title, str(result.get("excerpt", "")))
            new_post = {
                "title": final_title, "content": final_content, "excerpt": str(result.get("excerpt", "")),
                "status": "review" if passes_gate else "draft", "ai_score": final_score, "image_url": cover_url,
                "generation_metadata": build_blog_generation_metadata(
                    entry_point="daily_market_report", task_id=clean_task_id, lead_id=cand_lead_id,
                    company_name=company_label, evidence_bundle=evidence, quality_audit=audit_payload,
                    usage_tracker=usage_tracker, skip_reasons=skipped_evidence or None,
                    data_shape=cand_data_shape, candidate_index=idx, candidate_key=cand_key,
                ),
            }
            ok, insert_res = generator.execute_query(sb.table("blog_posts").insert(new_post), "Insert daily market report")  # 合法
            if not ok:
                has_unknown_side_effect = True
                this_round_unknown = True
                logger.error("BlogGenerator: Failed to insert daily market report: %s", insert_res)
                _try_close_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="failed",
                    has_unknown_side_effect=True, reasons=["blog_post_insert_failed"], usage_summary=usage_meta,
                )
                candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="failed", reused=False,
                    unknown=True, reasons=["blog_post_insert_failed"],
                ))
                generator.last_skip_reasons = skipped_evidence
                generator.last_run_result = build_daily_run_result(
                    outcome="failed", task_id=clean_task_id, candidate_reports=candidate_reports,
                    usage_summaries=usage_summaries, has_unknown_side_effect=True, this_round_unknown=True,
                    cross_round=_try_cross_round_stats(sb, clean_task_id, legacy_posts_cache, candidate_reports, usage_summaries, True),
                    reason="blog_post_insert_failed",
                )
                return "Failed to insert Daily Market Intelligence blog post."

            inserted_rows = insert_res.get("data", []) if isinstance(insert_res, dict) else []
            post_id = str(inserted_rows[0].get("id") or "") if isinstance(inserted_rows, list) and inserted_rows else ""

            if not passes_gate:
                close_daily_candidate_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="draft",
                    has_unknown_side_effect=False, blog_post_id=post_id or None, ai_score=final_score,
                    reasons=final_reasons, usage_summary=usage_meta,
                    notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value,
                )
                candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="draft", reused=False, unknown=False,
                    blog_post_id=post_id or None, ai_score=final_score, reasons=final_reasons,
                    notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value,
                ))
                newly_held.append((company_label, final_score, final_reasons))
                logger.warning("BlogGenerator: Draft %s (%s) scored %s (< %s); held as 'draft'.", post_id, company_label, final_score, blog_config.blog_min_send_score)
                continue

            return await finalize_review_candidate(
                generator, sb=sb, task_id=clean_task_id, cand_key=cand_key, cand_lead_id=cand_lead_id,
                company_label=company_label, post_id=post_id, new_post=new_post, result=result,
                final_score=final_score, final_reasons=final_reasons, usage_meta=usage_meta,
                skipped_evidence=skipped_evidence, candidate_reports=candidate_reports,
                usage_summaries=usage_summaries, has_unknown_side_effect=has_unknown_side_effect,
                this_round_unknown=this_round_unknown, legacy_posts_cache=legacy_posts_cache,
            )

        return await finalize_daily_run(
            generator, sb=sb, task_id=clean_task_id, blog_config=blog_config,
            newly_held=newly_held, reused_held_count=reused_held_count, skipped_evidence=skipped_evidence,
            candidate_reports=candidate_reports, usage_summaries=usage_summaries,
            has_unknown_side_effect=has_unknown_side_effect, this_round_unknown=this_round_unknown,
            reused_review_post_id=reused_review_post_id, reused_review_action=reused_review_action,
            legacy_posts_cache=legacy_posts_cache,
        )
    except DailyCandidateReceiptUnavailableError as receipt_err:
        logger.error("BlogGenerator: Daily candidate receipt store unavailable (fail closed): %s", receipt_err, exc_info=True)
        generator.last_skip_reasons = skipped_evidence
        eff_unk = bool(has_unknown_side_effect or usage_summaries)
        generator.last_run_result = build_daily_run_result(
            outcome="failed", task_id=clean_task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=eff_unk, this_round_unknown=eff_unk,
            cross_round=_try_cross_round_stats(sb, clean_task_id, legacy_posts_cache, candidate_reports, usage_summaries, eff_unk),
            reason="daily_candidate_receipt_store_unavailable",
        )
        return f"Failed to draft daily market report: receipt store unavailable ({receipt_err})."
    except Exception as e:
        logger.error("Error drafting daily market report physical: %s", e, exc_info=True)
        generator.last_skip_reasons = skipped_evidence
        generator.last_run_result = build_daily_run_result(
            outcome="failed", task_id=clean_task_id, candidate_reports=candidate_reports,
            usage_summaries=usage_summaries, has_unknown_side_effect=True, this_round_unknown=True,
            cross_round=_try_cross_round_stats(sb, clean_task_id, legacy_posts_cache, candidate_reports, usage_summaries, True),
            reason=f"exception:{type(e).__name__}",
        )
        return f"Failed to draft daily market report: {e}"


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
                f"Generate a blog post.\n\n{full_context}\n\n{_RUNTIME_GROUNDING_REMINDER}",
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
