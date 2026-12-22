"""Triage DTO builder and A:B=60:40 quota helpers extracted from JobBoardService."""

from __future__ import annotations

import json
import math
import re
from typing import Any, NotRequired, TypedDict

from src.server.schemas.settings import CrawlerJobConfig
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.shared_constants import LeadStatusEnum, LeadTrackEnum

TRIAGE_LOG_SOURCE = "job_board_service_triage"


def build_triage_rejection_log(
    *,
    stage: str,
    job: JobData,
    message_tag: str | None = None,
    **extra_details: Any,
) -> dict[str, Any]:
    """Build a uniform G1 structured triage rejection log entry (DRY/SSOT)."""
    tag = message_tag or stage
    return {
        "source": TRIAGE_LOG_SOURCE,
        "level": "INFO",
        "message": f"Lead rejected [{tag}]: {job.company} - {job.title}",
        "details": {
            "stage": stage,
            "company": job.company,
            "job_title": job.title,
            "url": job.url,
            "keyword": job.keyword,
            **extra_details,
        },
    }


class LeadDataDTO(TypedDict):
    company_name: str
    job_title: str
    description_snippet: str | None
    source_job_url: str | None
    status: str
    enrichment_status: NotRequired[str | None]
    enrichment_score: NotRequired[int | None]
    identified_need: str
    location: NotRequired[str | None]
    salary: NotRequired[str | None]
    company_website: NotRequired[str | None]
    contact_name: NotRequired[str | None]
    company_employees: NotRequired[str | None]
    industry: NotRequired[str | None]
    appear_date: NotRequired[str | None]
    track: NotRequired[str | None]


def apply_ab_quota(candidates: list[tuple[JobData, LeadDataDTO, str]]) -> list[tuple[JobData, LeadDataDTO, str]]:
    """Apply A:B = 60:40 quota to qualified leads without multiplying score weights."""
    qualified_a = [c for c in candidates if c[1]["status"] == LeadStatusEnum.QUALIFIED.value and c[2] == "A"]
    qualified_b = [c for c in candidates if c[1]["status"] == LeadStatusEnum.QUALIFIED.value and c[2] == "B"]
    if not qualified_a or not qualified_b:
        return candidates

    max_b = max(1, (len(qualified_a) * 40) // 60)
    qualified_b_sorted = sorted(qualified_b, key=lambda c: c[1].get("enrichment_score") or 0, reverse=True)
    demote_urls = {c[0].url for c in qualified_b_sorted[max_b:]}
    for job, lead_data, category in candidates:
        if category == "B" and lead_data["status"] == LeadStatusEnum.QUALIFIED.value and job.url in demote_urls:
            lead_data["status"] = LeadStatusEnum.ARCHIVED.value
    return candidates


def calibrate_commute_max_penalty(
    mu_core: float,
    sigma_core: float,
    mu_far: float,
    q_min: float,
) -> float:
    """Calibrate W_max from empirical core vs far score distributions and qualification floor."""
    return max(0.0, (mu_far - mu_core) + (mu_core + sigma_core - q_min))


def estimate_commute_minutes(location: str | None, config: CrawlerJobConfig) -> float | None:
    """Map job location text to estimated commute minutes from SSOT config (0 for remote, None if missing)."""
    loc = (location or "").strip()
    if not loc:
        return None
    remote_keywords = _split_csv_lower(config.dual_track_remote_keywords)
    if any(kw in loc.lower() for kw in remote_keywords):
        return 0.0
    try:
        tier_map: dict[str, float] = json.loads(config.commute_tier_minutes_json)
    except (ValueError, TypeError):
        tier_map = {}
    core_cities = _split_csv_exact(config.david_allowed_regions)
    has_core_city = any(city in loc for city in core_cities)
    # Match outer-city / slowest tiers first so street names (e.g. 台中市中山路) never match Taipei districts.
    for region_key, minutes in sorted(tier_map.items(), key=lambda kv: float(kv[1]), reverse=True):
        if region_key in loc:
            if float(minutes) <= config.commute_comfort_minutes and not has_core_city:
                continue
            return float(minutes)
    if has_core_city:
        return config.commute_comfort_minutes
    return config.commute_comfort_minutes * 3.0


def compute_commute_adjusted_score(
    *,
    raw_score: int,
    location: str | None,
    track: str = LeadTrackEnum.BOTH.value,
    config: CrawlerJobConfig | None = None,
    w_max_override: float | None = None,
) -> int:
    """Apply continuous hinged-logistic commute penalty parameterized by CrawlerJobConfig SSOT."""
    cfg = config or CrawlerJobConfig()
    w_max = max(0.0, w_max_override if w_max_override is not None else cfg.commute_max_penalty)
    beta = cfg.commute_alice_beta if track == LeadTrackEnum.ALICE.value else 1.0
    if beta <= 0.0 or w_max <= 0.0:
        return max(0, min(100, int(raw_score)))

    minutes = estimate_commute_minutes(location, cfg)
    if minutes is None:
        penalty = cfg.commute_missing_alpha * w_max
    elif minutes <= cfg.commute_comfort_minutes:
        penalty = 0.0
    else:
        excess = minutes - cfg.commute_comfort_minutes
        logistic_factor = (2.0 / (1.0 + math.exp(-cfg.commute_decay_slope * excess))) - 1.0
        penalty = w_max * logistic_factor

    adjusted = round(raw_score - beta * penalty)
    return max(0, min(100, int(adjusted)))


def build_lead_dto(
    *,
    job: JobData,
    identified_need: str,
    confidence: float,
    similarity: float,
    track: str,
    config: CrawlerJobConfig,
) -> LeadDataDTO:
    """Build a normalized LeadDataDTO with SSOT qualification threshold and commute model."""
    raw_score = int(round(confidence * 100)) if confidence > 0 else int(round(similarity * 100))
    score = compute_commute_adjusted_score(
        raw_score=raw_score,
        location=job.location,
        track=track,
        config=config,
    )
    lead_status = (
        LeadStatusEnum.QUALIFIED.value if score >= config.lead_qualify_min_score else LeadStatusEnum.ARCHIVED.value
    )
    return {
        "company_name": job.company,
        "job_title": job.title,
        "description_snippet": job.description[:500] if job.description else None,
        "source_job_url": job.url,
        "status": lead_status,
        "enrichment_status": "completed",
        "enrichment_score": score,
        "identified_need": identified_need,
        "location": job.location,
        "salary": job.salary,
        "company_website": job.company_website,
        "contact_name": job.contact_name,
        "company_employees": job.company_employees,
        "industry": job.industry,
        "appear_date": job.appear_date,
        "track": track,
    }


def _split_csv_lower(raw: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _split_csv_exact(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _is_region_eligible(
    location_text: str,
    is_remote: bool,
    allowed_regions: tuple[str, ...],
    excluded_regions: tuple[str, ...],
) -> bool:
    """Shared DRY region eligibility check for David and Alice tracks."""
    if is_remote:
        return True
    if excluded_regions and any(r in location_text for r in excluded_regions):
        return False
    if allowed_regions:
        return any(r in location_text for r in allowed_regions)
    return True


def parse_monthly_salary_bounds(salary: str | None) -> tuple[int | None, int | None, bool]:
    """Parse 104 salary text into (min_monthly, max_monthly, is_open_ended).

    Returns (None, None, False) for negotiable, empty, or unparseable strings.
    Supports ``萬`` units, ``年薪`` (divided by 12), plain integer amounts, and ``以上`` open-ended floors.
    """
    txt = (salary or "").replace(",", "").strip()
    if not txt or "面議" in txt:
        return None, None, False
    is_annual = "年薪" in txt
    divisor = 12.0 if is_annual else 1.0
    wan_vals = [float(n) * 10000.0 / divisor for n in re.findall(r"(\d+(?:\.\d+)?)\s*萬", txt)]
    if wan_vals:
        vals = [int(round(v)) for v in wan_vals]
    else:
        raw_nums = [int(n) for n in re.findall(r"(\d{4,7})", txt)]
        vals = [int(round(n / divisor)) for n in raw_nums]
    if not vals:
        return None, None, False
    is_open = "以上" in txt and len(vals) == 1
    return min(vals), max(vals), is_open


def _evaluate_hard_filters_and_regions(
    job: JobData,
    cfg: CrawlerJobConfig,
    excluded_companies: set[str] | None = None,
) -> tuple[bool, str, bool, bool]:
    """Evaluate zero-LLM-cost hard filters and track region eligibility from SSOT settings."""
    exclude_titles = _split_csv_lower(cfg.dual_track_exclude_title_keywords)
    exclude_salaries = _split_csv_exact(cfg.dual_track_exclude_salary_keywords)
    exclude_industries = _split_csv_lower(cfg.dual_track_exclude_industry_keywords)
    title_lower = (job.title or "").lower()
    salary_text = job.salary or ""
    if any(kw in title_lower for kw in exclude_titles):
        return False, "excluded_title", False, False
    if any(kw in salary_text for kw in exclude_salaries):
        return False, "excluded_salary", False, False
    industry_haystack = f"{job.industry or ''} {job.company or ''} {job.title or ''}".lower()
    if any(kw in industry_haystack for kw in exclude_industries):
        return False, "excluded_industry", False, False

    emp_nums = [int(n) for n in re.findall(r"\d+", (job.company_employees or "").replace(",", ""))]
    if emp_nums and cfg.lead_min_employees > 0 and max(emp_nums) < cfg.lead_min_employees:
        return False, "company_too_small", False, False

    sal_lo, sal_hi, is_open = parse_monthly_salary_bounds(salary_text)
    if sal_lo is not None and sal_hi is not None:
        if is_open and cfg.lead_min_open_salary_floor > 0 and sal_lo < cfg.lead_min_open_salary_floor:
            return False, "salary_below_floor", False, False
        if not is_open and cfg.lead_min_monthly_salary_cap > 0 and sal_hi < cfg.lead_min_monthly_salary_cap:
            return False, "salary_below_cap", False, False

    remote_keywords = _split_csv_lower(cfg.dual_track_remote_keywords)
    location_text = job.location or ""
    combined_remote_text = f"{job.title or ''} {location_text} {job.description or ''}".lower()
    is_remote = any(kw in combined_remote_text for kw in remote_keywords)

    david_ok = _is_region_eligible(
        location_text, is_remote, _split_csv_exact(cfg.david_allowed_regions), _split_csv_exact(cfg.david_excluded_regions)
    )
    alice_ok = _is_region_eligible(
        location_text, is_remote, _split_csv_exact(cfg.alice_allowed_regions), _split_csv_exact(cfg.alice_excluded_regions)
    )
    if location_text.strip() and not david_ok and not alice_ok:
        return False, "out_of_region", False, False

    company_key = (job.company or "").strip().lower()
    if excluded_companies and company_key in excluded_companies and not alice_ok:
        return False, "excluded_company", False, False
    return True, "", david_ok, alice_ok


def check_pre_llm_hard_filters(
    job: JobData,
    config: CrawlerJobConfig | None = None,
    excluded_companies: set[str] | None = None,
) -> tuple[bool, str]:
    """Return (True, '') if job passes zero-false-negative pre-LLM hard filters."""
    ok, reason, _, _ = _evaluate_hard_filters_and_regions(
        job,
        config or CrawlerJobConfig(),
        excluded_companies=excluded_companies,
    )
    return ok, reason


def detect_title_inflation_warning(
    title: str,
    employees: str | None,
    salary: str | None,
    config: CrawlerJobConfig | None = None,
) -> str | None:
    """Warn when a senior/architect title appears alongside small headcount or sub-market monthly salary."""
    cfg = config or CrawlerJobConfig()
    title_lower = (title or "").lower()
    if not any(kw in title_lower for kw in _split_csv_lower(cfg.david_senior_title_keywords)):
        return None
    emp_nums = [int(n) for n in re.findall(r"\d+", (employees or "").replace(",", ""))]
    if emp_nums and max(emp_nums) < cfg.david_title_inflation_min_employees:
        return f"⚠️ 規模與高階頭銜落差警示（規模 {employees}，建議先核實資本額與實際職責）"
    sal_text = salary or ""
    sal_lo, _, _ = parse_monthly_salary_bounds(sal_text)
    if sal_lo is not None and sal_lo < cfg.david_title_inflation_min_salary:
        return f"⚠️ 薪資與高階頭銜落差警示（{sal_text}，建議先核實實際薪資帶）"
    return None


def classify_dual_track(
    job: JobData,
    category: str,
    config: CrawlerJobConfig | None = None,
    judge_reason: str = "",
    excluded_companies: set[str] | None = None,
) -> str:
    """Classify a 104 job into dual-track targets using CrawlerJobConfig SSOT settings."""
    cfg = config or CrawlerJobConfig()
    hard_ok, _, david_region_ok, alice_region_ok = _evaluate_hard_filters_and_regions(job, cfg)
    if not hard_ok:
        return LeadTrackEnum.REJECTED.value

    reason_excluded_kws = _split_csv_lower(cfg.david_exclude_reason_keywords)
    content_excluded_kws = _split_csv_lower(cfg.david_exclude_content_keywords)
    david_haystack = f"{job.company} {job.title} {job.industry or ''} {job.description_full or job.description or ''}".lower()
    company_key = (job.company or "").strip().lower()
    david_blocked = (
        bool(excluded_companies and company_key in excluded_companies)
        or any(kw in david_haystack for kw in content_excluded_kws)
    )
    alice_eligible = (category in ("A", "B")) and alice_region_ok
    is_c_excluded_for_david = category == "C" and any(
        kw in (judge_reason or "").lower() for kw in reason_excluded_kws
    )

    if david_region_ok and not david_blocked and alice_eligible:
        return LeadTrackEnum.BOTH.value
    if david_region_ok and not david_blocked and category != "X" and not is_c_excluded_for_david:
        return LeadTrackEnum.DAVID.value
    if alice_eligible:
        return LeadTrackEnum.ALICE.value
    return LeadTrackEnum.REJECTED.value
