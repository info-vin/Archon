"""Executive report scoring helpers (WBR / Daily / Monthly) extracted from GuardrailService."""

import json
import re
from typing import Any

from ..config.logfire_config import get_logger
from ..schemas.wbr_settings import DailyReportConfig, MonthlyReportConfig, WBRBenchmarkConfig

logger = get_logger(__name__)

REPORT_FACT_JUDGE_SYSTEM_PROMPT = """你是一位嚴謹的企業報告事實查核員（Fact & Causality Auditor）。
請僅根據提供的「原始數據上下文 (Context)」審查「報告草稿 (Draft)」，嚴格檢查三項：
1. grounding（因果真實性，1-5 分）：報告中每個歸因是否都有 Context 數據直接支持？
   （例如：若 Context 顯示 contacted=0 且僅有 SalesBot 429，不得宣稱「429 導致人工外聯中斷」或編造未出現的因果。）
2. consistency（前後一致性，1-5 分）：內文敘述與表格中的數字、百分比、WoW 是否完全一致？
   （例如：內文寫「WoW 持平為 0%」但表格寫「N/A」，必須扣分。）
3. clarity（基準與可讀性，1-5 分）：預算／門檻單位（日 vs 週）、滯留公司清單是否交代清楚？

請僅輸出嚴格 JSON（不要加說明或 Markdown）：
{"grounding": 1到5整數, "consistency": 1到5整數, "clarity": 1到5整數, "weaknesses": ["具體繁體中文扣分原因"]}"""


def _parse_fact_judge_json(raw: str | None) -> tuple[int, list[str]] | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fence.group(1) if fence else text
    if not candidate.startswith("{"):
        brace = re.search(r"\{.*\}", candidate, re.DOTALL)
        if brace:
            candidate = brace.group(0)
    try:
        parsed: Any = json.loads(candidate)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    vals = [parsed.get(k) for k in ("grounding", "consistency", "clarity")]
    nums = [max(1.0, min(5.0, float(v))) for v in vals if isinstance(v, (int, float))]
    if len(nums) < 2:
        return None
    score = int(round((sum(nums) / (len(nums) * 5.0)) * 100))
    weaknesses = [str(w).strip() for w in (parsed.get("weaknesses") or []) if str(w).strip()]
    return max(0, min(100, score)), weaknesses


async def evaluate_fact_consistency_judge(
    report_text: str,
    context_text: str,
    *,
    label: str = "report_guardrail.fact_judge",
) -> tuple[int, list[str]] | None:
    """Layer 2 LLM factuality/consistency/causality judge (1-5 -> 0-100); returns None if unavailable."""
    if not (report_text or "").strip() or len((context_text or "").strip()) < 40:
        return None
    from ..config.model_ssot import SYSTEM_MODELS
    from .llm.gemini_client import generate_content_with_fallback

    user_prompt = (
        f"原始數據上下文 (Context):\n{context_text[:2800]}\n\n"
        f"報告草稿 (Draft):\n{report_text[:2400]}"
    )
    try:
        resp = await generate_content_with_fallback(
            model=SYSTEM_MODELS["DEFAULT_TEXT"],
            contents=f"{REPORT_FACT_JUDGE_SYSTEM_PROMPT}\n\n{user_prompt}",
            max_retries=2,
            context_label=label,
        )
        return _parse_fact_judge_json(resp.text if resp else None)
    except Exception as judge_err:
        logger.warning("ReportGuardrail: Layer 2 fact judge skipped (%s); keeping Layer 1 score.", judge_err)
        return None


def extract_short_company_names(context_text: str) -> list[str]:
    cleaned = re.sub(r"[*_`]+", "", context_text or "")
    return [
        short
        for name in re.findall(r"-\s*([^\s(]+(?:股份有限公司|有限公司|公司))", cleaned)
        if (short := re.sub(r"(?:股份有限公司|有限公司|公司)$", "", name))
    ]


def has_latex(text: str) -> bool:
    return bool(re.search(r"\$[^$\n]{1,80}\$|\\frac", text or ""))


def score_wbr_report(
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
    driver_cited = (not needs_driver) or any(label in text for label in cfg.driver_label_keywords())
    lead_names = extract_short_company_names(context_text)
    lead_cited = any(name in text for name in lead_names) or (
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


def score_daily_report(
    report_text: str,
    *,
    context_text: str = "",
    config: DailyReportConfig | None = None,
) -> tuple[int, list[str]]:
    """Score Daily Executive Summary (0-100) for >=85 actionable inputs, blockers, and hygiene."""
    cfg = config or DailyReportConfig()
    text = (report_text or "").strip()
    if len(text) < cfg.daily_min_report_length:
        return cfg.daily_score_stub, [f"日報篇幅過短（不足 {cfg.daily_min_report_length} 字）"]

    reasons: list[str] = []
    score = cfg.daily_score_base
    if len(text) > cfg.daily_max_report_length:
        score -= cfg.daily_score_penalty
        reasons.append(f"日報超過 {cfg.daily_max_report_length} 字上限（目前 {len(text)} 字）")

    lead_names = extract_short_company_names(context_text)
    action_ok = (not lead_names) or any(n in text for n in lead_names) or any(
        k in text for k in ("無待聯絡", "無活躍錯誤", "待簽核", "部落格")
    )
    if action_ok:
        score += cfg.daily_score_action_bonus
    else:
        reasons.append("未點名今日具體待聯絡企業或待簽核文章")

    if has_latex(text) or "未追蹤" in text:
        score -= cfg.daily_score_penalty
        reasons.append("含禁用 LaTeX 或『未追蹤』字樣")
    else:
        score += cfg.daily_score_hygiene_bonus

    if ("下一步" in text or "決策" in text) and ("論述" in text or "|" in text or "數據" in text):
        score += cfg.daily_score_pyramid_bonus
    else:
        reasons.append("缺少金字塔結構（下一步／決策 ＋ 論述／佐證數據）")
    return max(0, min(100, score)), reasons


def score_monthly_report(
    report_text: str,
    *,
    context_text: str = "",
    config: MonthlyReportConfig | None = None,
) -> tuple[int, list[str]]:
    """Score Monthly Executive MBR (0-100) for >=95 outcomes, steering follow-through, and zero jargon."""
    cfg = config or MonthlyReportConfig()
    text = (report_text or "").strip()
    if len(text) < cfg.monthly_min_report_length:
        return cfg.monthly_score_stub, [f"月報篇幅過短（不足 {cfg.monthly_min_report_length} 字）"]

    reasons: list[str] = []
    score = cfg.monthly_score_base
    if ("下一步" not in text and "決策" not in text) or "|" not in text:
        score -= cfg.monthly_score_penalty
        reasons.append("缺少『下一步決策』或 GFM 數據表")

    has_steering = "Management Steering Focus" in (context_text or "")
    if (not has_steering) or any(k in text for k in ("執行", "成績", "進度", "焦點", "達成")):
        score += cfg.monthly_score_steering_bonus
    else:
        reasons.append("未回應管理者戰略關注焦點（MANAGEMENT_STEERING_FOCUS）執行進度")

    if any(k in text for k in ("商機", "潛客", "成本", "轉換", "外聯")):
        score += cfg.monthly_score_outcome_bonus
    else:
        reasons.append("缺少商業成果指標（商機／單筆成本／轉換閉環）")

    jargon_hits = [j for j in cfg.forbidden_jargon_list() if j.lower() in text.lower()]
    if jargon_hits or has_latex(text) or "未追蹤" in text:
        score -= cfg.monthly_score_penalty
        if jargon_hits:
            reasons.append(f"含底層工程術語：{', '.join(jargon_hits)}")
        if has_latex(text) or "未追蹤" in text:
            reasons.append("含禁用 LaTeX 或『未追蹤』")
    else:
        score += cfg.monthly_score_clean_bonus
    return max(0, min(100, score)), reasons


async def run_two_layer_report_gate(
    *,
    content: str,
    context_text: str,
    l1_score_fn: Any,
    rewrite_fn: Any,
    min_score: int,
    max_rewrite_attempts: int,
    label: str,
    enable_fact_judge: bool = True,
    git_sha: str = "unknown",
) -> tuple[str, bool, dict[str, Any]]:
    """Execute Format (L1) -> Fact (L2) -> Targeted Repair+KeepBetter -> Audit payload."""
    from datetime import UTC, datetime

    async def _eval(text: str) -> tuple[int, list[str], bool]:
        l1_score, l1_reasons = l1_score_fn(text)
        if l1_score < min_score or not enable_fact_judge:
            return int(l1_score), list(l1_reasons), False
        l2 = await evaluate_fact_consistency_judge(text, context_text, label=f"{label}.fact_judge")
        if l2 is None:
            return int(l1_score), list(l1_reasons), False
        return int(l2[0]), list(l2[1]), True

    best_text = content
    initial_score, best_reasons, l2_used = await _eval(content)
    best_score = initial_score
    rewritten = False
    kept_rewrite = False

    if best_score < min_score and max_rewrite_attempts > 0 and len(context_text) > 80:
        rw = await rewrite_fn(best_text, best_score, best_reasons)
        if rw:
            rewritten = True
            rw_score, rw_reasons, rw_l2 = await _eval(rw)
            l2_used = l2_used or rw_l2
            if rw_score >= best_score:
                best_text, best_score, best_reasons, kept_rewrite = rw, rw_score, rw_reasons, True

    passed = best_score >= min_score
    if not passed:
        logger.warning(
            "ReportGuardrail: %s scored %s (< %s); held for review. Reasons: %s",
            label,
            best_score,
            min_score,
            "; ".join(best_reasons),
        )
    audit: dict[str, Any] = {
        "initial_score": initial_score,
        "final_score": best_score,
        "min_score": min_score,
        "passed": passed,
        "rewritten": rewritten,
        "kept_rewrite": kept_rewrite,
        "layer2_used": l2_used,
        "reasons": best_reasons,
        "git_sha": git_sha,
        "evaluated_at": datetime.now(UTC).isoformat(),
    }
    return best_text, passed, audit
