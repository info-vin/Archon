"""Configuration, constants, and path/credential loaders for the 104 edge harvester."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from scripts.harvester_schedule_ssot import (
    DEFAULT_DISPATCH_REF,
    DEFAULT_HF_READY_SETTLE_SECS,
    DEFAULT_SHUTDOWN_CUTOFF_TAIPEI,
    DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS,
    parse_hhmm,
    validate_finite_nonneg_float,
)
from src.server.schemas.settings import CrawlerJobConfig

MAX_INGEST_BATCH_SIZE = 100
DEFAULT_INGEST_BATCH_SIZE = 10
DEFAULT_INGEST_TIMEOUT_SECS = 180.0
DEFAULT_HEALTH_WAIT_TIMEOUT_SECS = 1800.0
DEFAULT_HEALTH_BASE_DELAY_SECS = 5.0
DEFAULT_HEALTH_MAX_DELAY_SECS = 60.0
TRANSIENT_HTTP_STATUSES = frozenset({502, 503, 504})
DEFAULT_INGEST_RETRY_DELAYS = (15.0, 30.0, 45.0)
EXIT_COMPLETED_WITH_FAILURES = 4
EXIT_COMPLETED_WITH_PENDING_AUDIT = 5
EXIT_COMPLETED_WITH_FAILURES_AND_PENDING_AUDIT = 6
EXIT_UNFINISHED_PAGES_WITH_PENDING_AUDIT = 7


def load_api_credentials() -> tuple[str, str]:
    api_url = (os.getenv("ARCHON_API_URL") or "").strip()
    internal_token = (os.getenv("ARCHON_INTERNAL_TOKEN") or "").strip()
    if not api_url or not internal_token:
        raise RuntimeError("ARCHON_API_URL and ARCHON_INTERNAL_TOKEN must be set.")
    return api_url, internal_token


def resolve_journal_path(journal_arg: str | None) -> Path:
    if journal_arg and journal_arg.strip():
        return Path(journal_arg.strip())
    state_dir = (os.getenv("HARVESTER_STATE_DIR") or "").strip()
    if not state_dir:
        raise RuntimeError("Provide --journal or set HARVESTER_STATE_DIR.")
    return Path(state_dir) / "harvest.sqlite3"


@dataclass(frozen=True)
class HarvesterConfig:
    """Validated runtime configuration for the stateless 104 edge harvester."""

    api_url: str
    internal_token: str
    keywords: list[str]
    area_codes: str
    limit: int
    max_pages: int
    max_total: int
    batch_size: int
    ingest_timeout_secs: float
    delay_min: float
    delay_max: float
    dry_run: bool
    log_file: str | None = None
    auto_replay: bool = False
    require_hf_restart: bool = False
    hf_ready_settle_secs: float = 0.0
    shutdown_cutoff_taipei: str | None = None
    shutdown_safety_margin_secs: float = DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS
    github_dispatch_token: str | None = None
    github_dispatch_ref: str = DEFAULT_DISPATCH_REF


def env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    return validate_finite_nonneg_float(name, float(raw))


def env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    raise ValueError(f"{name} must be a boolean (true/false/1/0), got {raw!r}")


def env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    return int(raw) if raw else default


def load_harvester_config(
    *,
    dry_run: bool = False,
    keywords_arg: str | None = None,
    area_codes_arg: str | None = None,
    limit: int | None = None,
    max_pages: int | None = None,
    max_total: int | None = None,
    batch_size: int | None = None,
    ingest_timeout_secs: float | None = None,
    delay_min: float | None = None,
    delay_max: float | None = None,
    log_file: str | None = None,
) -> HarvesterConfig:
    """Load and validate harvester settings from CLI args, env vars, and CrawlerJobConfig SSOT."""
    ssot = CrawlerJobConfig()
    api_url = (os.getenv("ARCHON_API_URL") or "").strip()
    internal_token = (os.getenv("ARCHON_INTERNAL_TOKEN") or "").strip()

    if not dry_run and (not api_url or not internal_token):
        raise RuntimeError(
            "ARCHON_API_URL and ARCHON_INTERNAL_TOKEN must be set unless --dry-run is enabled."
        )

    raw_keywords = (
        keywords_arg
        if keywords_arg is not None
        else (os.getenv("GROK_HARVESTER_KEYWORDS") or os.getenv("CRAWLER_JOB_KEYWORDS") or "")
    )
    keywords = [kw.strip() for kw in raw_keywords.split(",") if kw.strip()]
    if not keywords:
        raise RuntimeError(
            "No keywords provided via --keywords, GROK_HARVESTER_KEYWORDS, or CRAWLER_JOB_KEYWORDS."
        )

    eff_batch_size = (
        batch_size if batch_size is not None else env_int("HARVESTER_BATCH_SIZE", DEFAULT_INGEST_BATCH_SIZE)
    )
    if eff_batch_size < 1 or eff_batch_size > MAX_INGEST_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_INGEST_BATCH_SIZE}")

    eff_limit = limit if limit is not None else env_int("HARVESTER_LIMIT", ssot.crawler_job_limit)
    eff_max_pages = max_pages if max_pages is not None else env_int("HARVESTER_MAX_PAGES", ssot.crawler_max_pages)
    eff_ingest_timeout = (
        ingest_timeout_secs
        if ingest_timeout_secs is not None
        else env_float("HARVESTER_INGEST_TIMEOUT_SECS", DEFAULT_INGEST_TIMEOUT_SECS)
    )
    if validate_finite_nonneg_float("ingest_timeout_secs", eff_ingest_timeout) <= 0:
        raise ValueError("ingest_timeout_secs must be > 0")

    area_codes = (
        area_codes_arg
        if area_codes_arg is not None
        else (os.getenv("CRAWLER_104_AREA_CODES") or ssot.crawler_104_area_codes)
    ).strip()
    eff_delay_min = (
        delay_min if delay_min is not None else env_float("CRAWLER_WAF_DELAY_MIN", ssot.crawler_waf_delay_min)
    )
    eff_delay_max = (
        delay_max if delay_max is not None else env_float("CRAWLER_WAF_DELAY_MAX", ssot.crawler_waf_delay_max)
    )
    validate_finite_nonneg_float("delay_min", eff_delay_min)
    validate_finite_nonneg_float("delay_max", eff_delay_max)
    if eff_delay_max < eff_delay_min:
        raise ValueError("delay_min must be >= 0 and delay_max must be >= delay_min")

    derived_max_total = len(keywords) * max(1, eff_limit) * max(1, eff_max_pages)
    eff_max_total = max_total if max_total is not None else env_int("HARVESTER_MAX_TOTAL_JOBS", derived_max_total)

    require_hf_restart = env_bool("HARVESTER_REQUIRE_HF_RESTART", False)
    hf_ready_settle_secs = validate_finite_nonneg_float(
        "HARVESTER_HF_READY_SETTLE_SECS",
        env_float("HARVESTER_HF_READY_SETTLE_SECS", DEFAULT_HF_READY_SETTLE_SECS if require_hf_restart else 0.0),
    )
    if require_hf_restart and hf_ready_settle_secs < DEFAULT_HF_READY_SETTLE_SECS:
        raise ValueError(
            f"HARVESTER_HF_READY_SETTLE_SECS must be >= {DEFAULT_HF_READY_SETTLE_SECS:.0f} when HARVESTER_REQUIRE_HF_RESTART is enabled"
        )
    raw_cutoff = (os.getenv("HARVESTER_SHUTDOWN_CUTOFF_TAIPEI") or "").strip()
    shutdown_cutoff_taipei = (
        raw_cutoff
        if raw_cutoff
        else (DEFAULT_SHUTDOWN_CUTOFF_TAIPEI if (require_hf_restart or hf_ready_settle_secs > 0) else None)
    )
    if shutdown_cutoff_taipei is not None:
        parse_hhmm(shutdown_cutoff_taipei)
    shutdown_safety_margin_secs = validate_finite_nonneg_float(
        "HARVESTER_SHUTDOWN_SAFETY_MARGIN_SECS",
        env_float("HARVESTER_SHUTDOWN_SAFETY_MARGIN_SECS", DEFAULT_SHUTDOWN_SAFETY_MARGIN_SECS),
    )

    github_dispatch_token = (os.getenv("GITHUB_DISPATCH_TOKEN") or "").strip() or None
    github_dispatch_ref = (os.getenv("GITHUB_DISPATCH_REF") or "").strip() or DEFAULT_DISPATCH_REF

    return HarvesterConfig(
        api_url=api_url,
        internal_token=internal_token,
        keywords=keywords,
        area_codes=area_codes,
        limit=max(1, eff_limit),
        max_pages=max(1, eff_max_pages),
        max_total=max(1, eff_max_total),
        batch_size=eff_batch_size,
        ingest_timeout_secs=eff_ingest_timeout,
        delay_min=eff_delay_min,
        delay_max=eff_delay_max,
        dry_run=dry_run,
        log_file=log_file,
        auto_replay=env_bool("HARVESTER_AUTO_REPLAY", False),
        require_hf_restart=require_hf_restart,
        hf_ready_settle_secs=hf_ready_settle_secs,
        shutdown_cutoff_taipei=shutdown_cutoff_taipei,
        shutdown_safety_margin_secs=shutdown_safety_margin_secs,
        github_dispatch_token=github_dispatch_token,
        github_dispatch_ref=github_dispatch_ref,
    )
