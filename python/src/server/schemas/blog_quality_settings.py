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
    blog_min_arch_hits: int = Field(default=2, alias="BLOG_MIN_ARCH_HITS")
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
            "API,Webhook,中介層,事件驅動,EDA,冪等,idempotency,DLQ,死信,"
            "RAG,向量,Schema,SSOT,單一事實,降級,Fallback,重試,Queue,佇列,權限,稽核,Cache,快取"
        ),
        alias="BLOG_ARCH_TERMS",
    )
    blog_negative_boundary_terms: str = Field(
        default="不該,不適合,不建議,不需要,代價,限制,先別,切勿,不要急著,不應",
        alias="BLOG_NEGATIVE_BOUNDARY_TERMS",
    )
    blog_evidence_terms: str = Field(
        default="實測,案例,專案,經驗,上線,紀錄,來源,數據",
        alias="BLOG_EVIDENCE_TERMS",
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
