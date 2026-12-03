"""Database context-gathering helpers and DTOs for ReportService periodic summaries."""

from __future__ import annotations

from collections import Counter
from typing import NotRequired, TypedDict, cast

from src.server.repositories.base_repository import BaseRepository


class LeadRecordDTO(TypedDict):
    company_name: str
    job_title: str
    status: str
    enrichment_score: NotRequired[int | None]
    identified_need: NotRequired[str | None]


class BlogRecordDTO(TypedDict):
    title: str
    status: str
    ai_score: NotRequired[int | None]


class TokenRecordDTO(TypedDict):
    input_tokens: NotRequired[int | None]
    output_tokens: NotRequired[int | None]
    cost_usd: NotRequired[float | str | None]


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


def fetch_leads_context(repo: BaseRepository, cutoff_date: str) -> str:
    sb = repo.supabase_client
    query = sb.table("leads").select("company_name, job_title, status, enrichment_score, identified_need").gt("created_at", cutoff_date)  # 合法
    success, leads_res = repo.execute_query(query, "Failed to get leads")
    raw_leads = leads_res.get("data") if success and isinstance(leads_res, dict) else None
    leads: list[LeadRecordDTO] = cast(list[LeadRecordDTO], raw_leads) if isinstance(raw_leads, list) else []
    leads_summary = f"Total New Leads: {len(leads)}\n"
    if leads:
        counts: dict[str, int] = {}
        for lead in leads:
            status_key = lead.get("status", "unknown")
            counts[status_key] = counts.get(status_key, 0) + 1
        leads_summary += "Status Breakdown: " + ", ".join(f"{k}: {v}" for k, v in counts.items()) + "\n"
        leads_summary += "Recent Leads Sample:\n" + "\n".join(format_lead_line(lead) for lead in leads[:10])
        if len(leads) > 10:
            leads_summary += f"\n... and {len(leads) - 10} more leads."
    else:
        leads_summary += "No new leads found."

    q_query = sb.table("leads").select("company_name, job_title, status, enrichment_score, identified_need").eq("status", "qualified").order("enrichment_score", desc=True).limit(5)  # 合法
    q_ok, q_res = repo.execute_query(q_query, "Failed to get qualified leads pool")
    raw_q = q_res.get("data") if q_ok and isinstance(q_res, dict) else None
    q_leads: list[LeadRecordDTO] = cast(list[LeadRecordDTO], raw_q) if isinstance(raw_q, list) else []
    if q_leads:
        leads_summary += f"\n\nActive Qualified Leads Pool (待跟進高意向潛客庫存, Top {len(q_leads)}):\n"
        leads_summary += "\n".join(format_lead_line(ql) for ql in q_leads)

    b_query = sb.table("blog_posts").select("title, status, ai_score").order("created_at", desc=True).limit(20)  # 合法
    b_ok, b_res = repo.execute_query(b_query, "Failed to get blog posts context")
    raw_b = b_res.get("data") if b_ok and isinstance(b_res, dict) else None
    blogs: list[BlogRecordDTO] = cast(list[BlogRecordDTO], raw_b) if isinstance(raw_b, list) else []
    if blogs:
        blog_counts: dict[str, int] = {}
        for b in blogs:
            b_status = str(b.get("status", "unknown"))
            blog_counts[b_status] = blog_counts.get(b_status, 0) + 1
        b_breakdown = ", ".join(f"{k}: {v}" for k, v in blog_counts.items())
        leads_summary += f"\n\nMarketing Content Pipeline (Bob 部落格內容資產): Total Sampled: {len(blogs)} ({b_breakdown})\n"
        leads_summary += "Recent Blog Posts:\n" + "\n".join(
            f"- {b.get('title', 'Untitled')} -> status: {b.get('status', 'N/A')} [AI Score: {b.get('ai_score', 'N/A')}]" for b in blogs[:4]
        )
    return leads_summary


def fetch_token_context(repo: BaseRepository, cutoff_date: str) -> str:
    query = repo.supabase_client.table("token_usage").select("input_tokens, output_tokens, cost_usd").gt("created_at", cutoff_date)  # 合法
    success, token_res = repo.execute_query(query, "Failed to get token usage")
    token_data: list[TokenRecordDTO] = cast(list[TokenRecordDTO], token_res.get("data", [])) if success and isinstance(token_res, dict) and token_res.get("data") else []
    total_input = sum(row.get("input_tokens", 0) or 0 for row in token_data)
    total_output = sum(row.get("output_tokens", 0) or 0 for row in token_data)
    total_cost = sum(float(row.get("cost_usd", 0.0) or 0.0) for row in token_data)
    return f"API Request Count: {len(token_data)}\nInput Tokens: {total_input}\nOutput Tokens: {total_output}\nTotal Cost: ${total_cost:.4f} USD"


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
    query = repo.supabase_client.table("archon_tasks").select("title, status, assignee").gt("updated_at", cutoff_date)  # 合法
    success, tasks_res = repo.execute_query(query, "Failed to get tasks updated")
    tasks: list[TaskRecordDTO] = cast(list[TaskRecordDTO], tasks_res.get("data", [])) if success and isinstance(tasks_res, dict) and tasks_res.get("data") else []
    tasks_summary = f"Total Tasks Active/Updated: {len(tasks)}\n"
    if tasks:
        counts: dict[str, int] = {}
        for t in tasks:
            status_key = t.get("status", "unknown")
            counts[status_key] = counts.get(status_key, 0) + 1
        tasks_summary += "Status Breakdown: " + ", ".join(f"{k}: {v}" for k, v in counts.items()) + "\n"
        tasks_summary += "Tasks List:\n" + "\n".join(f"- {t.get('title', 'N/A')} ({t.get('assignee', 'N/A')}) -> status: {t.get('status', 'N/A')}" for t in tasks[:10])
        if len(tasks) > 10:
            tasks_summary += f"\n... and {len(tasks) - 10} more tasks."
    else:
        tasks_summary += "No task status updates."
    return tasks_summary
