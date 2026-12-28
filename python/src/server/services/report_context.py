"""Database context-gathering helpers and DTOs for ReportService periodic summaries."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast

from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.settings import BudgetConfig
from src.server.schemas.wbr_settings import WBRBenchmarkConfig
from src.server.services.report_facts import count_unique_companies, parse_iso_utc
from src.server.services.settings_service import load_settings_model
from src.server.services.shared_constants import BlogStatusEnum, LeadStatusEnum, TaskStatusEnum

_ALERT_LOG_LEVELS: tuple[str, ...] = ("ALERT", "ERROR")


class LeadRecordDTO(TypedDict):
    company_name: str
    job_title: str
    status: str
    enrichment_score: NotRequired[int | None]
    identified_need: NotRequired[str | None]
    created_at: NotRequired[str | None]


def format_lead_line(lead: LeadRecordDTO | dict[str, Any]) -> str:
    base = f"- {lead.get('company_name', 'N/A')} ({lead.get('job_title', 'N/A')}) -> {lead.get('status', 'N/A')}"
    if score := lead.get("enrichment_score"):
        base += f" [Score: {score}]"
    if (created_dt := parse_iso_utc(lead.get("created_at"))) is not None:
        base += f" [入庫: {created_dt.strftime('%Y-%m-%d %H:%M UTC')}]"
    if need := str(lead.get("identified_need") or "").replace("\n", " ").strip():
        base += f" | 痛點: {need[:100]}"
    return base


def _previous_window_cutoff(cutoff_date: str, lookback_days: int) -> str | None:
    try:
        curr_dt = datetime.fromisoformat(cutoff_date.replace("Z", "+00:00"))
        return (curr_dt - timedelta(days=max(1, lookback_days))).isoformat()
    except ValueError:
        return None


def _period_label(days: int) -> str:
    return "上週" if days == 7 else ("前24小時" if days == 1 else f"前{days}日")


def _safe_days_since(iso_ts: str | None, now: datetime) -> int | None:
    dt = parse_iso_utc(iso_ts)
    return max(0, (now - dt).days) if dt is not None else None


def _fmt_company_count(count: int | None) -> str:
    return f"{count} 家不重複企業" if count is not None else "未知家數（部分紀錄缺少公司名稱）"


def _parse_cost_usd(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) and val >= 0.0 else None


def _fetch_paginated_rows(
    repo: BaseRepository, build_query: Callable[[], Any], error_context: str, page_size: int = 1000
) -> list[dict[str, Any]]:
    """Fetch all rows across PostgREST pages with consistent range(0..step-1) and fail-fast validation."""
    rows: list[dict[str, Any]] = []
    offset, step = 0, max(1, page_size)
    while True:
        query = build_query().range(offset, offset + step - 1)
        success, res = repo.execute_query(query, error_context)
        if not success:
            err = res.get("error", res) if isinstance(res, dict) else res
            raise RuntimeError(f"{error_context} (offset={offset}): {err}")
        if not isinstance(res, dict) or not isinstance(res.get("data"), list):
            raise RuntimeError(f"{error_context} (offset={offset}): malformed query response")
        batch = res["data"]
        if any(not isinstance(item, dict) for item in batch):
            raise RuntimeError(f"{error_context} (offset={offset}): non-dict row in query response")
        rows.extend(cast(list[dict[str, Any]], batch))
        if len(batch) < step:
            break
        offset += step
    return rows


def _fetch_window_rows(
    repo: BaseRepository,
    table: str,
    columns: str,
    ts_col: str,
    start_iso: str,
    *,
    end_iso: str | None = None,
    page_size: int = 1000,
    error_context: str = "",
) -> list[dict[str, Any]]:
    def _build() -> Any:
        q = repo.supabase_client.table(table).select(columns).gt(ts_col, start_iso)  # 合法
        if end_iso is not None:
            q = q.lte(ts_col, end_iso)
        return q.order(ts_col, desc=False).order("id", desc=False)

    return _fetch_paginated_rows(repo, _build, error_context or f"Failed to get {table}", page_size)


def _count_statuses(rows: list[dict[str, Any]]) -> tuple[Counter[str], str]:
    counts = Counter(str(r.get("status", "unknown")) for r in rows)
    return counts, ", ".join(f"{k}: {v}" for k, v in counts.items())


def _fetch_blog_pipeline_context(repo: BaseRepository, blog_cfg: BlogQualityConfig) -> str:
    b_query = repo.supabase_client.table("blog_posts").select("title, status, ai_score").neq("status", BlogStatusEnum.ARCHIVED.value).order("created_at", desc=True).limit(20)  # 合法
    b_ok, b_res = repo.execute_query(b_query, "Failed to get blog posts context")
    raw_b = b_res.get("data") if b_ok and isinstance(b_res, dict) else None
    blogs = [item for item in raw_b if isinstance(item, dict)] if isinstance(raw_b, list) else []
    if not blogs:
        return ""
    _, b_breakdown = _count_statuses(blogs)
    header = f"\n\nMarketing Content Pipeline (對標 E-E-A-T >= {blog_cfg.blog_min_send_score} 分門檻): Sampled {len(blogs)} ({b_breakdown})\n"
    recent = "\n".join(
        f"- {b.get('title', 'Untitled')} -> status: {b.get('status', 'N/A')} [AI Score: {b.get('ai_score', 'N/A')}]"
        + (" (已退回修改，不可排程發布)" if str(b.get("status", "")) == BlogStatusEnum.CHANGES_REQUESTED.value else "")
        for b in blogs[:4]
    )
    return header + "Recent Blog Posts:\n" + recent


def _format_qualified_pool_section(
    raw_q: list[dict[str, Any]], wbr_cfg: WBRBenchmarkConfig, now: datetime
) -> tuple[str, int, int | None]:
    pool_records, pool_unique = len(raw_q), count_unique_companies(raw_q)
    if not raw_q:
        return "", pool_records, pool_unique
    sample_shown = min(5, pool_records)
    stalled = [(ql, d) for ql in raw_q if (d := _safe_days_since(ql.get("created_at"), now)) is not None and d >= wbr_cfg.wbr_max_stalled_days]
    stalled_unique = count_unique_companies([ql for ql, _ in stalled])
    pool_companies = list(dict.fromkeys(str(ql.get("company_name") or "").strip() for ql in raw_q if ql.get("company_name")))
    pool_uniq_fact = str(pool_unique) if pool_unique is not None else "unknown"
    section = (
        f"\n\nActive Qualified Leads Pool (資料庫全量待跟進 qualified 庫存：{pool_records} 筆／{_fmt_company_count(pool_unique)}；"
        f"以下僅展示 Top {sample_shown} 樣本，切勿將樣本數誤寫為全量庫存):\n"
        f"FACT_POOL_QUALIFIED: records={pool_records}, unique_companies={pool_uniq_fact}, sample_shown={sample_shown}\n"
        f"Verified Pool Companies: {' ;; '.join(pool_companies[:30])}\n"
        + "\n".join(format_lead_line(ql) for ql in raw_q[:5])
    )
    if stalled:
        stalled_str = ", ".join(f"{ql.get('company_name', 'N/A')} (滯留 {d} 天)" for ql, d in stalled[: wbr_cfg.wbr_stalled_top_limit])
        section += f"\nStalled Zombie Leads (>={wbr_cfg.wbr_max_stalled_days} 天未推進): [🔴 紅燈] {len(stalled)} 筆（{_fmt_company_count(stalled_unique)}） -> {stalled_str}"
    return section, pool_records, pool_unique


def fetch_leads_context(
    repo: BaseRepository, cutoff_date: str, *, days: int = 7, collector: dict[str, Any] | None = None
) -> str:
    sb = repo.supabase_client
    wbr_cfg, blog_cfg = load_settings_model(WBRBenchmarkConfig, sb), load_settings_model(BlogQualityConfig, sb)
    page_size, now, prev_label = wbr_cfg.wbr_token_page_size, datetime.now(UTC), _period_label(days)

    raw_leads = _fetch_window_rows(
        repo, "leads", "id, company_name, job_title, status, enrichment_score, identified_need, created_at",
        "created_at", cutoff_date, page_size=page_size, error_context="Failed to get leads",
    )
    q_new_rows = [ld for ld in raw_leads if ld.get("status") == LeadStatusEnum.QUALIFIED]
    c_new_rows = [ld for ld in raw_leads if ld.get("status") == LeadStatusEnum.CONTACTED]
    qualified_new, contacted_count = len(q_new_rows), len(c_new_rows)
    qualified_new_unique = count_unique_companies(q_new_rows)
    contacted_unique = count_unique_companies(c_new_rows)
    total_new_unique = count_unique_companies(raw_leads)
    shortlisted_new = sum(1 for ld in raw_leads if ld.get("status") == LeadStatusEnum.SHORTLISTED)
    converted_new = sum(1 for ld in raw_leads if ld.get("status") == LeadStatusEnum.CONVERTED)

    leads_summary = (
        f"Total New Leads (過去 {days} 天): {len(raw_leads)} 筆（{_fmt_company_count(total_new_unique)}）\n"
        f"FACT_CONTACTED_SCOPE: new_leads_created_in_window_status_only\n"
    )
    if raw_leads:
        _, status_breakdown = _count_statuses(raw_leads)
        q_uniq_fact = str(qualified_new_unique) if qualified_new_unique is not None else "unknown"
        contacted_detail = f"／{_fmt_company_count(contacted_unique)}" if contacted_count > 0 else ""
        leads_summary += (
            "Status Breakdown (注意：qualified 為初篩池，非成交轉換；contacted 僅為本期新增名單目前狀態，非全部外聯活動): "
            + status_breakdown + "\n"
            + f"Contacted Conversion Check: {wbr_cfg.format_lower_bound_status(contacted_count, wbr_cfg.wbr_min_weekly_contacted, ' 筆')} "
            + f"(本期新進 qualified={qualified_new} 筆／{_fmt_company_count(qualified_new_unique)}, "
            + f"新進名單狀態 contacted={contacted_count} 筆{contacted_detail}，不等於全部外聯活動)\n"
            + f"Qualified Intake Check: {wbr_cfg.format_lower_bound_status(qualified_new, wbr_cfg.wbr_min_qualified_target, ' 筆')} ({qualified_new} 筆／{_fmt_company_count(qualified_new_unique)})\n"
        )
        if prev_cutoff := _previous_window_cutoff(cutoff_date, days):
            p_rows = _fetch_window_rows(
                repo, "leads", "id, company_name, status", "created_at", prev_cutoff,
                end_iso=cutoff_date, page_size=page_size, error_context="Failed to get previous window leads",
            )
            prev_contacted = sum(1 for r in p_rows if r.get("status") == LeadStatusEnum.CONTACTED)
            prev_q_rows = [r for r in p_rows if r.get("status") == LeadStatusEnum.QUALIFIED]
            prev_qualified, prev_q_unique = len(prev_q_rows), count_unique_companies(prev_q_rows)
            delta_label = "WoW" if days == 7 else f"PoP({days}d)"
            q_uniq_note = (
                f" | 公司家數 {wbr_cfg.format_wow_delta(qualified_new_unique, prev_q_unique)} ({prev_label} {prev_q_unique} 家)"
                if qualified_new_unique is not None and prev_q_unique is not None
                else " | 公司家數變化：未知（部分紀錄缺少公司名稱）"
            )
            leads_summary += (
                f"Leads {delta_label} (兩期等長皆為 {days} 天): Contacted(新進名單狀態) {wbr_cfg.format_wow_delta(contacted_count, prev_contacted)} ({prev_label} {prev_contacted} 筆) | "
                f"Qualified 筆數 {wbr_cfg.format_wow_delta(qualified_new, prev_qualified)} ({prev_label} {prev_qualified} 筆，增幅僅為筆數口徑){q_uniq_note}\n"
                f"FACT_WINDOW_QUALIFIED: records={qualified_new}, unique_companies={q_uniq_fact}, prev_records={prev_qualified}\n"
            )
        leads_summary += "Recent Leads Sample:\n" + "\n".join(format_lead_line(lead) for lead in raw_leads[:10])
        if len(raw_leads) > 10:
            leads_summary += f"\n... and {len(raw_leads) - 10} more leads."
    else:
        leads_summary += f"No new leads found. Contacted Check: {wbr_cfg.format_lower_bound_status(0, wbr_cfg.wbr_min_weekly_contacted, ' 筆')}\n"

    # Full-table paginated read with deterministic PK tie-break (NO .limit(10) cap!) separated from Top 5 sample
    raw_q = _fetch_paginated_rows(
        repo,
        lambda: sb.table("leads")
        .select("id, company_name, job_title, status, enrichment_score, identified_need, created_at")
        .eq("status", LeadStatusEnum.QUALIFIED)
        .order("enrichment_score", desc=True)
        .order("id", desc=False),  # 合法
        "Failed to get qualified leads pool", page_size,
    )
    pool_section, pool_records, pool_unique = _format_qualified_pool_section(raw_q, wbr_cfg, now)
    leads_summary += pool_section

    if collector is not None:
        collector.update({
            "leads": raw_leads, "qualified_new_records": qualified_new, "qualified_new_unique": qualified_new_unique,
            "contacted_new_records": contacted_count, "shortlisted_new_records": shortlisted_new,
            "converted_new_records": converted_new, "pool_qualified_records": pool_records, "pool_qualified_unique": pool_unique,
        })
    return leads_summary + _fetch_blog_pipeline_context(repo, blog_cfg)


def fetch_token_context(
    repo: BaseRepository, cutoff_date: str, *, days: int = 7, collector: dict[str, Any] | None = None
) -> str:
    sb = repo.supabase_client
    wbr_cfg, budget_cfg = load_settings_model(WBRBenchmarkConfig, sb), load_settings_model(BudgetConfig, sb)
    token_cols = "id, input_tokens, output_tokens, cost_usd, context_type"
    token_data = _fetch_window_rows(
        repo, "token_usage", token_cols, "created_at", cutoff_date,
        page_size=wbr_cfg.wbr_token_page_size, error_context="Failed to get paginated token usage",
    )
    total_input = sum(row.get("input_tokens", 0) or 0 for row in token_data)
    total_output = sum(row.get("output_tokens", 0) or 0 for row in token_data)

    known_cost = 0.0
    unknown_cost_rows = 0
    driver_costs: dict[str, float] = {}
    for row in token_data:
        parsed_cost = _parse_cost_usd(row.get("cost_usd"))
        if parsed_cost is None:
            unknown_cost_rows += 1
            continue
        known_cost += parsed_cost
        ctx_name = wbr_cfg.resolve_driver_label(str(row.get("context_type") or "unknown"))
        driver_costs[ctx_name] = driver_costs.get(ctx_name, 0.0) + parsed_cost

    cost_confirmed = unknown_cost_rows == 0
    top_drivers = sorted(driver_costs.items(), key=lambda x: -x[1])[: max(1, wbr_cfg.wbr_top_cost_drivers_limit)]
    drivers_str = ", ".join(
        f"{name} (${cost:.4f}, {(cost / known_cost * 100) if known_cost > 0 else 0:.0f}%)"
        for name, cost in top_drivers
    ) if cost_confirmed else ""

    wow_line = ""
    if prev_cutoff := _previous_window_cutoff(cutoff_date, days):
        prev_data = _fetch_window_rows(
            repo, "token_usage", token_cols, "created_at", prev_cutoff,
            end_iso=cutoff_date, page_size=wbr_cfg.wbr_token_page_size,
            error_context="Failed to get paginated token usage",
        )
        prev_unknown = sum(1 for r in prev_data if _parse_cost_usd(r.get("cost_usd")) is None)
        comp_label = "WoW Cost Comparison" if days == 7 else f"Period Cost Comparison ({days}d)"
        if not cost_confirmed or prev_unknown > 0:
            wow_line = f"\n{comp_label}: 未知（含缺少成本紀錄，無法比較）"
        else:
            prev_cost = sum(_parse_cost_usd(r.get("cost_usd")) or 0.0 for r in prev_data)
            wow_warn = " [⚠️ 增幅超標]" if wbr_cfg.is_wow_regression(known_cost, prev_cost) else ""
            wow_line = f"\n{comp_label}: {wbr_cfg.format_wow_delta(known_cost, prev_cost)}{wow_warn} ({_period_label(days)}: ${prev_cost:.4f} USD)"

    if not cost_confirmed:
        budget_status = "未知（部分用量缺少成本，無法判定預算狀態）"
        cost_display = f"未知（已知部分 ${known_cost:.4f} USD，另有 {unknown_cost_rows} 筆缺少成本）"
    elif days == 7:
        budget_status = wbr_cfg.format_upper_bound_status(round(known_cost, 4), budget_cfg.weekly_budget_threshold, " USD/週")
        cost_display = f"${known_cost:.4f} USD"
    else:
        budget_status = f"本期 {days} 日累計（{days}日預算標準：未知；系統僅設週預算標準 ${budget_cfg.weekly_budget_threshold:.2f} USD/週）"
        cost_display = f"${known_cost:.4f} USD"

    drivers_line = f"\nTop Cost Drivers: {drivers_str}" if drivers_str else ""
    if collector is not None:
        collector.update({"total_cost_usd": known_cost if cost_confirmed else None, "unknown_cost_rows": unknown_cost_rows})
    return f"API Request Count: {len(token_data)}\nInput Tokens: {total_input}\nOutput Tokens: {total_output}\nTotal Cost: {cost_display} | Budget Check: {budget_status}{drivers_line}{wow_line}"


def fetch_logs_context(repo: BaseRepository, cutoff_date: str, *, collector: dict[str, Any] | None = None) -> str:
    logs = _fetch_paginated_rows(
        repo,
        lambda: repo.supabase_client.table("archon_logs")
        .select("id, level, message, source, created_at")
        .gt("created_at", cutoff_date)
        .in_("level", list(_ALERT_LOG_LEVELS))
        .order("created_at", desc=False)
        .order("id", desc=False),  # 合法
        "Failed to get alerts",
    )
    if collector is not None:
        collector["logs"] = logs
    logs_summary = f"Total Alerts/Errors: {len(logs)}\n"
    if not logs:
        return (logs_summary + "No critical alerts/errors.").strip()
    counts: Counter[tuple[str, str, str]] = Counter()
    latest_time: dict[tuple[str, str, str], str] = {}
    for log in logs:
        first_line = str(log.get("message", "N/A")).split("\n")[0].strip()
        if len(first_line) > 120:
            first_line = first_line[:117] + "..."
        sig = (str(log.get("level", "N/A")), str(log.get("source", "N/A")), first_line)
        counts[sig] += 1
        latest_time.setdefault(sig, str(log.get("created_at", "N/A")))
    logs_summary += "Recent Alerts/Errors (Aggregated):\n"
    for (level, source, first_line), count in counts.most_common(8):
        clean_msg = first_line.replace("`", "'")
        logs_summary += f"- [{level}] {source}: `{clean_msg}`{f' (x{count})' if count > 1 else ''} ({latest_time[(level, source, first_line)]})\n"
    if len(counts) > 8:
        logs_summary += f"... and {len(counts) - 8} more alert signatures.\n"
    return logs_summary.strip()


def fetch_tasks_context(repo: BaseRepository, cutoff_date: str, *, days: int = 7) -> str:
    wbr_cfg = load_settings_model(WBRBenchmarkConfig, repo.supabase_client)
    page_size = wbr_cfg.wbr_token_page_size
    tasks = _fetch_window_rows(
        repo, "archon_tasks", "id, title, status, assignee", "updated_at", cutoff_date,
        page_size=page_size, error_context="Failed to get tasks updated",
    )
    tasks_summary = f"Total Tasks Active/Updated: {len(tasks)}\n"
    if not tasks:
        return tasks_summary + "No task status updates."
    counts, status_breakdown = _count_statuses(tasks)
    fail_rate = wbr_cfg.compute_rate_pct(counts.get(TaskStatusEnum.FAILED, 0), len(tasks))
    fail_status = wbr_cfg.format_upper_bound_status(round(fail_rate, 1), wbr_cfg.wbr_max_task_failure_rate_pct, "%")
    fail_wow = ""
    if prev_cutoff := _previous_window_cutoff(cutoff_date, days):
        pt_rows = _fetch_window_rows(
            repo, "archon_tasks", "id, status", "updated_at", prev_cutoff,
            end_iso=cutoff_date, page_size=page_size, error_context="Failed to get previous window tasks",
        )
        if pt_rows:
            prev_failed = sum(1 for r in pt_rows if r.get("status") == TaskStatusEnum.FAILED)
            prev_rate = wbr_cfg.compute_rate_pct(prev_failed, len(pt_rows))
            comp = "Failure WoW" if days == 7 else f"Failure PoP({days}d)"
            fail_wow = f" | {comp}: {wbr_cfg.format_wow_delta(fail_rate, prev_rate)} ({_period_label(days)} {prev_rate:.1f}%)"
    tasks_summary += f"Status Breakdown: {status_breakdown} | Failure Check: {fail_status}{fail_wow}\n"
    tasks_summary += "Tasks List:\n" + "\n".join(f"- {t.get('title', 'N/A')} ({t.get('assignee', 'N/A')}) -> status: {t.get('status', 'N/A')}" for t in tasks[:10])
    if len(tasks) > 10:
        tasks_summary += f"\n... and {len(tasks) - 10} more tasks."
    return tasks_summary


def build_executive_outcome_summary(collector: dict[str, Any], days: int) -> str:
    """Build explicit business outcome & unknown-data summary (especially for Monthly MBR)."""
    q_rec = int(collector.get("qualified_new_records", 0) or 0)
    q_uniq = collector.get("qualified_new_unique")
    contacted, converted = int(collector.get("contacted_new_records", 0) or 0), int(collector.get("converted_new_records", 0) or 0)
    cost = collector.get("total_cost_usd")
    if cost is None:
        cpql = "未知（期間內含未知定價或缺少成本紀錄）"
    elif q_rec > 0:
        per_comp_str = f"${float(cost) / q_uniq:.4f} USD／不重複企業" if isinstance(q_uniq, int) and q_uniq > 0 else "單一企業成本未知（部分紀錄缺少公司名稱）"
        cpql = f"${float(cost) / q_rec:.4f} USD／筆（{per_comp_str}）"
    else:
        cpql = "未知（本期無新增合格商機，分母為 0）"
    return (
        f"### 💼 商業成果與漏斗口徑 (Rolling {days}d Outcomes)\n"
        f"- 合格商機轉換：本期新增 qualified {q_rec} 筆（{_fmt_company_count(q_uniq if isinstance(q_uniq, int) else None)}）\n"
        f"- 每合格商機 AI 成本：{cpql}\n"
        f"- 下游閉環（聯絡 → 會議 → 成交）：聯絡={contacted} 筆（僅本期新增名單目前狀態，非全部外聯活動）｜會議=未知（資料庫未記錄會議階段）｜成交={converted} 筆（成交金額：未知）"
    )
