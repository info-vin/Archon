"""Database context-gathering helpers and DTOs for ReportService periodic summaries."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast

from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.settings import BudgetConfig
from src.server.schemas.wbr_settings import WBRBenchmarkConfig
from src.server.services.settings_service import load_settings_model
from src.server.services.shared_constants import BlogStatusEnum, LeadStatusEnum, TaskStatusEnum


class LeadRecordDTO(TypedDict):
    company_name: str
    job_title: str
    status: str
    enrichment_score: NotRequired[int | None]
    identified_need: NotRequired[str | None]
    created_at: NotRequired[str | None]


class BlogRecordDTO(TypedDict):
    title: str
    status: str
    ai_score: NotRequired[int | None]


class TokenRecordDTO(TypedDict):
    input_tokens: NotRequired[int | None]
    output_tokens: NotRequired[int | None]
    cost_usd: NotRequired[float | str | None]
    context_type: NotRequired[str | None]


class LogRecordDTO(TypedDict):
    level: str
    message: str
    source: str
    created_at: str


class TaskRecordDTO(TypedDict):
    title: str
    status: str
    assignee: str


def format_lead_line(lead: LeadRecordDTO) -> str:
    base = f"- {lead.get('company_name', 'N/A')} ({lead.get('job_title', 'N/A')}) -> {lead.get('status', 'N/A')}"
    score = lead.get("enrichment_score")
    need = str(lead.get("identified_need") or "").replace("\n", " ").strip()
    if score:
        base += f" [Score: {score}]"
    if need:
        base += f" | 痛點: {need[:100]}"
    return base


def _previous_window_cutoff(cutoff_date: str, lookback_days: int) -> str | None:
    """Return ISO timestamp for previous comparison window, or None if cutoff_date is non-ISO."""
    try:
        curr_dt = datetime.fromisoformat(cutoff_date.replace("Z", "+00:00"))
        return (curr_dt - timedelta(days=lookback_days)).isoformat()
    except ValueError:
        return None


def _safe_days_since(iso_ts: str | None, now: datetime) -> int | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0, (now - dt).days)
    except ValueError:
        return None


def _fetch_paginated_tokens(
    repo: BaseRepository, start_iso: str, end_iso: str | None, page_size: int
) -> list[TokenRecordDTO]:
    """Fetch all token_usage rows in [start_iso, end_iso) without hitting PostgREST 1000-row cap."""
    rows: list[TokenRecordDTO] = []
    offset = 0
    step = max(1, page_size)
    while True:
        query = (
            repo.supabase_client.table("token_usage")
            .select("input_tokens, output_tokens, cost_usd, context_type")
            .gt("created_at", start_iso)
        )  # 合法
        if end_iso is not None:
            query = query.lte("created_at", end_iso)
        if offset > 0 or end_iso is not None:
            query = query.range(offset, offset + step - 1)
        success, token_res = repo.execute_query(query, "Failed to get paginated token usage")
        batch = (
            cast(list[TokenRecordDTO], token_res.get("data", []))
            if success and isinstance(token_res, dict) and isinstance(token_res.get("data"), list)
            else []
        )
        rows.extend(batch)
        if len(batch) < step:
            break
        offset += step
    return rows


def _fetch_blog_pipeline_context(repo: BaseRepository, blog_cfg: BlogQualityConfig) -> str:
    b_query = repo.supabase_client.table("blog_posts").select("title, status, ai_score").neq("status", BlogStatusEnum.ARCHIVED.value).order("created_at", desc=True).limit(20)  # 合法
    b_ok, b_res = repo.execute_query(b_query, "Failed to get blog posts context")
    raw_b = b_res.get("data") if b_ok and isinstance(b_res, dict) else None
    blogs: list[BlogRecordDTO] = cast(list[BlogRecordDTO], raw_b) if isinstance(raw_b, list) else []
    if not blogs:
        return ""
    blog_counts: dict[str, int] = {}
    for b in blogs:
        b_status = str(b.get("status", "unknown"))
        blog_counts[b_status] = blog_counts.get(b_status, 0) + 1
    b_breakdown = ", ".join(f"{k}: {v}" for k, v in blog_counts.items())
    header = f"\n\nMarketing Content Pipeline (對標 E-E-A-T >= {blog_cfg.blog_min_send_score} 分門檻): Sampled {len(blogs)} ({b_breakdown})\n"
    recent = "\n".join(
        f"- {b.get('title', 'Untitled')} -> status: {b.get('status', 'N/A')} [AI Score: {b.get('ai_score', 'N/A')}]"
        + (" (已退回修改，不可排程發布)" if str(b.get("status", "")) == BlogStatusEnum.CHANGES_REQUESTED.value else "")
        for b in blogs[:4]
    )
    return header + "Recent Blog Posts:\n" + recent


def fetch_leads_context(repo: BaseRepository, cutoff_date: str) -> str:
    sb = repo.supabase_client
    wbr_cfg = load_settings_model(WBRBenchmarkConfig, sb)
    blog_cfg = load_settings_model(BlogQualityConfig, sb)
    now = datetime.now(UTC)

    query = sb.table("leads").select("company_name, job_title, status, enrichment_score, identified_need, created_at").gt("created_at", cutoff_date)  # 合法
    success, leads_res = repo.execute_query(query, "Failed to get leads")
    raw_leads = leads_res.get("data") if success and isinstance(leads_res, dict) else None
    leads: list[LeadRecordDTO] = cast(list[LeadRecordDTO], raw_leads) if isinstance(raw_leads, list) else []
    leads_summary = f"Total New Leads: {len(leads)}\n"
    contacted_count = sum(1 for lead in leads if lead.get("status") == LeadStatusEnum.CONTACTED)
    qualified_new = sum(1 for lead in leads if lead.get("status") == LeadStatusEnum.QUALIFIED)
    if leads:
        counts: dict[str, int] = {}
        for lead in leads:
            status_key = lead.get("status", "unknown")
            counts[status_key] = counts.get(status_key, 0) + 1
        leads_summary += "Status Breakdown (注意：qualified 為初篩池，非成交轉換): " + ", ".join(f"{k}: {v}" for k, v in counts.items()) + "\n"
        leads_summary += f"Contacted Conversion Check: {wbr_cfg.format_lower_bound_status(contacted_count, wbr_cfg.wbr_min_weekly_contacted, ' 家')} (本期新進 qualified={qualified_new}, contacted={contacted_count})\n"
        leads_summary += f"Qualified Intake Check: {wbr_cfg.format_lower_bound_status(qualified_new, wbr_cfg.wbr_min_qualified_target, ' 家')}\n"
        prev_cutoff = _previous_window_cutoff(cutoff_date, wbr_cfg.wbr_lookback_days)
        if prev_cutoff:
            prev_q = sb.table("leads").select("status").gt("created_at", prev_cutoff).lte("created_at", cutoff_date)  # 合法
            p_ok, p_res = repo.execute_query(prev_q, "Failed to get previous window leads")
            p_raw = p_res.get("data") if p_ok and isinstance(p_res, dict) else None
            p_rows: list[dict[str, Any]] = cast(list[dict[str, Any]], p_raw) if isinstance(p_raw, list) else []
            prev_contacted = sum(1 for r in p_rows if isinstance(r, dict) and r.get("status") == LeadStatusEnum.CONTACTED)
            prev_qualified = sum(1 for r in p_rows if isinstance(r, dict) and r.get("status") == LeadStatusEnum.QUALIFIED)
            leads_summary += (
                f"Leads WoW: Contacted {wbr_cfg.format_wow_delta(contacted_count, prev_contacted)} (上週 {prev_contacted} 家) | "
                f"Qualified {wbr_cfg.format_wow_delta(qualified_new, prev_qualified)} (上週 {prev_qualified} 家)\n"
            )
        leads_summary += "Recent Leads Sample:\n" + "\n".join(format_lead_line(lead) for lead in leads[:10])
        if len(leads) > 10:
            leads_summary += f"\n... and {len(leads) - 10} more leads."
    else:
        leads_summary += f"No new leads found. Contacted Check: {wbr_cfg.format_lower_bound_status(0, wbr_cfg.wbr_min_weekly_contacted, ' 家')}\n"

    q_query = sb.table("leads").select("company_name, job_title, status, enrichment_score, identified_need, created_at").eq("status", LeadStatusEnum.QUALIFIED).order("enrichment_score", desc=True).limit(10)  # 合法
    q_ok, q_res = repo.execute_query(q_query, "Failed to get qualified leads pool")
    raw_q = q_res.get("data") if q_ok and isinstance(q_res, dict) else None
    q_leads: list[LeadRecordDTO] = cast(list[LeadRecordDTO], raw_q) if isinstance(raw_q, list) else []
    if q_leads:
        stalled = [
            (ql, d)
            for ql in q_leads
            if (d := _safe_days_since(ql.get("created_at"), now)) is not None and d >= wbr_cfg.wbr_max_stalled_days
        ]
        leads_summary += f"\n\nActive Qualified Leads Pool (待跟進高意向潛客庫存, Top {min(5, len(q_leads))}):\n"
        leads_summary += "\n".join(format_lead_line(ql) for ql in q_leads[:5])
        if stalled:
            stalled_str = ", ".join(f"{ql.get('company_name', 'N/A')} (滯留 {d} 天)" for ql, d in stalled[: wbr_cfg.wbr_stalled_top_limit])
            leads_summary += f"\nStalled Zombie Leads (>={wbr_cfg.wbr_max_stalled_days} 天未推進): [🔴 紅燈] {len(stalled)} 家 -> {stalled_str}"

    try:
        from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService

        neg_rules = LeadLifecycleService(sb).fetch_recent_negative_rules(limit=5)
        if neg_rules:
            leads_summary += "\n\nRecent L5 Lead Disqualification Memory:\n" + "\n".join(f"- {r}" for r in neg_rules)
    except Exception:
        pass

    return leads_summary + _fetch_blog_pipeline_context(repo, blog_cfg)


def fetch_token_context(repo: BaseRepository, cutoff_date: str) -> str:
    sb = repo.supabase_client
    wbr_cfg = load_settings_model(WBRBenchmarkConfig, sb)
    budget_cfg = load_settings_model(BudgetConfig, sb)
    token_data = _fetch_paginated_tokens(repo, cutoff_date, None, wbr_cfg.wbr_token_page_size)
    total_input = sum(row.get("input_tokens", 0) or 0 for row in token_data)
    total_output = sum(row.get("output_tokens", 0) or 0 for row in token_data)
    total_cost = sum(float(row.get("cost_usd", 0.0) or 0.0) for row in token_data)

    driver_costs: dict[str, float] = {}
    for row in token_data:
        ctx_name = wbr_cfg.resolve_driver_label(str(row.get("context_type") or "unknown"))
        driver_costs[ctx_name] = driver_costs.get(ctx_name, 0.0) + float(row.get("cost_usd", 0.0) or 0.0)
    top_drivers = sorted(driver_costs.items(), key=lambda x: -x[1])[: max(1, wbr_cfg.wbr_top_cost_drivers_limit)]
    drivers_str = ", ".join(
        f"{name} (${cost:.4f}, {(cost / total_cost * 100) if total_cost > 0 else 0:.0f}%)"
        for name, cost in top_drivers
    )

    wow_line = ""
    prev_cutoff = _previous_window_cutoff(cutoff_date, wbr_cfg.wbr_lookback_days)
    if prev_cutoff:
        prev_data = _fetch_paginated_tokens(repo, prev_cutoff, cutoff_date, wbr_cfg.wbr_token_page_size)
        prev_cost = sum(float(row.get("cost_usd", 0.0) or 0.0) for row in prev_data)
        wow_warn = " [⚠️ WoW 增幅超標]" if wbr_cfg.is_wow_regression(total_cost, prev_cost) else ""
        wow_line = f"\nWoW Cost Comparison: {wbr_cfg.format_wow_delta(total_cost, prev_cost)}{wow_warn} (上週: ${prev_cost:.4f} USD)"

    budget_status = wbr_cfg.format_upper_bound_status(round(total_cost, 4), budget_cfg.weekly_budget_threshold, " USD")
    drivers_line = f"\nTop Cost Drivers: {drivers_str}" if drivers_str else ""
    return (
        f"API Request Count: {len(token_data)}\n"
        f"Input Tokens: {total_input}\n"
        f"Output Tokens: {total_output}\n"
        f"Total Cost: ${total_cost:.4f} USD | Budget Check: {budget_status}{drivers_line}{wow_line}"
    )


def fetch_logs_context(repo: BaseRepository, cutoff_date: str) -> str:
    query = repo.supabase_client.table("archon_logs").select("level, message, source, created_at").gt("created_at", cutoff_date).in_("level", ["ALERT", "ERROR"])  # 合法
    success, logs_res = repo.execute_query(query, "Failed to get alerts")
    logs: list[LogRecordDTO] = cast(list[LogRecordDTO], logs_res.get("data", [])) if success and isinstance(logs_res, dict) and logs_res.get("data") else []
    logs_summary = f"Total Alerts/Errors: {len(logs)}\n"
    if logs:
        counts: Counter[tuple[str, str, str]] = Counter()
        latest_time: dict[tuple[str, str, str], str] = {}
        for log in logs:
            level, source, msg = str(log.get("level", "N/A")), str(log.get("source", "N/A")), str(log.get("message", "N/A"))
            first_line = msg.split("\n")[0].strip()
            if len(first_line) > 120:
                first_line = first_line[:117] + "..."
            sig = (level, source, first_line)
            counts[sig] += 1
            if sig not in latest_time:
                latest_time[sig] = str(log.get("created_at", "N/A"))
        logs_summary += "Recent Alerts/Errors (Aggregated):\n"
        for (level, source, first_line), count in counts.most_common(8):
            clean_msg = first_line.replace("`", "'")
            repeat_suffix = f" (x{count})" if count > 1 else ""
            logs_summary += f"- [{level}] {source}: `{clean_msg}`{repeat_suffix} ({latest_time[(level, source, first_line)]})\n"
        if len(counts) > 8:
            logs_summary += f"... and {len(counts) - 8} more alert signatures.\n"
    else:
        logs_summary += "No critical alerts/errors."
    return logs_summary.strip()


def fetch_tasks_context(repo: BaseRepository, cutoff_date: str) -> str:
    wbr_cfg = load_settings_model(WBRBenchmarkConfig, repo.supabase_client)
    query = repo.supabase_client.table("archon_tasks").select("title, status, assignee").gt("updated_at", cutoff_date)  # 合法
    success, tasks_res = repo.execute_query(query, "Failed to get tasks updated")
    tasks: list[TaskRecordDTO] = cast(list[TaskRecordDTO], tasks_res.get("data", [])) if success and isinstance(tasks_res, dict) and isinstance(tasks_res.get("data"), list) else []
    tasks_summary = f"Total Tasks Active/Updated: {len(tasks)}\n"
    if tasks:
        counts: dict[str, int] = {}
        for t in tasks:
            status_key = t.get("status", "unknown")
            counts[status_key] = counts.get(status_key, 0) + 1
        failed_count = counts.get(TaskStatusEnum.FAILED, 0)
        fail_rate = wbr_cfg.compute_rate_pct(failed_count, len(tasks))
        fail_status = wbr_cfg.format_upper_bound_status(round(fail_rate, 1), wbr_cfg.wbr_max_task_failure_rate_pct, "%")
        fail_wow = ""
        prev_cutoff = _previous_window_cutoff(cutoff_date, wbr_cfg.wbr_lookback_days)
        if prev_cutoff:
            prev_tq = repo.supabase_client.table("archon_tasks").select("status").gt("updated_at", prev_cutoff).lte("updated_at", cutoff_date)  # 合法
            pt_ok, pt_res = repo.execute_query(prev_tq, "Failed to get previous window tasks")
            pt_rows = pt_res.get("data") if pt_ok and isinstance(pt_res, dict) and isinstance(pt_res.get("data"), list) else []
            if pt_rows:
                prev_failed = sum(1 for r in pt_rows if isinstance(r, dict) and r.get("status") == TaskStatusEnum.FAILED)
                prev_rate = wbr_cfg.compute_rate_pct(prev_failed, len(pt_rows))
                fail_wow = f" | Failure WoW: {wbr_cfg.format_wow_delta(fail_rate, prev_rate)} (上週 {prev_rate:.1f}%)"
        tasks_summary += f"Status Breakdown: {', '.join(f'{k}: {v}' for k, v in counts.items())} | Failure Check: {fail_status}{fail_wow}\n"
        tasks_summary += "Tasks List:\n" + "\n".join(f"- {t.get('title', 'N/A')} ({t.get('assignee', 'N/A')}) -> status: {t.get('status', 'N/A')}" for t in tasks[:10])
        if len(tasks) > 10:
            tasks_summary += f"\n... and {len(tasks) - 10} more tasks."
    else:
        tasks_summary += "No task status updates."
    return tasks_summary
