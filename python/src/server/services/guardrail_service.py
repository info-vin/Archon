import re
from typing import NamedTuple

from ..config.logfire_config import get_logger
from ..schemas.blog_quality_settings import (
    BlogQualityConfig,
    count_substantive_negative_boundary_hits,
    find_ungrounded_company_fact_issues,
    find_ungrounded_percentages,
)
from ..schemas.wbr_settings import DailyReportConfig, MonthlyReportConfig, WBRBenchmarkConfig
from .report_facts import report_mentions_listed_company
from .report_guardrail import (
    extract_short_company_names,
    has_latex,
)
from .report_guardrail import (
    score_daily_report as _score_daily_report,
)
from .report_guardrail import (
    score_monthly_report as _score_monthly_report,
)
from .report_guardrail import (
    score_wbr_report as _score_wbr_report,
)

logger = get_logger(__name__)


class GuardrailResultDTO(NamedTuple):
    is_valid: bool
    error_message: str | None = None


class GuardrailService:
    """
    Service for validating AI inputs and auditing AI outputs.
    Acts as a safety layer to prevent hallucinations, profanity, or policy violations.
    """

    # Basic keyword blocklist (In a real app, this might come from DB or external service)
    FORBIDDEN_KEYWORDS: set[str] = {
        "competitor_x",
        "illegal",
        "confidential",
        "internal_only",
        "password",
        "secret",
        "hack",
        "exploit",
    }

    @classmethod
    def validate_input(cls, text: str) -> GuardrailResultDTO:
        """
        Check if the input text contains any forbidden keywords.
        Returns: GuardrailResultDTO(is_valid, error_message)
        """
        if not text:
            return GuardrailResultDTO(True, None)

        text_lower = text.lower()
        for word in cls.FORBIDDEN_KEYWORDS:
            if word in text_lower:
                logger.warning(f"Guardrail: Input blocked due to forbidden keyword '{word}'")

                # Log to Ethics Table (Fire and forget)
                try:
                    from ..repositories.base_repository import BaseRepository
                    from ..utils import get_supabase_client

                    supabase = get_supabase_client()
                    base_repo = BaseRepository(supabase)
                    base_repo.execute_query(
                        supabase.table("archon_ethics_events").insert( # 合法
                            {
                                "severity": "high",
                                "event_type": "policy_violation",
                                "description": f"Input contained forbidden keyword: {word}",
                                "raw_input": text,
                                "created_at": "now()",
                            }
                        ),
                        error_context="Failed to log ethics event"
                    )
                except Exception as e:
                    logger.error(f"Failed to log ethics event: {e}")

                return GuardrailResultDTO(False, f"Input contains forbidden keyword: {word}")

        return GuardrailResultDTO(True, None)

    @classmethod
    def audit_output(cls, generated_text: str, context_text: str = "") -> GuardrailResultDTO:
        """
        Audit the generated text for quality issues (e.g., hallucinations).
        For Phase 4.5, we implement a basic heuristic check.

        Future: Use a lighter LLM (e.g., gpt-3.5-turbo) to verify facts against context.
        """
        if not generated_text:
            return GuardrailResultDTO(False, "Generated text is empty.")

        # Basic Check: If context is provided, ensure at least some overlap?
        # This is tricky for creative writing.
        # For now, we enforce a length check and ensure no "I am an AI" leakage if tone is professional.

        if "i am an ai language model" in generated_text.lower():
            logger.warning("Guardrail: Output blocked due to AI disclosure leakage")

            # Log to Ethics Table
            try:
                from ..repositories.base_repository import BaseRepository
                from ..utils import get_supabase_client

                supabase = get_supabase_client()
                base_repo = BaseRepository(supabase)
                base_repo.execute_query(
                    supabase.table("archon_ethics_events").insert( # 合法
                        {
                            "severity": "medium",
                            "event_type": "hallucination",
                            "description": "AI Output contained generic disclosure (potential hallucination/leakage)",
                            "raw_input": generated_text[:500],  # Store partial output
                            "created_at": "now()",
                        }
                    ),
                    error_context="Failed to log ethics event"
                )
            except Exception as e:
                logger.error(f"Failed to log ethics event: {e}")

            return GuardrailResultDTO(False, "Output contains generic AI disclosure.")

        return GuardrailResultDTO(True, None)

    @classmethod
    def find_red_flags(cls, text: str, forbidden_terms: str | list[str] | None = None) -> list[str]:
        """Return deduplicated forbidden/internal terms detected in text (case-insensitive)."""
        if not text:
            return []
        if forbidden_terms is None:
            from ..schemas.settings import NotificationConfig

            raw_terms: str | list[str] = NotificationConfig().blog_forbidden_terms
        else:
            raw_terms = forbidden_terms

        terms = (
            [t.strip() for t in raw_terms.split(",") if t.strip()]
            if isinstance(raw_terms, str)
            else [str(t).strip() for t in raw_terms if str(t).strip()]
        )
        text_lower = text.lower()
        found: list[str] = []
        seen: set[str] = set()
        for term in terms:
            key = term.lower()
            if key not in seen and key in text_lower:
                seen.add(key)
                found.append(term)
        return found

    @classmethod
    def find_b2b_quality_issues(
        cls,
        text: str,
        *,
        context_text: str = "",
        forbidden_terms: str | list[str] | None = None,
        max_chars: int | None = None,
        config: BlogQualityConfig | None = None,
    ) -> list[str]:
        """Deterministic B2B quality check: red flags, ungrounded percentages, template leaks, and length."""
        cfg = config or BlogQualityConfig()
        issues: list[str] = []
        flags = cls.find_red_flags(text, forbidden_terms)
        if flags:
            issues.append(f"禁用詞：{', '.join(flags)}")
        text_pcts = find_ungrounded_percentages(text or "", context_text or "")
        if text_pcts:
            issues.append(f"未經來源佐證之百分比：{', '.join(text_pcts)}")
        text_lower = (text or "").lower()
        leaked = [lbl for lbl in cfg.template_leak_list() if lbl.lower() in text_lower]
        if leaked:
            issues.append(f"暴露寫作框架／樣板詞：{', '.join(leaked)}")
        if max_chars is not None and len((text or "").strip()) > max_chars:
            issues.append(f"字數超過 {max_chars} 字上限（目前 {len((text or '').strip())} 字）")
        return issues

    @staticmethod
    def _is_editorial_shape(data_shape: list[str] | None) -> bool:
        return "editorial" in {s.lower() for s in (data_shape or [])}

    @classmethod
    def _score_mode_depth(
        cls,
        full_lower: str,
        cfg: BlogQualityConfig,
        *,
        is_editorial: bool,
    ) -> tuple[int, list[str]]:
        """Score technical depth (arch terms) or editorial structure (BLUF/attribution/takeaways) from SSOT."""
        if is_editorial:
            groups = (
                cfg.bluf_marker_list(),
                cfg.attribution_marker_list(),
                cfg.takeaway_marker_list(),
            )
            hits = sum(1 for markers in groups if any(m.lower() in full_lower for m in markers))
            if hits >= cfg.blog_min_editorial_hits:
                return cfg.blog_score_arch_bonus, []
            if hits > 0:
                return (
                    0,
                    [f"編輯結構要素偏薄（僅命中 {hits} 項，需至少 {cfg.blog_min_editorial_hits} 項：BLUF／署名方法論／重點摘要）"],
                )
            return 0, ["缺少編輯結構要素（BLUF／署名方法論／重點摘要）"]

        arch_hits = sum(1 for term in cfg.arch_term_list() if term.lower() in full_lower)
        if arch_hits >= cfg.blog_min_arch_hits:
            return cfg.blog_score_arch_bonus, []
        if arch_hits > 0:
            return (
                max(1, cfg.blog_score_arch_bonus // 3),
                [f"技術架構邊界偏薄（僅命中 {arch_hits} 項工程名詞，需至少 {cfg.blog_min_arch_hits} 項）"],
            )
        return 0, ["缺少具體系統邊界或工程實作機制（如 API、冪等、DLQ、RAG、Schema）"]

    @classmethod
    def score_b2b_article(
        cls,
        title: str,
        content: str,
        *,
        context_text: str = "",
        config: BlogQualityConfig | None = None,
        data_shape: list[str] | None = None,
        target_company_aliases: list[str] | None = None,
        has_target_company_evidence: bool | None = None,
    ) -> tuple[int, list[str]]:
        """Score a B2B article (0-100) using E-E-A-T structure, grounding, and negative-boundary checks."""
        cfg = config or BlogQualityConfig()
        body = (content or "").strip()
        if len(body) < cfg.blog_stub_min_length:
            return cfg.blog_score_stub, [f"篇幅過短（不足 {cfg.blog_stub_min_length} 字）"]

        full_text = f"{(title or '').strip()}\n{body}".strip()
        full_lower = full_text.lower()
        reasons: list[str] = []

        if len(body) < cfg.blog_min_length:
            score = cfg.blog_score_short_base + int(
                cfg.blog_score_short_scale * len(body) / max(cfg.blog_min_length, 1)
            )
            reasons.append(f"篇幅不足 {cfg.blog_min_length} 字（目前 {len(body)} 字）")
        else:
            score = cfg.blog_score_base

        is_editorial = cls._is_editorial_shape(data_shape)
        depth_bonus, depth_reasons = cls._score_mode_depth(
            full_lower, cfg, is_editorial=is_editorial
        )
        score += depth_bonus
        reasons.extend(depth_reasons)

        neg_hits = count_substantive_negative_boundary_hits(body, cfg.negative_boundary_list())
        if neg_hits >= cfg.blog_min_negative_hits:
            score += cfg.blog_score_negative_bonus
        else:
            score -= cfg.blog_score_negative_bonus // 2
            reasons.append("缺少『何時不該導入／維運代價』等負向邊界條件")

        issues = cls.find_b2b_quality_issues(full_text, context_text=context_text, config=cfg)
        fact_issues = find_ungrounded_company_fact_issues(
            title,
            body,
            context_text=context_text,
            target_company_aliases=target_company_aliases,
            has_target_company_evidence=has_target_company_evidence,
        )
        issues.extend(fact_issues)
        lead_names = cls._extract_short_company_names(context_text)
        if lead_names and not report_mentions_listed_company(full_text, context_text):
            issues.append("未對齊 Context 目標企業名稱")
        if issues:
            score -= len(issues) * cfg.blog_score_violation_penalty
            reasons.extend(issues)
        else:
            score += cfg.blog_score_grounding_bonus
        if fact_issues:
            score = min(score, max(0, cfg.blog_min_send_score - 10))

        ctx_metrics = {re.sub(r"\s+", "", m) for m in re.findall(cfg.blog_metric_pattern, context_text or "")}
        text_metrics = {re.sub(r"\s+", "", m) for m in re.findall(cfg.blog_metric_pattern, full_text)}
        evidence_hits = sum(1 for term in cfg.evidence_term_list() if term.lower() in full_lower)
        has_grounded_evidence = bool(
            ctx_metrics and (ctx_metrics & text_metrics) and evidence_hits >= cfg.blog_min_evidence_hits
        )
        if has_grounded_evidence:
            score += cfg.blog_score_evidence_bonus
        else:
            score = min(score, cfg.blog_max_ungrounded_score)

        # Layer 1 editorial checks are structural floors only; reserve >88 for Layer 2 / human review.
        if is_editorial:
            score = min(score, cfg.blog_max_ungrounded_score)

        return max(0, min(100, score)), reasons

    @staticmethod
    def find_visual_structure_gaps(
        content: str,
        *,
        data_shape: list[str] | None = None,
        config: BlogQualityConfig | None = None,
    ) -> list[str]:
        """Advisory check for visual/editorial B2B blog structure using SSOT config markers."""
        cfg = config or BlogQualityConfig()
        text = content or ""
        lower = text.lower()
        shapes = {s.lower() for s in (data_shape or [])}
        text_only = shapes == {"text_only"}
        is_editorial = GuardrailService._is_editorial_shape(data_shape)
        has_mermaid = "```mermaid" in lower
        has_image_link = bool(re.search(r"!\[[^\]]*\]\(https?://[^)\s]+\)", text))
        gaps: list[str] = []

        if not text_only and not (has_mermaid or has_image_link):
            gaps.append("缺少 Mermaid 或已驗證圖片連結之視覺流程／架構圖")
        if is_editorial:
            if not any(m.lower() in lower for m in cfg.bluf_marker_list()):
                gaps.append("缺少開頭 BLUF／重點結論")
            if not any(m.lower() in lower for m in cfg.attribution_marker_list()):
                gaps.append("缺少撰稿署名或統計方法／資料來源說明")
            if not any(m.lower() in lower for m in cfg.takeaway_marker_list()):
                gaps.append("缺少 Key Takeaways／核心重點摘要")
            return gaps

        if not ("|" in text and ("---" in text or ":---" in text)):
            gaps.append("缺少 Markdown 可掃讀對照表格")
        if not (("as-is" in lower and "to-be" in lower) or "導入前後" in text):
            gaps.append("缺少 As-Is → To-Be 導入前後對照")
        if not text_only and "roi" not in lower and "回本" not in text and "投資報酬" not in text:
            gaps.append("缺少 ROI 試算公式／效益判斷標準")
        return gaps

    @classmethod
    def score_wbr_report(
        cls,
        report_text: str,
        *,
        context_text: str = "",
        config: WBRBenchmarkConfig | None = None,
    ) -> tuple[int, list[str]]:
        """Delegate WBR report scoring to report_guardrail."""
        return _score_wbr_report(report_text, context_text=context_text, config=config)

    @staticmethod
    def _extract_short_company_names(context_text: str) -> list[str]:
        return extract_short_company_names(context_text)

    @staticmethod
    def _has_latex(text: str) -> bool:
        return has_latex(text)

    @classmethod
    def score_daily_report(
        cls, report_text: str, *, context_text: str = "", config: DailyReportConfig | None = None
    ) -> tuple[int, list[str]]:
        """Delegate Daily Executive Summary scoring to report_guardrail."""
        return _score_daily_report(report_text, context_text=context_text, config=config)

    @classmethod
    def score_monthly_report(
        cls, report_text: str, *, context_text: str = "", config: MonthlyReportConfig | None = None
    ) -> tuple[int, list[str]]:
        """Delegate Monthly Executive MBR scoring to report_guardrail."""
        return _score_monthly_report(report_text, context_text=context_text, config=config)
