"""Executive report scoring helpers (WBR / Daily / Monthly) extracted from GuardrailService."""

import re

from ..schemas.wbr_settings import DailyReportConfig, MonthlyReportConfig, WBRBenchmarkConfig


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
