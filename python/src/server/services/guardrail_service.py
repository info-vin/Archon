import re
from typing import NamedTuple

from ..config.logfire_config import get_logger
from ..schemas.blog_quality_settings import BlogQualityConfig
from ..schemas.wbr_settings import WBRBenchmarkConfig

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
    ) -> list[str]:
        """Deterministic B2B quality check: red flags, ungrounded percentages, leaked labels, and length."""
        issues: list[str] = []
        flags = cls.find_red_flags(text, forbidden_terms)
        if flags:
            issues.append(f"禁用詞：{', '.join(flags)}")
        ctx_pcts = {re.sub(r"\s+", "", p) for p in re.findall(r"\d+(?:\.\d+)?\s*%", context_text or "")}
        text_pcts = [
            p for p in re.findall(r"\d+(?:\.\d+)?\s*%", text or "") if re.sub(r"\s+", "", p) not in ctx_pcts
        ]
        if text_pcts:
            issues.append(f"未經來源佐證之百分比：{', '.join(dict.fromkeys(text_pcts))}")
        leaked = [lbl for lbl in ("(Problem)", "(Agitation)", "(Solution)", "(CTA)") if lbl.lower() in (text or "").lower()]
        if leaked:
            issues.append(f"暴露寫作框架標籤：{', '.join(leaked)}")
        if max_chars is not None and len((text or "").strip()) > max_chars:
            issues.append(f"字數超過 {max_chars} 字上限（目前 {len((text or '').strip())} 字）")
        return issues

    @classmethod
    def score_b2b_article(
        cls,
        title: str,
        content: str,
        *,
        context_text: str = "",
        config: BlogQualityConfig | None = None,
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

        arch_hits = sum(1 for term in cfg.arch_term_list() if term.lower() in full_lower)
        if arch_hits >= cfg.blog_min_arch_hits:
            score += cfg.blog_score_arch_bonus
        elif arch_hits > 0:
            score += max(1, cfg.blog_score_arch_bonus // 3)
            reasons.append(f"技術架構邊界偏薄（僅命中 {arch_hits} 項工程名詞，需至少 {cfg.blog_min_arch_hits} 項）")
        else:
            reasons.append("缺少具體系統邊界或工程實作機制（如 API、冪等、DLQ、RAG、Schema）")

        neg_hits = sum(1 for term in cfg.negative_boundary_list() if term.lower() in full_lower)
        if neg_hits >= cfg.blog_min_negative_hits:
            score += cfg.blog_score_negative_bonus
        else:
            reasons.append("缺少『何時不該導入／維運代價』等負向邊界條件")

        issues = cls.find_b2b_quality_issues(full_text, context_text=context_text)
        if issues:
            score -= len(issues) * cfg.blog_score_violation_penalty
            reasons.extend(issues)
        else:
            score += cfg.blog_score_grounding_bonus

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

        return max(0, min(100, score)), reasons

    @classmethod
    def score_wbr_report(
        cls,
        report_text: str,
        *,
        context_text: str = "",
        config: WBRBenchmarkConfig | None = None,
    ) -> tuple[int, list[str]]:
        """Score an executive WBR report (0-100) for >=95 completeness, root-cause depth, and zero vague slop."""
        cfg = config or WBRBenchmarkConfig()
        text = (report_text or "").strip()
        if len(text) < cfg.wbr_min_report_length:
            return cfg.wbr_score_stub, [
                f"週報篇幅過短（不足 {cfg.wbr_min_report_length} 字，目前 {len(text)} 字）"
            ]

        reasons: list[str] = []
        score = cfg.wbr_score_base
        if "下一步" not in text and "決策" not in text:
            score -= cfg.wbr_score_penalty
            reasons.append("缺少『下一步行動／決策』段落")

        has_table = "|" in text and ("---" in text or ":---" in text)
        has_cols = all(col in text for col in ("實際值", "標準值", "WoW", "狀態"))
        if has_table and has_cols:
            score += cfg.wbr_score_table_bonus
        else:
            reasons.append("佐證數據表缺少完整欄位（需含 實際值 | 標準值 | WoW | 狀態）")

        needs_driver = "Top Cost Drivers:" in (context_text or "")
        driver_cited = (not needs_driver) or any(
            label in text for label in cfg.driver_label_keywords()
        )
        lead_names = [
            re.sub(r"(?:股份有限公司|有限公司|公司)$", "", name)
            for name in re.findall(r"-\s*([^\s(]+(?:股份有限公司|有限公司|公司))", context_text or "")
        ]
        lead_cited = any(name and name in text for name in lead_names) or (
            "Active Qualified Leads Pool" not in (context_text or "")
        )
        if driver_cited and lead_cited:
            score += cfg.wbr_score_root_cause_bonus
        else:
            if not driver_cited:
                reasons.append("未點名具體 API 耗能來源（如 Top Cost Drivers 中的具體模組）")
            if not lead_cited:
                reasons.append("未點名具體待推進或滯留企業名稱")

        vague_hits = [term for term in cfg.forbidden_vague_list() if term in text]
        if vague_hits:
            score -= len(vague_hits) * cfg.wbr_score_penalty
            reasons.append(f"含高管報表禁用空泛詞或未追蹤欄：{', '.join(vague_hits)}")
        else:
            score += cfg.wbr_score_action_bonus

        return max(0, min(100, score)), reasons
