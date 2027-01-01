"""Executive report scoring helpers (WBR / Daily / Monthly) extracted from GuardrailService."""

import json
import re
import uuid
from typing import Any

from ..config.logfire_config import get_logger
from ..schemas.wbr_settings import DailyReportConfig, MonthlyReportConfig, WBRBenchmarkConfig
from .report_facts import (
    check_deterministic_fact_contradictions,
    extract_short_company_names,
    report_mentions_listed_company,
)

logger = get_logger(__name__)

__all__ = [
    "REPORT_FACT_JUDGE_SYSTEM_PROMPT", "build_quality_audit_payload",
    "enforce_daily_report_gate", "enforce_map_reduce_report_gate",
    "evaluate_fact_consistency_judge", "extract_short_company_names",
    "has_latex", "rewrite_summary_once", "run_two_layer_report_gate",
    "score_daily_report", "score_monthly_report", "score_wbr_report",
]

REPORT_FACT_JUDGE_SYSTEM_PROMPT = """你是一位嚴謹的企業報告事實查核員（Fact & Causality Auditor）。
請僅根據提供的「原始數據上下文 (Context)」審查「報告草稿 (Draft)」，嚴格檢查三項：
1. grounding（因果真實性與時序證據，1-5 分）：報告中每個歸因是否都有 Context 數據直接支持？
   - 檢查時間順序：企業若已於錯誤／限流（如 403/429/WAF）發生前入庫，或事件後仍持續入庫，絕不可宣稱該異常阻斷企業入庫或使採集停擺。
   - 檢查單次事件與跨領域跳躍：單次錯誤日誌無請求頻率數據，不得斷言「請求過頻」；亦不得將爬蟲／HTTP 異常硬推論為外聯數變動或成本下降。
   - 必須區分「已觀察事實」與「待驗證假設」，未證實推論未標示為假設必須重扣。
2. consistency（前後與口徑一致性，1-5 分）：內文與表格的數字、單位（筆數 vs 不重複公司家數）、全量庫存 vs Top 5 樣本、本期新增名單 contacted 狀態 vs 全部外聯活動、百分比／WoW 是否完全一致？
3. clarity（基準、缺資料誠實度與可讀性，1-5 分）：預算／門檻單位（日 vs 週 vs 30日）、缺失數據是否誠實標示「未知」而非捏造，企業名稱是否與名單一致？

請僅輸出嚴格 JSON（不要加說明或 Markdown）：
{"grounding": 1到5整數, "consistency": 1到5整數, "clarity": 1到5整數, "weaknesses": ["具體繁體中文扣分原因"]}"""


def _parse_fact_judge_json(raw: str | None) -> tuple[int, list[str]] | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fence.group(1) if fence else text
    if not candidate.startswith("{"):
        if brace := re.search(r"\{.*\}", candidate, re.DOTALL):
            candidate = brace.group(0)
    try:
        parsed: Any = json.loads(candidate)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    nums = [max(1.0, min(5.0, float(v))) for k in ("grounding", "consistency", "clarity") if isinstance(v := parsed.get(k), (int, float))]
    if len(nums) < 2:
        return None
    score = int(round((sum(nums) / (len(nums) * 5.0)) * 100))
    weaknesses = [str(w).strip() for w in (parsed.get("weaknesses") or []) if str(w).strip()]
    return max(0, min(100, score)), weaknesses


async def _log_guardrail_llm_usage(
    resp: Any, *, requested_model: str, context_type: str, run_id: str | None = None, failed: bool = False
) -> None:
    """Record a single real guardrail LLM call (judge or rewrite) or mark active usage unconfirmed."""
    from .token_usage_service import TokenUsageService, mark_active_usage_unconfirmed

    if failed or resp is None:
        mark_active_usage_unconfirmed(f"{context_type}_failed")
        return
    usage = getattr(resp, "usage_metadata", None)
    in_tok = getattr(usage, "prompt_token_count", None) if usage is not None else None
    out_tok = getattr(usage, "candidates_token_count", None) if usage is not None else None
    if not isinstance(in_tok, int) or isinstance(in_tok, bool) or not isinstance(out_tok, int) or isinstance(out_tok, bool):
        mark_active_usage_unconfirmed(f"{context_type}_missing_usage_receipt")
        return
    mv = getattr(resp, "model_version", None)
    actual_model = mv.strip() if isinstance(mv, str) and mv.strip() else requested_model.split("/")[-1]
    await TokenUsageService.log_usage(
        request_id=f"{context_type}-{uuid.uuid4().hex[:8]}", model=actual_model, provider="google",
        input_tokens=in_tok, output_tokens=out_tok, context_type=context_type, run_id=run_id,
    )


def _stage_context_type(label: str, stage: str) -> str:
    lower = (label or "").lower()
    for period in ("daily", "weekly", "monthly"):
        if period in lower:
            return f"report_{period}_{stage}"
    return f"report_{stage}"


async def evaluate_fact_consistency_judge(
    report_text: str, context_text: str, *, label: str = "report_guardrail.fact_judge", run_id: str | None = None
) -> tuple[int, list[str]] | None:
    """Layer 2 LLM factuality/consistency/causality judge (1-5 -> 0-100); returns None if unavailable."""
    if not (report_text or "").strip() or len((context_text or "").strip()) < 40:
        return None
    from ..config.model_ssot import SYSTEM_MODELS
    from .llm.gemini_client import generate_content_with_fallback

    model_name = SYSTEM_MODELS["DEFAULT_TEXT"]
    ctx_type = _stage_context_type(label, "fact_judge")
    user_prompt = f"原始數據上下文 (Context):\n{context_text[:3600]}\n\n報告草稿 (Draft):\n{report_text[:2400]}"
    try:
        resp = await generate_content_with_fallback(
            model=model_name, contents=f"{REPORT_FACT_JUDGE_SYSTEM_PROMPT}\n\n{user_prompt}",
            max_retries=2, context_label=label,
        )
        await _log_guardrail_llm_usage(resp, requested_model=model_name, context_type=ctx_type, run_id=run_id)
        return _parse_fact_judge_json(resp.text if resp else None)
    except Exception as judge_err:
        await _log_guardrail_llm_usage(None, requested_model=model_name, context_type=ctx_type, run_id=run_id, failed=True)
        logger.warning("ReportGuardrail: Layer 2 fact judge skipped (%s); keeping Layer 1 score.", judge_err)
        return None


def has_latex(text: str) -> bool:
    # Two prices on one table row must not form a pair of math delimiters.
    text = re.sub(r"\$(?=\d[\d,]*(?:\.\d+)?[ \t]*USD(?![A-Za-z$]))", "", text or "", flags=re.IGNORECASE)
    return bool(re.search(r"\$[^$\n]{1,80}\$|\\frac", text))


def _apply_deterministic_contradictions(
    score: int, reasons: list[str], report_text: str, context_text: str, min_send_score: int, penalty: int
) -> tuple[int, list[str]]:
    contradictions = check_deterministic_fact_contradictions(report_text, context_text)
    if not contradictions:
        return max(0, min(100, score)), reasons
    reasons.extend(contradictions)
    return max(0, min(100, min(score - len(contradictions) * penalty, max(0, min_send_score - 15)))), reasons


def score_wbr_report(
    report_text: str, *, context_text: str = "", config: WBRBenchmarkConfig | None = None
) -> tuple[int, list[str]]:
    """Score an executive WBR report (0-100) for >=95 completeness, root-cause depth, and zero vague slop."""
    cfg = config or WBRBenchmarkConfig()
    text = (report_text or "").strip()
    if len(text) < cfg.wbr_min_report_length:
        return cfg.wbr_score_stub, [f"週報篇幅過短（不足 {cfg.wbr_min_report_length} 字，目前 {len(text)} 字）"]
    reasons: list[str] = []
    score = cfg.wbr_score_base
    if "下一步" not in text and "決策" not in text:
        score -= cfg.wbr_score_penalty
        reasons.append("缺少『下一步行動／決策』段落")
    if "|" in text and ("---" in text or ":---" in text) and all(col in text for col in ("實際值", "標準值", "WoW", "狀態")):
        score += cfg.wbr_score_table_bonus
    else:
        reasons.append("佐證數據表缺少完整欄位（需含 實際值 | 標準值 | WoW | 狀態）")

    needs_driver = "Top Cost Drivers:" in (context_text or "")
    driver_cited = (not needs_driver) or any(label in text for label in cfg.driver_label_keywords())
    lead_cited = ("Active Qualified Leads Pool" not in (context_text or "")) or report_mentions_listed_company(text, context_text)
    if driver_cited and lead_cited:
        score += cfg.wbr_score_root_cause_bonus
    else:
        if not driver_cited:
            reasons.append("未點名具體 API 耗能來源（如 Top Cost Drivers 中的具體模組）")
        if not lead_cited:
            reasons.append("未點名具體待推進或滯留企業名稱")

    if vague_hits := [term for term in cfg.forbidden_vague_list() if term in text]:
        score -= len(vague_hits) * cfg.wbr_score_penalty
        reasons.append(f"含高管報表禁用空泛詞或未追蹤欄：{', '.join(vague_hits)}")
    else:
        score += cfg.wbr_score_action_bonus
    return _apply_deterministic_contradictions(score, reasons, text, context_text, cfg.wbr_min_send_score, cfg.wbr_score_penalty)


def score_daily_report(
    report_text: str, *, context_text: str = "", config: DailyReportConfig | None = None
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
    if (not lead_names) or report_mentions_listed_company(text, context_text) or any(k in text for k in ("無待聯絡", "無活躍錯誤", "待簽核", "部落格")):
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
    return _apply_deterministic_contradictions(score, reasons, text, context_text, cfg.daily_min_send_score, cfg.daily_score_penalty)


def score_monthly_report(
    report_text: str, *, context_text: str = "", config: MonthlyReportConfig | None = None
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
    if ("Management Steering Focus" not in (context_text or "")) or any(k in text for k in ("執行", "成績", "進度", "焦點", "達成")):
        score += cfg.monthly_score_steering_bonus
    else:
        reasons.append("未回應管理者戰略關注焦點（MANAGEMENT_STEERING_FOCUS）執行進度")
    if any(k in text for k in ("商機", "潛客", "成本", "轉換", "外聯")):
        score += cfg.monthly_score_outcome_bonus
    else:
        reasons.append("缺少商業成果指標（商機／單筆成本／轉換閉環）")
    jargon_hits = [j for j in cfg.forbidden_jargon_list() if j.lower() in text.lower()]
    latex = has_latex(text)
    if jargon_hits or latex or "未追蹤" in text:
        score -= cfg.monthly_score_penalty
        if jargon_hits:
            reasons.append(f"含底層工程術語：{', '.join(jargon_hits)}")
        if latex:
            reasons.append("含禁用 LaTeX")
        if "未追蹤" in text:
            reasons.append("含『未追蹤』")
    else:
        score += cfg.monthly_score_clean_bonus
    return _apply_deterministic_contradictions(score, reasons, text, context_text, cfg.monthly_min_send_score, cfg.monthly_score_penalty)


def build_quality_audit_payload(
    *, initial_score: int, final_score: int, min_score: int, passed: bool,
    rewritten: bool, kept_rewrite: bool, layer2_used: bool, reasons: list[str],
    git_sha: str | None = None, selected_layer2_used: bool | None = None,
) -> dict[str, Any]:
    """SSOT schema for quality_audit JSON persisted in archon_tasks.metadata and blog_posts.generation_metadata."""
    from datetime import UTC, datetime

    from ..core.health import get_build_sha

    payload: dict[str, Any] = {
        "initial_score": initial_score, "final_score": final_score, "min_score": min_score,
        "passed": passed, "rewritten": rewritten, "kept_rewrite": kept_rewrite,
        "layer2_used": layer2_used, "reasons": list(reasons),
        "git_sha": git_sha or get_build_sha(), "evaluated_at": datetime.now(UTC).isoformat(),
    }
    if selected_layer2_used is not None:
        payload["selected_layer2_used"] = selected_layer2_used
    return payload


async def run_two_layer_report_gate(
    *, content: str, context_text: str, l1_score_fn: Any, rewrite_fn: Any,
    min_score: int, max_rewrite_attempts: int, label: str,
    enable_fact_judge: bool = True, git_sha: str = "unknown", run_id: str | None = None,
) -> tuple[str, bool, dict[str, Any]]:
    """Execute Format+Facts (L1) -> Fact Judge (L2) -> Targeted Repair+KeepBetter -> Audit payload."""

    async def _eval(text: str) -> tuple[int, list[str], bool]:
        l1_score, l1_reasons = l1_score_fn(text)
        if l1_score < min_score or not enable_fact_judge:
            return int(l1_score), list(l1_reasons), False
        l2 = await evaluate_fact_consistency_judge(text, context_text, label=f"{label}.fact_judge", run_id=run_id)
        if l2 is None:
            return int(l1_score), list(l1_reasons), False
        return min(int(l1_score), int(l2[0])), list(dict.fromkeys([*l1_reasons, *l2[1]])), True

    best_text = content
    initial_score, best_reasons, best_l2_used = await _eval(content)
    best_score, any_l2_used, rewritten, kept_rewrite = initial_score, best_l2_used, False, False

    if best_score < min_score and max_rewrite_attempts > 0 and (context_text or "").strip():
        for _ in range(max_rewrite_attempts):
            if best_score >= min_score or not (rw := await rewrite_fn(best_text, best_score, best_reasons)):
                break
            rewritten = True
            rw_score, rw_reasons, rw_l2 = await _eval(rw)
            any_l2_used = any_l2_used or rw_l2
            if rw_score >= best_score:
                best_text, best_score, best_reasons, best_l2_used, kept_rewrite = rw, rw_score, rw_reasons, rw_l2, True

    passed = best_score >= min_score
    if not passed:
        logger.warning("ReportGuardrail: %s scored %s (< %s); held for review. Reasons: %s", label, best_score, min_score, "; ".join(best_reasons))
    audit = build_quality_audit_payload(
        initial_score=initial_score, final_score=best_score, min_score=min_score, passed=passed,
        rewritten=rewritten, kept_rewrite=kept_rewrite, layer2_used=any_l2_used,
        selected_layer2_used=best_l2_used, reasons=best_reasons, git_sha=git_sha,
    )
    return best_text, passed, audit


async def rewrite_summary_once(
    *, sys_prompt_key: str, context_text: str, draft: str, min_score: int, score: int, reasons: list[str], label: str,
    run_id: str | None = None,
) -> str | None:
    """Perform a single targeted Gemini rewrite when a summary misses its quality gate."""
    from ..config.model_ssot import SYSTEM_MODELS

    model_name, ctx_type = SYSTEM_MODELS["DEFAULT_TEXT"], _stage_context_type(label, "rewrite")
    try:
        from google import genai
        from google.genai import types

        from .llm.gemini_client import generate_content_with_fallback
        from .prompt_service import prompt_service

        sys_p = prompt_service.get_prompt(sys_prompt_key)
        rewrite_prompt = (
            f"原始數據上下文：\n{context_text}\n\n初稿報告：\n{draft}\n\n"
            f"[品質門禁退回（目前 {score}/{min_score} 分）— 請一次改寫補齊以下缺口；"
            f"嚴守事實證據、區分筆數與家數／樣本與全量、區分觀察與待驗證假設，缺數據明示「未知」且嚴禁「未追蹤」]：\n" + "; ".join(reasons)
        )
        rw_resp = await generate_content_with_fallback(
            model=model_name, contents=rewrite_prompt, config=types.GenerateContentConfig(system_instruction=sys_p),
            client_cls=genai.Client, context_label=label,
        )
        await _log_guardrail_llm_usage(rw_resp, requested_model=model_name, context_type=ctx_type, run_id=run_id)
        return rw_resp.text.strip() if rw_resp.text else None
    except Exception as rw_err:
        await _log_guardrail_llm_usage(None, requested_model=model_name, context_type=ctx_type, run_id=run_id, failed=True)
        logger.warning(f"ReportGuardrail: Quality rewrite ({label}) failed: {rw_err}")
        return None


async def enforce_daily_report_gate(
    *, supabase_client: Any, content: str, context_text: str, rewrite_fn: Any, run_id: str | None = None
) -> tuple[str, bool, dict[str, Any]]:
    """Run two-layer >=85 Daily Executive Summary gate using DailyReportConfig SSOT."""
    from ..core.health import get_build_sha
    from .settings_service import load_settings_model
    from .shared_constants import PromptNameEnum

    cfg = load_settings_model(DailyReportConfig, supabase_client)
    return await run_two_layer_report_gate(
        content=content, context_text=context_text,
        l1_score_fn=lambda txt: score_daily_report(txt, context_text=context_text, config=cfg),
        rewrite_fn=lambda draft, score, reasons: rewrite_fn(
            sys_prompt_key=PromptNameEnum.WORKFLOW_SUPERVISOR_DAILY.value, context_text=context_text,
            draft=draft, min_score=cfg.daily_min_send_score, score=score, reasons=reasons, label="ReportService.daily_quality_rewrite",
        ),
        min_score=cfg.daily_min_send_score, max_rewrite_attempts=cfg.daily_max_rewrite_attempts,
        label="ReportService.daily_quality_rewrite", git_sha=get_build_sha(), run_id=run_id,
    )


async def enforce_map_reduce_report_gate(
    *, supabase_client: Any, title_prefix: str, output_str: str, context_md: str, rewrite_fn: Any,
    run_id: str | None = None,
) -> tuple[str, bool, dict[str, Any]]:
    """Run two-layer >=95 gate for Weekly WBR and Monthly MBR summaries (no cost-driver bypass)."""
    if title_prefix not in ("Weekly", "Monthly"):
        raise ValueError(f"Unsupported map-reduce report type: {title_prefix!r}")
    from ..core.health import get_build_sha
    from .settings_service import load_settings_model
    from .shared_constants import PromptNameEnum

    if title_prefix == "Weekly":
        w_cfg = load_settings_model(WBRBenchmarkConfig, supabase_client)
        min_score, max_rw, sys_key = w_cfg.wbr_min_send_score, w_cfg.wbr_max_rewrite_attempts, PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT.value
        score_fn = lambda txt: score_wbr_report(txt, context_text=context_md, config=w_cfg)  # noqa: E731
    else:
        m_cfg = load_settings_model(MonthlyReportConfig, supabase_client)
        min_score, max_rw, sys_key = m_cfg.monthly_min_send_score, m_cfg.monthly_max_rewrite_attempts, PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT.value
        score_fn = lambda txt: score_monthly_report(txt, context_text=context_md, config=m_cfg)  # noqa: E731

    label = f"ReportService.{title_prefix.lower()}_quality_rewrite"
    return await run_two_layer_report_gate(
        content=output_str, context_text=context_md, l1_score_fn=score_fn,
        rewrite_fn=lambda draft, score, reasons: rewrite_fn(
            sys_prompt_key=sys_key, context_text=context_md, draft=draft, min_score=min_score, score=score, reasons=reasons, label=label,
        ),
        min_score=min_score, max_rewrite_attempts=max_rw, label=label, git_sha=get_build_sha(), run_id=run_id,
    )
