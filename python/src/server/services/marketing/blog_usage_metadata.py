"""Correlated blog token usage tracking and SSOT generation_metadata builders."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ...config.logfire_config import get_logger
from ..lead_receipt_validation import parse_nonneg_cost_decimal, quantize_cost_usd
from ..token_usage_service import ReceiptUsageTracker, TokenUsageService, receipt_usage_scope

logger = get_logger(__name__)

_active_blog_usage_tracker: ContextVar[BlogUsageTracker | None] = ContextVar("active_blog_usage_tracker", default=None)


def resolve_blog_stage(context_label: str) -> str:
    """Normalize a BlogGenerator context_label into a stable billing/audit stage identifier."""
    label = (context_label or "").strip().lower()
    if "eeat_judge" in label:
        return "eeat_judge"
    if "revise_rejected_blog" in label:
        return "revise_rejected_blog"
    if "rewrite" in label:
        return "rewrite"
    if "draft_from_leads" in label:
        return "draft_from_leads"
    if "draft_blog" in label:
        return "draft_blog"
    if "draft_daily_market_report" in label:
        return "draft"
    return label.split(".")[-1] if "." in label else (label or "unknown")


def _extract_valid_token_count(usage_meta: Any, attr: str) -> int | None:
    if usage_meta is None:
        return None
    val = getattr(usage_meta, attr, None)
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    return None


@dataclass
class BlogUsageTracker:
    """Correlates every blog LLM response to TokenUsageService without guessing models or fabricating zeros."""

    correlation_id: str
    stages: list[dict[str, Any]] = field(default_factory=list)
    _seen_request_ids: set[str] = field(default_factory=set, repr=False)

    def _next_request_id(self, stage: str) -> str:
        """Allocate a guaranteed-unique request_id across all stages in this tracker."""
        for _ in range(8):
            candidate = f"blog-{stage}-{uuid.uuid4().hex[:12]}"
            if candidate not in self._seen_request_ids:
                self._seen_request_ids.add(candidate)
                return candidate
        fallback = f"blog-{stage}-{uuid.uuid4().hex}"
        self._seen_request_ids.add(fallback)
        return fallback

    def record_invocation_error(
        self,
        *,
        requested_model: str | None,
        context_label: str,
        error: BaseException,
    ) -> dict[str, Any]:
        """Record an unconfirmed stage when an LLM call fails/times out so total cost never falsely confirms."""
        stage = resolve_blog_stage(context_label)
        context_type = f"blog_generation:{stage}"
        request_id = self._next_request_id(stage)
        model_label = requested_model.strip() if isinstance(requested_model, str) and requested_model.strip() else "unknown"
        entry: dict[str, Any] = {
            "stage": stage,
            "request_id": request_id,
            "context_type": context_type,
            "model": model_label,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "usage_confirmed": False,
            "status": "unknown_usage",
            "reason": f"llm_invocation_error:{type(error).__name__}",
        }
        self.stages.append(entry)
        return entry

    async def log_response(
        self,
        response: Any,
        *,
        requested_model: str | None,
        context_label: str,
    ) -> dict[str, Any]:
        stage = resolve_blog_stage(context_label)
        context_type = f"blog_generation:{stage}"
        request_id = self._next_request_id(stage)

        resp_model = getattr(response, "model_version", None)
        actual_model = (
            resp_model.strip()
            if isinstance(resp_model, str) and resp_model.strip()
            else (requested_model.strip() if isinstance(requested_model, str) and requested_model.strip() else None)
        )
        usage_meta = getattr(response, "usage_metadata", None)
        in_tokens = _extract_valid_token_count(usage_meta, "prompt_token_count")
        out_tokens = _extract_valid_token_count(usage_meta, "candidates_token_count")

        if actual_model is None or in_tokens is None or out_tokens is None:
            reason = "missing_model" if actual_model is None else "missing_usage_metadata"
            entry: dict[str, Any] = {
                "stage": stage,
                "request_id": request_id,
                "context_type": context_type,
                "model": actual_model or "unknown",
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "cost_usd": None,
                "usage_confirmed": False,
                "status": "unknown_usage",
                "reason": reason,
            }
            self.stages.append(entry)
            return entry

        call_tracker = ReceiptUsageTracker()
        try:
            with receipt_usage_scope(run_id=self.correlation_id, batch_id=stage, tracker=call_tracker):
                await TokenUsageService.log_usage(
                    request_id=request_id,
                    user_id=None,
                    model=actual_model,
                    provider="google",
                    input_tokens=in_tokens,
                    output_tokens=out_tokens,
                    context_type=context_type,
                    run_id=self.correlation_id,
                    batch_id=stage,
                )
        except Exception as log_err:
            logger.warning("BlogUsageTracker: TokenUsageService.log_usage failed (%s): %s", stage, log_err)
            entry = {
                "stage": stage,
                "request_id": request_id,
                "context_type": context_type,
                "model": actual_model,
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "cost_usd": None,
                "usage_confirmed": False,
                "status": "log_failed",
                "reason": f"exception:{type(log_err).__name__}",
            }
            self.stages.append(entry)
            return entry

        matched_record = next(
            (
                rec
                for rec in call_tracker.records
                if rec.request_id == request_id
                and rec.model == actual_model
                and rec.input_tokens == in_tokens
                and rec.output_tokens == out_tokens
                and rec.run_id == self.correlation_id
                and rec.batch_id == stage
            ),
            None,
        )
        if call_tracker.has_unconfirmed_usage():
            reasons = sorted(
                {part.strip() for val in call_tracker.unconfirmed_items.values() for part in val.split(",") if part.strip()}
            )
            has_persist_err = any(
                r == "token_usage_persist_failed" or r.startswith("token_usage_error:") for r in reasons
            )
            status = (
                "log_failed"
                if has_persist_err
                else ("missing_pricing" if any(r.startswith("missing_pricing:") for r in reasons) else "log_failed")
            )
            entry = {
                "stage": stage,
                "request_id": request_id,
                "context_type": context_type,
                "model": actual_model,
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "cost_usd": None,
                "usage_confirmed": False,
                "status": status,
                "reason": ",".join(reasons),
            }
        elif matched_record is None:
            entry = {
                "stage": stage,
                "request_id": request_id,
                "context_type": context_type,
                "model": actual_model,
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "cost_usd": None,
                "usage_confirmed": False,
                "status": "unknown_usage",
                "reason": "missing_usage_record",
            }
        else:
            entry = {
                "stage": stage,
                "request_id": request_id,
                "context_type": context_type,
                "model": actual_model,
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "cost_usd": matched_record.cost_usd,
                "usage_confirmed": True,
                "status": "logged",
                "reason": None,
            }
        self.stages.append(entry)
        return entry

    def to_metadata(self, prior_usage: dict[str, Any] | None = None) -> dict[str, Any]:
        prior_stages = (
            [dict(s) for s in prior_usage.get("stages", []) if isinstance(s, dict)]
            if isinstance(prior_usage, dict)
            else []
        )
        all_stages = [*prior_stages, *self.stages]
        confirmed = all(bool(s.get("usage_confirmed")) for s in all_stages) if all_stages else False
        reasons = sorted(
            {
                part.strip()
                for s in all_stages
                if not s.get("usage_confirmed") and s.get("reason")
                for part in str(s.get("reason")).split(",")
                if part.strip()
            }
        )
        in_sum = sum(int(s["input_tokens"]) for s in all_stages if isinstance(s.get("input_tokens"), int))
        out_sum = sum(int(s["output_tokens"]) for s in all_stages if isinstance(s.get("output_tokens"), int))
        parsed_costs = [parse_nonneg_cost_decimal(s.get("cost_usd")) for s in all_stages]
        all_costs_valid = bool(parsed_costs) and all(c is not None for c in parsed_costs)
        if not all_costs_valid and all_stages:
            confirmed = False
        known_cost = (
            quantize_cost_usd(sum((c for c in parsed_costs if c is not None), Decimal("0")))
            if confirmed and all_costs_valid
            else None
        )
        return {
            "correlation_id": self.correlation_id,
            "usage_confirmed": confirmed,
            "total_calls": len(all_stages),
            "known_input_tokens": in_sum,
            "known_output_tokens": out_sum,
            "known_cost_usd": known_cost,
            "unconfirmed_reasons": reasons,
            "stages": all_stages,
        }


@contextmanager
def blog_usage_scope(tracker: BlogUsageTracker) -> Iterator[BlogUsageTracker]:
    token = _active_blog_usage_tracker.set(tracker)
    try:
        yield tracker
    finally:
        _active_blog_usage_tracker.reset(token)


def get_active_blog_usage_tracker() -> BlogUsageTracker | None:
    return _active_blog_usage_tracker.get()


def summarize_evidence_sources(bundle: dict[str, Any] | None) -> dict[str, Any]:
    """Serialize compact traceable evidence source references for blog_posts.generation_metadata."""
    if not isinstance(bundle, dict):
        return {"rag_sources": [], "verified_source_ids": [], "website_url": None, "has_website_summary": False}
    rag_refs = [
        {"source_id": str(h["source_id"]), "url": h.get("url"), "similarity_score": h.get("similarity_score")}
        for h in (bundle.get("rag_sources") or [])
        if isinstance(h, dict) and h.get("source_id")
    ]
    verified_ids = [
        str(s["source_id"])
        for s in (bundle.get("verified_sources") or [])
        if isinstance(s, dict) and s.get("source_id")
    ]
    web = bundle.get("website_summary") if isinstance(bundle.get("website_summary"), dict) else None
    return {
        "rag_sources": rag_refs,
        "verified_source_ids": verified_ids,
        "website_url": str(web.get("url")) if web and web.get("url") else None,
        "has_website_summary": bool(web and str(web.get("snippet") or "").strip()),
    }


def build_blog_generation_metadata(
    *,
    entry_point: str,
    task_id: str | None = None,
    lead_id: str | None = None,
    company_name: str | None = None,
    evidence_bundle: dict[str, Any] | None = None,
    quality_audit: dict[str, Any] | None = None,
    usage_tracker: BlogUsageTracker | None = None,
    skip_reasons: list[dict[str, Any]] | None = None,
    data_shape: list[str] | None = None,
    candidate_index: int | None = None,
    candidate_key: str | None = None,
) -> dict[str, Any]:
    """Construct SSOT generation_metadata for newly drafted blog_posts."""
    meta: dict[str, Any] = {
        "entry_point": entry_point,
        "task_id": task_id,
        "lead_id": lead_id,
        "company_name": company_name,
        "evidence_sources": summarize_evidence_sources(evidence_bundle),
    }
    if quality_audit is not None:
        meta["quality_audit"] = quality_audit
    if usage_tracker is not None:
        meta["token_usage"] = usage_tracker.to_metadata()
    if skip_reasons:
        meta["evidence_skip_reasons"] = list(skip_reasons)
    if data_shape:
        meta["data_shape"] = list(data_shape)
    if candidate_index is not None:
        meta["candidate_index"] = candidate_index
    if candidate_key:
        meta["candidate_key"] = candidate_key
    return meta


def merge_revision_generation_metadata(
    existing_meta: dict[str, Any],
    *,
    revision_count: int,
    revision_notes: str,
    quality_audit: dict[str, Any],
    usage_tracker: BlogUsageTracker,
) -> dict[str, Any]:
    """Merge revision audit and usage while preserving original provenance and prior audit history."""
    merged = dict(existing_meta)
    prior_history = merged.get("audit_history")
    audit_history: list[dict[str, Any]] = [dict(x) for x in prior_history if isinstance(x, dict)] if isinstance(prior_history, list) else []
    prev_audit = merged.get("quality_audit")
    if isinstance(prev_audit, dict) and prev_audit:
        audit_history.append(dict(prev_audit))
    prior_usage = merged.get("token_usage") if isinstance(merged.get("token_usage"), dict) else None
    merged.update(
        {
            "revision_count": revision_count,
            "last_revision_notes": revision_notes[:240],
            "quality_audit": quality_audit,
            "audit_history": audit_history,
            "token_usage": usage_tracker.to_metadata(prior_usage=prior_usage),
        }
    )
    return merged


def make_evidence_skip_entry(company_name: str, lead_id: str | None, evidence: dict[str, Any]) -> dict[str, Any]:
    """Build a uniform traceable skip record when grounded evidence is absent."""
    return {
        "company_name": company_name,
        "lead_id": lead_id,
        "reason": evidence.get("skip_reason") or "no_grounded_evidence",
        "checked_source_ids": list(evidence.get("checked_source_ids") or []),
    }
