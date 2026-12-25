"""SSOT configuration for B2B blog quality scoring and approval gating."""

from pydantic import BaseModel, Field


class BlogQualityConfig(BaseModel):
    """Configurable thresholds, weights, and signal vocabularies for B2B blog quality gates."""

    blog_min_send_score: int = Field(default=85, alias="BLOG_MIN_SEND_SCORE")
    blog_max_ungrounded_score: int = Field(default=88, alias="BLOG_MAX_UNGROUNDED_SCORE")
    blog_stub_min_length: int = Field(default=100, alias="BLOG_STUB_MIN_LENGTH")
    blog_min_length: int = Field(default=550, alias="BLOG_MIN_LENGTH")
    blog_max_rewrite_attempts: int = Field(default=1, alias="BLOG_MAX_REWRITE_ATTEMPTS")
    blog_focus_lead_limit: int = Field(default=1, alias="BLOG_FOCUS_LEAD_LIMIT")
    blog_candidate_fallback_limit: int = Field(default=3, alias="BLOG_CANDIDATE_FALLBACK_LIMIT")
    blog_enable_search_grounding: bool = Field(default=True, alias="BLOG_ENABLE_SEARCH_GROUNDING")
    blog_min_arch_hits: int = Field(default=2, alias="BLOG_MIN_ARCH_HITS")
    blog_min_editorial_hits: int = Field(default=3, alias="BLOG_MIN_EDITORIAL_HITS")
    blog_min_negative_hits: int = Field(default=1, alias="BLOG_MIN_NEGATIVE_HITS")
    blog_min_evidence_hits: int = Field(default=2, alias="BLOG_MIN_EVIDENCE_HITS")
    blog_score_stub: int = Field(default=30, alias="BLOG_SCORE_STUB")
    blog_score_short_base: int = Field(default=35, alias="BLOG_SCORE_SHORT_BASE")
    blog_score_short_scale: int = Field(default=15, alias="BLOG_SCORE_SHORT_SCALE")
    blog_score_base: int = Field(default=50, alias="BLOG_SCORE_BASE")
    blog_score_arch_bonus: int = Field(default=15, alias="BLOG_SCORE_ARCH_BONUS")
    blog_score_negative_bonus: int = Field(default=15, alias="BLOG_SCORE_NEGATIVE_BONUS")
    blog_score_grounding_bonus: int = Field(default=8, alias="BLOG_SCORE_GROUNDING_BONUS")
    blog_score_evidence_bonus: int = Field(default=12, alias="BLOG_SCORE_EVIDENCE_BONUS")
    blog_score_violation_penalty: int = Field(default=15, alias="BLOG_SCORE_VIOLATION_PENALTY")
    blog_metric_pattern: str = Field(
        default=r"\d+(?:\.\d+)?\s*(?:%|倍|次|小時|分鐘|天|萬|ms|s)",
        alias="BLOG_METRIC_PATTERN",
    )
    blog_arch_terms: str = Field(
        default=(
            "不汰換,權限隔離,稽核軌跡,人工覆核,異常攔截,只讀,漸進導入,PoC,"
            "API 閘道,中介層,Webhook,事件驅動,冪等,DLQ,RAG,Schema,SSOT,單一事實,降級,Fallback,佇列,稽核,快取"
        ),
        alias="BLOG_ARCH_TERMS",
    )
    blog_enable_eeat_judge: bool = Field(default=True, alias="BLOG_ENABLE_EEAT_JUDGE")
    blog_eeat_weight_expertise: float = Field(default=0.30, alias="BLOG_EEAT_WEIGHT_EXPERTISE")
    blog_eeat_weight_trust: float = Field(default=0.25, alias="BLOG_EEAT_WEIGHT_TRUST")
    blog_eeat_weight_experience: float = Field(default=0.20, alias="BLOG_EEAT_WEIGHT_EXPERIENCE")
    blog_eeat_weight_actionability: float = Field(default=0.15, alias="BLOG_EEAT_WEIGHT_ACTIONABILITY")
    blog_eeat_weight_authority: float = Field(default=0.10, alias="BLOG_EEAT_WEIGHT_AUTHORITY")
    blog_template_leak_terms: str = Field(
        default="負面邊界條件,注意負面邊界,負面邊界：,(Problem),(Agitation),(Solution),(CTA)",
        alias="BLOG_TEMPLATE_LEAK_TERMS",
    )
    blog_negative_boundary_terms: str = Field(
        default="不該,不適合,不建議,不需要,代價,限制,先別,切勿,不要急著,不應",
        alias="BLOG_NEGATIVE_BOUNDARY_TERMS",
    )
    blog_evidence_terms: str = Field(
        default="實測,案例,上線,紀錄,數據",
        alias="BLOG_EVIDENCE_TERMS",
    )
    blog_bluf_markers: str = Field(
        default="重點結論,BLUF,核心結論",
        alias="BLOG_BLUF_MARKERS",
    )
    blog_takeaway_markers: str = Field(
        default="Key Takeaways,核心重點摘要,重點摘要",
        alias="BLOG_TAKEAWAY_MARKERS",
    )
    blog_attribution_markers: str = Field(
        default="撰稿,數據查核,統計方法,資料來源",
        alias="BLOG_ATTRIBUTION_MARKERS",
    )

    @staticmethod
    def split_terms(raw_terms: str) -> list[str]:
        """Split comma-separated configurable vocabulary into normalized non-empty terms."""
        return [term.strip() for term in (raw_terms or "").split(",") if term.strip()]

    def arch_term_list(self) -> list[str]:
        return self.split_terms(self.blog_arch_terms)

    def negative_boundary_list(self) -> list[str]:
        return self.split_terms(self.blog_negative_boundary_terms)

    def evidence_term_list(self) -> list[str]:
        return self.split_terms(self.blog_evidence_terms)

    def template_leak_list(self) -> list[str]:
        return self.split_terms(self.blog_template_leak_terms)

    def bluf_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_bluf_markers)

    def takeaway_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_takeaway_markers)

    def attribution_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_attribution_markers)

    def compute_eeat_score(self, scores: dict[str, object]) -> int:
        """Compute weighted 0-100 E-E-A-T score from 1-5 dimension ratings."""
        weights = (
            ("expertise", self.blog_eeat_weight_expertise),
            ("trust", self.blog_eeat_weight_trust),
            ("experience", self.blog_eeat_weight_experience),
            ("actionability", self.blog_eeat_weight_actionability),
            ("authority", self.blog_eeat_weight_authority),
        )
        total_w = sum(w for _, w in weights) or 1.0
        weighted = 0.0
        for key, weight in weights:
            raw = scores.get(key, 3)
            val = float(raw) if isinstance(raw, int | float | str) else 3.0
            clamped = max(1.0, min(5.0, val))
            weighted += (clamped / 5.0) * 100.0 * weight
        return max(0, min(100, round(weighted / total_w)))


EEAT_JUDGE_SYSTEM_PROMPT = (
    "You are a strict Taiwan B2B Marketing & E-E-A-T Editor. Score 1-5 (5=best, NO verbosity bias) on: "
    "expertise (real business bottleneck depth), trust (honest adoption trade-offs, no hard sell), "
    "experience (grounded in target company context; max 3 if lacking concrete metrics or real case evidence), "
    "actionability (plain executive ROI, NO backend jargon), "
    "authority (faithful to context without fabricating stats; max 3 if no verifiable proof/numbers in context). "
    'Return JSON only: {"expertise":1-5,"trust":1-5,"experience":1-5,"actionability":1-5,"authority":1-5,"weaknesses":["..."]}'
)


def extract_lead_rag_query_and_website(task_desc: str) -> tuple[str, str]:
    """Extract factual entity/pain-point lines for RAG and optional website URL, stripping prompt boilerplate."""
    fact_lines: list[str] = []
    website_url = ""
    for raw_line in (task_desc or "").splitlines():
        line = raw_line.strip()
        if line.startswith("- **") or line.startswith(("職缺:", "痛點需求:", "官網/連結:")):
            fact_lines.append(line)
        if line.startswith("官網/連結:") and not website_url:
            candidate = line.split(":", 1)[1].strip()
            if candidate.startswith("http"):
                website_url = candidate
    return ("\n".join(fact_lines)[:300] if fact_lines else (task_desc or "")[:300]), website_url
