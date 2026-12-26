"""Shared fixtures and seeders for P2 pending batch isolation tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_config import HarvesterConfig  # noqa: E402

from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402


def make_job(idx: int, *, title: str = "AI Engineer") -> JobData:
    return JobData(
        title=f"{title}::j{idx}",
        company=f"Corp {idx}",
        location="台北市大安區",
        salary="月薪 80,000元",
        url=f"https://www.104.com.tw/job/iso-{idx}",
        real_id=f"iso-{idx}",
        description="Build LLM workflow automation.",
        source="104",
        keyword="AI",
    )


def make_config(api_url: str = "http://testserver", *, max_total: int = 50, batch_size: int = 10) -> HarvesterConfig:
    return HarvesterConfig(
        api_url=api_url,
        internal_token="test-token",
        keywords=["AI"],
        area_codes="",
        limit=50,
        max_pages=1,
        max_total=max_total,
        batch_size=batch_size,
        ingest_timeout_secs=5.0,
        delay_min=0.0,
        delay_max=0.0,
        dry_run=False,
        auto_replay=True,
    )


def seed_20_completed_10_pending_20_unsent(
    journal_path: Path,
    *,
    day: str = "2026-12-26",
    run_id: str = "run-1226-prod",
    pending_batch_id: str = "batch-3-pending",
    saved_per_completed_batch: int = 10,
) -> tuple[HarvestJournal, dict[str, Any]]:
    cfg = make_config()
    j = HarvestJournal(journal_path)
    config_json = json.dumps(
        [cfg.api_url, cfg.keywords, cfg.area_codes, cfg.limit, cfg.max_pages, cfg.max_total, cfg.batch_size]
    )
    with j.db:
        j.db.execute(
            "INSERT INTO runs(day, config, finished, run_id) VALUES(?,?,0,?)",
            (day, config_json, run_id),
        )
    j.day = day
    j.run_id = run_id
    j.page("AI", 1)
    all_jobs = [make_job(i) for i in range(50)]
    for job in all_jobs:
        j.save(job)
    j.mark()

    # Batch 1 & 2: 20 completed
    for b_idx, start in enumerate((0, 10), start=1):
        chunk = [job.model_dump(mode="json") for job in all_jobs[start : start + 10]]
        pk = j.sending({"run_id": run_id, "batch_id": f"batch-{b_idx}-ok", "jobs": chunk}, action="ingest")
        j.received(pk, {"status": "success", "received": 10, "saved": saved_per_completed_batch})

    # Batch 3: 10 old pending (response IS NULL)
    pending_jobs = [job.model_dump(mode="json") for job in all_jobs[20:30]]
    pending_pk = j.sending({"run_id": run_id, "batch_id": pending_batch_id, "jobs": pending_jobs}, action="ingest")
    return j, {
        "run_id": run_id,
        "day": day,
        "pending_batch_pk": pending_pk,
        "pending_batch_id": pending_batch_id,
        "pending_jobs": pending_jobs,
        "all_jobs": all_jobs,
    }
