"""SSOT configuration and variance-formatting helpers for Amazon-style WBR weekly reports."""

from pydantic import BaseModel, Field


class WBRBenchmarkConfig(BaseModel):
    """Configurable operational standards for Weekly Business Review (WBR) variance gating."""

    wbr_min_weekly_contacted: int = Field(default=1, alias="WBR_MIN_WEEKLY_CONTACTED")
    wbr_min_contacted_rate_pct: float = Field(default=10.0, alias="WBR_MIN_CONTACTED_RATE_PCT")
    wbr_max_stalled_days: int = Field(default=7, alias="WBR_MAX_STALLED_DAYS")
    wbr_max_task_failure_rate_pct: float = Field(default=5.0, alias="WBR_MAX_TASK_FAILURE_RATE_PCT")
    wbr_token_page_size: int = Field(default=1000, alias="WBR_TOKEN_PAGE_SIZE")
    wbr_stalled_top_limit: int = Field(default=3, alias="WBR_STALLED_TOP_LIMIT")
    wbr_lookback_days: int = Field(default=7, alias="WBR_LOOKBACK_DAYS")
    wbr_wow_warn_pct: float = Field(default=20.0, alias="WBR_WOW_WARN_PCT")
    wbr_min_send_score: int = Field(default=95, alias="WBR_MIN_SEND_SCORE")
    wbr_max_rewrite_attempts: int = Field(default=1, alias="WBR_MAX_REWRITE_ATTEMPTS")
    wbr_top_cost_drivers_limit: int = Field(default=2, alias="WBR_TOP_COST_DRIVERS_LIMIT")
    wbr_min_qualified_target: int = Field(default=2, alias="WBR_MIN_QUALIFIED_TARGET")
    wbr_min_report_length: int = Field(default=250, alias="WBR_MIN_REPORT_LENGTH")
    wbr_score_stub: int = Field(default=30, alias="WBR_SCORE_STUB")
    wbr_score_base: int = Field(default=60, alias="WBR_SCORE_BASE")
    wbr_score_table_bonus: int = Field(default=15, alias="WBR_SCORE_TABLE_BONUS")
    wbr_score_root_cause_bonus: int = Field(default=15, alias="WBR_SCORE_ROOT_CAUSE_BONUS")
    wbr_score_action_bonus: int = Field(default=10, alias="WBR_SCORE_ACTION_BONUS")
    wbr_score_penalty: int = Field(default=15, alias="WBR_SCORE_PENALTY")
    wbr_forbidden_vague_terms: str = Field(
        default="未追蹤,重分配系統,團隊未落實",
        alias="WBR_FORBIDDEN_VAGUE_TERMS",
    )
    wbr_cost_driver_labels: str = Field(
        default=(
            "lead_evaluator_ALICE_LEAD_DECISION=Alice 104 職缺初篩決策,"
            "lead_evaluator_ALICE_INFER_NEED=Alice 企業痛點推論,"
            "lead_evaluator_ALICE_HYDE_BASELINE=Alice 檢索基準生成,"
            "agentic_workflow=深度背調多 Agent 任務,"
            "supervisor_routing_decision=Charlie 任務路由決策,"
            "Voice_Brief_Script=語音快報腳本生成,"
            "Librarian_TTS=語音快報語音合成,"
            "sales_pitch_generation=一頁式提案生成,"
            "blog_generation=Bob 部落格文章生成,"
            "llm_client_call=通用 LLM 呼叫"
        ),
        alias="WBR_COST_DRIVER_LABELS",
    )

    def forbidden_vague_list(self) -> list[str]:
        """Split comma-separated vague/untracked terms forbidden in executive WBR reports."""
        return [t.strip() for t in (self.wbr_forbidden_vague_terms or "").split(",") if t.strip()]

    def cost_driver_label_map(self) -> dict[str, str]:
        """Parse SSOT mapping from internal context_type keys to executive Chinese business labels."""
        mapping: dict[str, str] = {}
        for pair in (self.wbr_cost_driver_labels or "").split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                if k.strip() and v.strip():
                    mapping[k.strip()] = v.strip()
        return mapping

    def resolve_driver_label(self, raw_ctx: str) -> str:
        """Translate internal context_type into readable business terminology."""
        return self.cost_driver_label_map().get(raw_ctx, raw_ctx)

    def driver_label_keywords(self) -> list[str]:
        """Return business driver labels for WBR root-cause verification."""
        return list(self.cost_driver_label_map().values())

    @staticmethod
    def format_wow_delta(current: float, previous: float) -> str:
        """Format Week-over-Week percentage change without division-by-zero."""
        if previous <= 0:
            return "WoW N/A (上週基線為 0)"
        delta_pct = ((current - previous) / previous) * 100.0
        sign = "+" if delta_pct > 0 else ""
        return f"WoW {sign}{delta_pct:.1f}%"

    @staticmethod
    def format_upper_bound_status(actual: float, limit: float, unit: str = "") -> str:
        """Evaluate metrics where lower is better (e.g., cost, failure rate)."""
        if actual > limit:
            ratio = (actual / limit) if limit > 0 else 0.0
            suffix = f" ({ratio:.2f}x 標準)" if limit > 0 else ""
            return f"[🔴 紅燈超標: 實際 {actual:.4g}{unit} > 標準 {limit:.4g}{unit}{suffix}]"
        return f"[🟢 達標: 實際 {actual:.4g}{unit} <= 標準 {limit:.4g}{unit}]"

    @staticmethod
    def format_lower_bound_status(actual: float, target: float, unit: str = "") -> str:
        """Evaluate metrics where higher is better (e.g., weekly contacted leads)."""
        if actual < target:
            return f"[🔴 紅燈未達標: 實際 {actual:.4g}{unit} < 標準 {target:.4g}{unit}]"
        return f"[🟢 達標: 實際 {actual:.4g}{unit} >= 標準 {target:.4g}{unit}]"

    @classmethod
    def compute_rate_pct(cls, numerator: int, denominator: int) -> float:
        """Compute safe percentage rate (0.0 when denominator <= 0)."""
        if denominator <= 0:
            return 0.0
        return (numerator / denominator) * 100.0

    def is_wow_regression(self, current: float, previous: float) -> bool:
        """Return True when current metric increased beyond wbr_wow_warn_pct threshold."""
        if previous <= 0:
            return False
        return ((current - previous) / previous) * 100.0 > self.wbr_wow_warn_pct


class DailyReportConfig(BaseModel):
    """Configurable standards for Daily Executive Summary (>= 85 gate)."""

    daily_min_send_score: int = Field(default=85, alias="DAILY_MIN_SEND_SCORE")
    daily_min_report_length: int = Field(default=120, alias="DAILY_MIN_REPORT_LENGTH")
    daily_max_report_length: int = Field(default=600, alias="DAILY_MAX_REPORT_LENGTH")
    daily_max_rewrite_attempts: int = Field(default=1, alias="DAILY_MAX_REWRITE_ATTEMPTS")
    daily_score_stub: int = Field(default=30, alias="DAILY_SCORE_STUB")
    daily_score_base: int = Field(default=50, alias="DAILY_SCORE_BASE")
    daily_score_action_bonus: int = Field(default=25, alias="DAILY_SCORE_ACTION_BONUS")
    daily_score_hygiene_bonus: int = Field(default=15, alias="DAILY_SCORE_HYGIENE_BONUS")
    daily_score_pyramid_bonus: int = Field(default=10, alias="DAILY_SCORE_PYRAMID_BONUS")
    daily_score_penalty: int = Field(default=15, alias="DAILY_SCORE_PENALTY")


class MonthlyReportConfig(BaseModel):
    """Configurable standards for Monthly Executive MBR (>= 95 gate, zero engineering jargon)."""

    monthly_min_send_score: int = Field(default=95, alias="MONTHLY_MIN_SEND_SCORE")
    monthly_min_report_length: int = Field(default=250, alias="MONTHLY_MIN_REPORT_LENGTH")
    monthly_max_rewrite_attempts: int = Field(default=1, alias="MONTHLY_MAX_REWRITE_ATTEMPTS")
    monthly_score_stub: int = Field(default=30, alias="MONTHLY_SCORE_STUB")
    monthly_score_base: int = Field(default=50, alias="MONTHLY_SCORE_BASE")
    monthly_score_steering_bonus: int = Field(default=20, alias="MONTHLY_SCORE_STEERING_BONUS")
    monthly_score_outcome_bonus: int = Field(default=15, alias="MONTHLY_SCORE_OUTCOME_BONUS")
    monthly_score_clean_bonus: int = Field(default=15, alias="MONTHLY_SCORE_CLEAN_BONUS")
    monthly_score_penalty: int = Field(default=15, alias="MONTHLY_SCORE_PENALTY")
    monthly_forbidden_jargon: str = Field(
        default="WAF,Auto-Repair,lead_evaluator,token_usage,playwright,apscheduler,uvicorn,supabase",
        alias="MONTHLY_FORBIDDEN_JARGON",
    )

    def forbidden_jargon_list(self) -> list[str]:
        """Return engineering jargon terms banned from executive monthly reports."""
        return [t.strip() for t in (self.monthly_forbidden_jargon or "").split(",") if t.strip()]
