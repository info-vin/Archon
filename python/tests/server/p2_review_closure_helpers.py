"""Shared fixtures, seeders, and ASGI/Supabase doubles for P2 review closure tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_config import HarvesterConfig  # noqa: E402

from src.server.api_routes.internal_leads_api import router as internal_leads_router  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402


def make_job(idx: int, *, title: str = "AI Engineer") -> JobData:
    return JobData(
        title=f"{title}::j{idx}",
        company=f"Corp {idx}",
        location="台北市大安區",
        salary="月薪 80,000元",
        url=f"https://www.104.com.tw/job/r6-{idx}",
        real_id=f"r6-{idx}",
        description="Build LLM workflow automation.",
        source="104",
        keyword="AI",
    )


def make_cfg(*, max_pages: int = 1, max_total: int = 30, batch_size: int = 10) -> HarvesterConfig:
    return HarvesterConfig(
        api_url="http://testserver",
        internal_token="tok-r6",
        keywords=["AI"],
        area_codes="",
        limit=15,
        max_pages=max_pages,
        max_total=max_total,
        batch_size=batch_size,
        ingest_timeout_secs=5.0,
        delay_min=0.0,
        delay_max=0.0,
        dry_run=False,
        auto_replay=True,
    )


def seed_isolated_run(
    j_path: Path,
    *,
    day: str = "2026-12-26",
    run_id: str = "run-r6-close",
    completed_saved: int = 0,
    max_pages: int = 1,
    page1_done: int = 1,
    extra_unsent: int = 0,
) -> tuple[HarvestJournal, dict[str, Any]]:
    cfg = make_cfg(max_pages=max_pages, max_total=30)
    j = HarvestJournal(j_path)
    cfg_json = json.dumps([cfg.api_url, cfg.keywords, cfg.area_codes, cfg.limit, cfg.max_pages, cfg.max_total, cfg.batch_size])
    with j.db:
        j.db.execute("INSERT INTO runs(day, config, finished, run_id) VALUES(?,?,0,?)", (day, cfg_json, run_id))
    j.day = day
    j.run_id = run_id
    j.page("AI", 1)
    all_jobs = [make_job(i) for i in range(10 + 10 + extra_unsent)]
    for job in all_jobs:
        j.save(job)
    if page1_done:
        j.mark()

    b1_jobs = [job.model_dump(mode="json") for job in all_jobs[:10]]
    b1_pk = j.sending({"run_id": run_id, "batch_id": "b1-ok", "jobs": b1_jobs}, action="ingest")
    j.received(b1_pk, {"status": "success", "received": 10, "saved": completed_saved})

    iso_jobs = [job.model_dump(mode="json") for job in all_jobs[10:20]]
    iso_pk = j.sending({"run_id": run_id, "batch_id": "b2-iso", "jobs": iso_jobs}, action="ingest")
    cand = j.validate_isolation_candidate(run_id=run_id, batch_id="b2-iso", audit_reason="prior 503 pending")
    j.commit_isolation(
        batch_pk=cand["batch_pk"],
        day=day,
        run_id=run_id,
        batch_id="b2-iso",
        audit_reason="prior 503 pending",
        expected_urls=cand["item_urls"],
    )
    return j, {"run_id": run_id, "day": day, "iso_pk": iso_pk, "iso_batch_id": "b2-iso", "iso_jobs": iso_jobs, "all_jobs": all_jobs}


class UsageMemDB:
    """Minimal Supabase double for testing build_run_reconciliation_report."""

    def __init__(self) -> None:
        self.receipts: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.usage: list[dict[str, Any]] = []

    def table(self, name: str) -> Any:
        db = self

        class _Q:
            def __init__(self) -> None:
                self._filters: dict[str, Any] = {}
                self._range: tuple[int, int] | None = None
                self._op = "select"
                self._payload: Any = None
                self._want_count = False

            def select(self, *_a: Any, count: str | None = None) -> _Q:
                self._want_count = count == "exact"
                return self

            def insert(self, payload: Any) -> _Q:
                self._op = "insert"
                self._payload = payload
                return self

            def upsert(self, payload: Any, **_kw: Any) -> _Q:
                self._op = "upsert"
                self._payload = payload
                return self

            def update(self, payload: dict[str, Any]) -> _Q:
                self._op = "update"
                self._payload = payload
                return self

            def delete(self) -> _Q:
                self._op = "delete"
                return self

            def eq(self, k: str, v: Any) -> _Q:
                self._filters[k] = v
                return self

            def order(self, *_a: Any) -> _Q:
                return self

            def range(self, s: int, e: int) -> _Q:
                self._range = (s, e)
                return self

            def execute(self) -> Any:
                src = db.receipts if name == "lead_receipts" else db.items if name == "lead_receipt_items" else db.usage
                if self._op == "insert":
                    items_in = self._payload if isinstance(self._payload, list) else [self._payload]
                    if name == "lead_receipts":
                        for rec in items_in:
                            if any(
                                r.get("action") == rec.get("action")
                                and r.get("run_id") == rec.get("run_id")
                                and r.get("batch_id") == rec.get("batch_id")
                                for r in src
                            ):
                                raise RuntimeError("duplicate key value violates unique constraint")
                    src.extend(dict(r) for r in items_in)
                    return type("R", (), {"data": [dict(r) for r in items_in], "count": len(items_in)})()
                if self._op == "update":
                    updated = []
                    for r in src:
                        if all(r.get(k) == v for k, v in self._filters.items()):
                            r.update(self._payload)
                            updated.append(dict(r))
                    return type("R", (), {"data": updated, "count": len(updated)})()
                if self._op == "delete":
                    kept, deleted = [], []
                    for r in src:
                        if all(r.get(k) == v for k, v in self._filters.items()):
                            deleted.append(dict(r))
                        else:
                            kept.append(r)
                    src[:] = kept
                    return type("R", (), {"data": deleted, "count": len(deleted)})()
                if self._op == "upsert":
                    items_in = self._payload if isinstance(self._payload, list) else [self._payload]
                    src.extend(dict(r) for r in items_in)
                    return type("R", (), {"data": [dict(r) for r in items_in], "count": len(items_in)})()
                rows = [dict(r) for r in src if all(r.get(k) == v for k, v in self._filters.items())]
                total_cnt = len(rows) if self._want_count else None
                if self._range is not None:
                    rows = rows[self._range[0] : self._range[1] + 1]
                return type("R", (), {"data": rows, "count": total_cnt})()

        return _Q()


def make_receipt_asgi_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_leads_router, prefix="/internal")
    return app


def seed_batch_items_and_usage(
    db: UsageMemDB,
    *,
    run_id: str,
    batch_id: str,
    jobs: list[dict[str, Any]],
    saved_count: int = 0,
    failed_index: int | None = None,
    req_prefix: str = "req",
) -> None:
    """Populate realistic lead_receipt_items + token_usage rows (1 call per item + 1 batch HyDE)."""
    for i, job in enumerate(jobs):
        if failed_index is not None and i == failed_index:
            st, dec, stage = "failed", None, "layer2_llm_judge"
        elif i < saved_count:
            st, dec, stage = "saved", "A", "persist_leads"
        else:
            st, dec, stage = "rejected", "X", "layer2_llm_judge"
        db.items.append({
            "action": "ingest",
            "run_id": run_id,
            "batch_id": batch_id,
            "item_index": i,
            "source_job_url": job["url"],
            "item_status": st,
            "decision": dec,
            "stage": stage,
            "has_unknown_side_effect": False,
            "model_calls": 1,
        })
        db.usage.append({
            "id": f"u-{req_prefix}-{batch_id}-{i}",
            "request_id": f"{req_prefix}-{batch_id}-{i}",
            "run_id": run_id,
            "batch_id": batch_id,
            "item_index": i,
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "cost_usd": 0.001,
            "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
        })
    db.usage.append({
        "id": f"u-{req_prefix}-{batch_id}-hyde",
        "request_id": f"{req_prefix}-{batch_id}-hyde",
        "run_id": run_id,
        "batch_id": batch_id,
        "item_index": None,
        "input_tokens": 50,
        "output_tokens": 10,
        "total_tokens": 60,
        "cost_usd": 0.002,
        "context_type": "lead_evaluator_ALICE_HYDE_BASELINE",
    })
