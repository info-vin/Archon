"""Deterministic fact extraction, company alias normalization, and causality checks for executive reports."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .company_aliases import (
    _alias_matches_text as _alias_matches_text,
)
from .company_aliases import (
    _clean_text as _clean_text,
)
from .company_aliases import (
    canonical_company_key as canonical_company_key,
)
from .company_aliases import (
    count_unique_companies as count_unique_companies,
)
from .company_aliases import (
    extract_company_aliases as extract_company_aliases,
)
from .company_aliases import (
    extract_lead_company_groups as extract_lead_company_groups,
)
from .company_aliases import (
    extract_short_company_names as extract_short_company_names,
)
from .company_aliases import (
    report_mentions_listed_company as report_mentions_listed_company,
)

_HYPOTHESIS_RE = re.compile(
    r"(?:假設|推測|推估|待驗證|待查證|待確認|仍待確認|是否|尚未證實|無法證明|無法推論|無法據此|不代表|"
    r"並非.{0,12}(?:導致|造成|阻斷|受阻)|未造成|未阻斷|未全面中斷|不構成因果)"
)
_ASSERTIVE_CAUSAL_RE = re.compile(
    r"(?:導致|造成|引發|致使|使得|拖累|阻斷|受阻|中斷|迫使|因而|受限於|源於|歸因於|肇因於|"
    r"遭.{0,12}(?:封鎖|阻擋|限流|拒絕)|被.{0,12}(?:封鎖|阻擋|限流)|"
    r"進而(?:導致|造成|使)|(?:因|由於).{1,25}(?:下降|下滑|減少|歸零|受阻|阻斷|中斷|封鎖|限流|受限))"
)
_ERROR_MENTION_RE = re.compile(
    r"(?:403|429|WAF|限流|封鎖|阻擋|爬蟲(?:阻塞|異常|受阻|中斷|封鎖|限流)|採集阻塞|請求異常)",
    re.IGNORECASE,
)
_FREQ_CLAIM_RE = re.compile(r"(?:請求過頻|請求頻率過高|過於頻繁|高頻請求|頻繁抓取)")
_OUTREACH_EFFECT_RE = re.compile(r"(?:外聯|contacted|聯絡數|推進數|開發受阻|外聯受阻|外聯下降|外聯歸零|外聯中斷)", re.IGNORECASE)
_COST_DROP_RE = re.compile(r"(?:成本下降|費用下降|花費下降|成本降低|費用減少|支出下降|成本下滑)")
_SAMPLE_QUALIFIER_RE = re.compile(r"(?:Top\s*\d+|前\s*\d+|樣本|抽樣|精選|展示|優先|列舉|其中)", re.IGNORECASE)


@dataclass
class ParsedContextFacts:
    pool_records: int | None = None
    pool_unique_companies: int | None = None
    pool_sample_shown: int | None = None
    window_qualified_records: int | None = None
    window_qualified_unique: int | None = None
    prev_qualified_records: int | None = None
    contacted_new_only: bool = False
    single_error_events: list[str] = field(default_factory=list)
    post_error_qualified_count: int = 0
    pre_error_company_groups: list[list[str]] = field(default_factory=list)


def _opt_int(raw: str) -> int | None:
    return int(raw) if raw.isdigit() else None


def parse_context_facts(context_text: str) -> ParsedContextFacts:
    """Parse structured fact markers from report_context text for deterministic auditing."""
    ctx = _clean_text(context_text)
    facts = ParsedContextFacts()
    if m := re.search(r"FACT_POOL_QUALIFIED:\s*records=(\d+),\s*unique_companies=(\d+|unknown),\s*sample_shown=(\d+)", ctx):
        facts.pool_records, facts.pool_unique_companies, facts.pool_sample_shown = int(m.group(1)), _opt_int(m.group(2)), int(m.group(3))
    if m := re.search(r"FACT_WINDOW_QUALIFIED:\s*records=(\d+),\s*unique_companies=(\d+|unknown),\s*prev_records=(\d+)", ctx):
        facts.window_qualified_records, facts.window_qualified_unique, facts.prev_qualified_records = int(m.group(1)), _opt_int(m.group(2)), int(m.group(3))
    if "FACT_CONTACTED_SCOPE: new_leads_created_in_window_status_only" in ctx:
        facts.contacted_new_only = True
    if m := re.search(r"FACT_TIMELINE_ERROR:\s*event=([^|]+)\|count=(\d+)\|post_qualified=(\d+)\|pre_companies=([^\n]*)", ctx):
        if int(m.group(2)) == 1:
            facts.single_error_events.append(m.group(1).strip())
        facts.post_error_qualified_count = int(m.group(3))
        pre_raw = m.group(4).strip()
        if pre_raw and pre_raw != "none":
            for comp in pre_raw.split(";;"):
                if aliases := extract_company_aliases(comp):
                    facts.pre_error_company_groups.append(aliases)
    return facts


def _check_table_row_contradictions(text: str, facts: ParsedContextFacts) -> list[str]:
    """Detect pool-sample and record-vs-company contradictions inside Markdown pipe table rows."""
    issues: list[str] = []
    for line in text.splitlines():
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        label, actual = cells[0], cells[1]
        if (
            facts.pool_records is not None
            and facts.pool_sample_shown is not None
            and (facts.pool_unique_companies is None or facts.pool_unique_companies > facts.pool_sample_shown)
            and facts.pool_records > facts.pool_sample_shown
        ):
            n = facts.pool_sample_shown
            if re.search(r"(?:庫存|潛客池|待跟進.*潛客|Active Qualified)", label, re.IGNORECASE) and not _SAMPLE_QUALIFIER_RE.search(label):
                if re.fullmatch(rf"{n}\s*(?:家|筆)?", actual):
                    uniq_str = f"{facts.pool_unique_companies} 家" if facts.pool_unique_companies is not None else "未知家數"
                    issues.append(f"數據口徑矛盾：表格將 Top {n} 展示樣本誤填為全量庫存（實為 {facts.pool_records} 筆／{uniq_str}）")
        if (
            facts.window_qualified_records is not None
            and facts.window_qualified_unique is not None
            and facts.window_qualified_records != facts.window_qualified_unique
        ):
            rec, uniq = facts.window_qualified_records, facts.window_qualified_unique
            is_company_metric = bool(re.search(r"(?:家|企業|公司)", label))
            is_window_qualified = bool(re.search(r"(?:初篩|qualified|合格|潛客|商機)", label, re.IGNORECASE)) and not re.search(r"(?:庫存|全量|池)", label)
            if is_company_metric and is_window_qualified and re.fullmatch(rf"{rec}\s*家?", actual):
                issues.append(f"數據單位矛盾：表格以公司家數欄位填入職缺筆數 {rec}（本期 qualified 實為 {rec} 筆／{uniq} 家不重複企業）")
    return issues


def check_deterministic_fact_contradictions(report_text: str, context_text: str) -> list[str]:
    """Return concrete deterministic contradiction reasons that L2 high scores must NEVER override."""
    text = _clean_text(report_text)
    facts = parse_context_facts(context_text)
    contradictions: list[str] = _check_table_row_contradictions(text, facts)

    if (
        facts.pool_records is not None
        and facts.pool_sample_shown is not None
        and (facts.pool_unique_companies is None or facts.pool_unique_companies > facts.pool_sample_shown)
        and facts.pool_records > facts.pool_sample_shown
    ):
        n = facts.pool_sample_shown
        pat = re.compile(
            rf"(?:庫存|總庫存|待跟進(?:高意向)?潛客(?:庫存)?|合格潛客(?:總數|庫存|池)|總計|共有|僅有|僅剩|共)"
            rf"\s*(?:達|為|有|約|計|剩|餘|維持|停留在|目前達|目前為|累積達)?\s*{n}\s*(?:家|筆)"
        )
        for m in pat.finditer(text):
            if not _SAMPLE_QUALIFIER_RE.search(text[max(0, m.start() - 16) : min(len(text), m.end() + 16)]):
                uniq_str = f"{facts.pool_unique_companies} 家不重複企業" if facts.pool_unique_companies is not None else "未知家數"
                contradictions.append(f"數據口徑矛盾：將 Top {n} 展示樣本誤寫為全量庫存（實為 {facts.pool_records} 筆／{uniq_str}）")
                break

    if (
        facts.window_qualified_records is not None
        and facts.window_qualified_unique is not None
        and facts.window_qualified_records != facts.window_qualified_unique
    ):
        rec, uniq = facts.window_qualified_records, facts.window_qualified_unique
        pool_ref_re = re.compile(rf"(?:全量|庫存|池|{facts.pool_records}\s*筆)") if facts.pool_unique_companies == rec and facts.pool_records is not None else None
        for m in re.finditer(rf"(?<!\d){rec}\s*家", text):
            if pool_ref_re is not None and pool_ref_re.search(text[max(0, m.start() - 20) : min(len(text), m.end() + 20)]):
                continue
            contradictions.append(f"數據單位矛盾：本期 qualified 為 {rec} 筆（{uniq} 家不重複企業），不可寫作 {rec} 家")
            break
        if facts.prev_qualified_records and facts.prev_qualified_records > 0:
            pct = int(round(((rec - facts.prev_qualified_records) / facts.prev_qualified_records) * 100))
            pct_str = f"+{pct}%" if pct > 0 else f"{pct}%"
            if re.search(rf"(?:企業(?:家)?數|公司(?:家)?數|家數).{{0,16}}{re.escape(pct_str)}", text):
                contradictions.append(f"增幅口徑矛盾：{pct_str} 僅為職缺筆數變化（{rec} 筆 vs 前期 {facts.prev_qualified_records} 筆），不可標為企業家數增幅")

    if facts.contacted_new_only and re.search(r"(?:全部外聯活動|所有外聯活動|全體外聯|整體外聯活動)\s*(?:僅|只有|為)\s*\d+", text):
        contradictions.append("指標口徑矛盾：contacted 僅代表本期新增名單目前狀態，不可冒充全部外聯活動")

    has_timeline = bool(facts.single_error_events or facts.post_error_qualified_count > 0 or facts.pre_error_company_groups)
    for sent in (s.strip() for s in re.split(r"[。\n；;!?！？]+", text) if s.strip()):
        if _HYPOTHESIS_RE.search(sent) or not _ERROR_MENTION_RE.search(sent) or not _ASSERTIVE_CAUSAL_RE.search(sent):
            continue
        if facts.single_error_events and _FREQ_CLAIM_RE.search(sent):
            contradictions.append("因果證據不足：單次異常日誌未包含請求頻率數據，不得將「請求過頻」陳述為既定事實")
        if facts.pre_error_company_groups and any(_alias_matches_text(a, sent, group_aliases=grp) for grp in facts.pre_error_company_groups for a in grp):
            if re.search(r"(?:阻斷|受阻|中斷|未能入庫|無法入庫|被擋|阻擋)", sent):
                contradictions.append("時序因果矛盾：相關企業在異常事件發生前已入庫，不得聲稱該異常阻斷其入庫")
        if facts.post_error_qualified_count > 0 and re.search(r"(?:採集|爬蟲|入庫|名單開發).{0,12}(?:全面中斷|停擺|阻斷)", sent):
            contradictions.append(f"時序因果矛盾：異常事件後仍新增 {facts.post_error_qualified_count} 筆 qualified，採集並未全面阻斷")
        if has_timeline and _OUTREACH_EFFECT_RE.search(sent):
            contradictions.append("跨領域因果無據：缺乏證據支持爬蟲／HTTP 異常直接導致外聯數下降、受限或中斷")
        if has_timeline and _COST_DROP_RE.search(sent):
            contradictions.append("跨領域因果無據：缺乏證據支持爬蟲／HTTP 異常直接導致成本下降")

    return list(dict.fromkeys(contradictions))


def parse_iso_utc(raw: str | None) -> datetime | None:
    """Parse an ISO timestamp string to timezone-aware UTC datetime."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        return None


def build_timeline_causality_section(leads: list[dict[str, Any]], logs: list[dict[str, Any]]) -> str:
    """Build chronological error-vs-lead facts to ground generation, L2 judge, and rewrites."""
    error_logs = [lg for lg in logs if isinstance(lg, dict) and _ERROR_MENTION_RE.search(f"{lg.get('source', '')} {lg.get('message', '')}")]
    if not error_logs:
        return ""
    grouped: dict[tuple[str, str], list[datetime]] = {}
    for lg in error_logs:
        if (dt := parse_iso_utc(lg.get("created_at"))) is not None:
            grouped.setdefault((str(lg.get("source") or "system"), str(lg.get("message") or "").split("\n")[0].strip()[:80]), []).append(dt)
    if not grouped:
        return ""
    parsed_events = sorted(((min(dts), f"{s}: {m}", len(dts)) for (s, m), dts in grouped.items()), key=lambda x: x[0])
    lines = ["### 🔍 時序與因果邊界 (Timeline & Causality Facts)"]
    for err_dt, label, count in parsed_events[:3]:
        pre_companies: list[str] = []
        post_qualified = 0
        for ld in leads:
            ld_dt = parse_iso_utc(ld.get("created_at"))
            if ld_dt is None or str(ld.get("status") or "").lower() != "qualified":
                continue
            if ld_dt < err_dt:
                if (cname := str(ld.get("company_name") or "").strip()) and cname not in pre_companies:
                    pre_companies.append(cname)
            elif ld_dt > err_dt:
                post_qualified += 1
        pre_str = ";;".join(pre_companies[:10]) if pre_companies else "none"
        lines.append(f"- 異常事件 `{label}` @ {err_dt.isoformat()}（共 {count} 次）：事件前已入庫合格名單 {len(pre_companies)} 家；事件後仍新增 {post_qualified} 筆 qualified。")
        lines.append(f"FACT_TIMELINE_ERROR: event={label}|count={count}|post_qualified={post_qualified}|pre_companies={pre_str}")
    lines.append("- 證據約束：日誌僅代表事件發生時間與狀態碼，無請求頻率統計；未經證實推論須標示為「待驗證假設」，不得寫作既定因果事實。")
    return "\n".join(lines)
