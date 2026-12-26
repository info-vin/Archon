"""Shared in-memory Supabase double and seed builders for P2 reconciliation tests."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.server.api_routes.internal_api import router as internal_router  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402


def create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


class ConflictErr(Exception):
    def __init__(self, msg: str = "duplicate") -> None:
        super().__init__(msg)
        self.code = "23505"


class InMemoryTable:
    def __init__(self, db: InMemorySupabase, name: str) -> None:
        self.db = db
        self.name = name
        self._op = "select"
        self._payload: Any = None
        self._filters: dict[str, Any] = {}
        self._in_filters: dict[str, set[Any]] = {}
        self._contains_filters: dict[str, dict[str, Any]] = {}
        self._orders: list[str] = []
        self._range: tuple[int, int] | None = None

    def select(self, *_args: Any) -> InMemoryTable:
        self._op = "select"
        return self

    def insert(self, payload: Any) -> InMemoryTable:
        self._op = "insert"
        self._payload = payload
        return self

    def upsert(self, payload: Any, **_kwargs: Any) -> InMemoryTable:
        self._op = "upsert"
        self._payload = payload
        return self

    def update(self, payload: dict[str, Any]) -> InMemoryTable:
        self._op = "update"
        self._payload = dict(payload)
        return self

    def delete(self) -> InMemoryTable:
        self._op = "delete"
        return self

    def eq(self, col: str, val: Any) -> InMemoryTable:
        self._filters[col] = val
        return self

    def in_(self, col: str, vals: list[Any]) -> InMemoryTable:
        self._in_filters[col] = set(vals)
        return self

    def contains(self, col: str, val: dict[str, Any]) -> InMemoryTable:
        self._contains_filters[col] = dict(val)
        return self

    def ilike(self, *_args: Any, **_kwargs: Any) -> InMemoryTable:
        return self

    def order(self, col: str, *_args: Any, **_kwargs: Any) -> InMemoryTable:
        self._orders.append(col)
        return self

    def limit(self, *_args: Any, **_kwargs: Any) -> InMemoryTable:
        return self

    def range(self, start: int, end: int) -> InMemoryTable:
        self._range = (start, end)
        return self

    def _apply_orders(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ordered = list(rows)
        for col in reversed(self._orders):
            ordered.sort(
                key=lambda r, c=col: (
                    r.get(c) is None,
                    0 if isinstance(r.get(c), (int, float)) else 1,
                    r.get(c) if isinstance(r.get(c), (int, float)) else str(r.get(c) or ""),
                )
            )
        return ordered

    def _slice_response(self, rows: list[dict[str, Any]]) -> SimpleNamespace:
        ordered = self._apply_orders(rows)
        total = len(ordered)
        if self._range is None:
            sliced = ordered
        else:
            start, end = self._range
            if self.db.server_page_limit is not None:
                end = min(end, start + self.db.server_page_limit - 1)
            sliced = ordered[start : end + 1]
        count = total if self.db.return_exact_count else None
        return SimpleNamespace(data=sliced, count=count)

    def execute(self) -> SimpleNamespace:
        if self.name == "lead_receipts":
            return self._exec_receipts()
        if self.name == "lead_receipt_items":
            return self._exec_items()
        if self.name == "leads":
            return self._exec_leads()
        if self.name == "token_usage":
            return self._exec_token_usage()
        if self.name == "archon_logs":
            if self._op == "insert":
                rows = self._payload if isinstance(self._payload, list) else [self._payload]
                self.db.archon_logs.extend(dict(r) for r in rows)
                return SimpleNamespace(data=rows)
            if self._op == "delete":
                kept = []
                for r in self.db.archon_logs:
                    match_eq = all(r.get(k) == v for k, v in self._filters.items())
                    match_contains = all(
                        isinstance(r.get(k), dict) and all(r[k].get(ck) == cv for ck, cv in cdict.items())
                        for k, cdict in self._contains_filters.items()
                    )
                    if not (match_eq and match_contains):
                        kept.append(r)
                self.db.archon_logs = kept
                return SimpleNamespace(data=[])
            return self._slice_response(list(self.db.archon_logs))
        return SimpleNamespace(data=[])

    def _exec_receipts(self) -> SimpleNamespace:
        if self._op == "insert":
            key = (self._payload["action"], self._payload["run_id"], self._payload["batch_id"])
            if key in self.db.receipts:
                raise ConflictErr()
            self.db.receipts[key] = dict(self._payload)
            return SimpleNamespace(data=[dict(self._payload)])
        if self._op == "update":
            key = (self._filters["action"], self._filters["run_id"], self._filters["batch_id"])
            row = self.db.receipts.get(key)
            if not row or ("status" in self._filters and row.get("status") != self._filters["status"]):
                return SimpleNamespace(data=[])
            row.update(self._payload)
            return SimpleNamespace(data=[dict(row)])
        if self._op == "delete":
            del_keys = [k for k, r in self.db.receipts.items() if all(r.get(fk) == fv for fk, fv in self._filters.items())]
            for k in del_keys:
                del self.db.receipts[k]
            return SimpleNamespace(data=[])
        if "action" in self._filters and "batch_id" in self._filters:
            key = (self._filters["action"], self._filters["run_id"], self._filters["batch_id"])
            row = self.db.receipts.get(key)
            return SimpleNamespace(data=[dict(row)] if row else [])
        rows = [
            dict(r)
            for r in self.db.receipts.values()
            if all(r.get(k) == v for k, v in self._filters.items())
        ]
        return self._slice_response(rows)

    def _exec_items(self) -> SimpleNamespace:
        if self._op in ("insert", "upsert"):
            rows = self._payload if isinstance(self._payload, list) else [self._payload]
            for r in rows:
                key = (r["action"], r["run_id"], r["batch_id"], r["item_index"])
                self.db.receipt_items[key] = dict(r)
            return SimpleNamespace(data=rows)
        if self._op == "delete":
            del_keys = [k for k, r in self.db.receipt_items.items() if all(r.get(fk) == fv for fk, fv in self._filters.items())]
            for k in del_keys:
                del self.db.receipt_items[k]
            return SimpleNamespace(data=[])
        rows = [
            dict(r)
            for r in self.db.receipt_items.values()
            if all(r.get(k) == v for k, v in self._filters.items())
        ]
        if not self._orders:
            rows.sort(key=lambda r: (r["batch_id"], r["item_index"]))
        return self._slice_response(rows)

    def _exec_leads(self) -> SimpleNamespace:
        if self._op == "insert":
            if self.db.fail_lead_insert:
                raise RuntimeError("simulated DB insert timeout")
            rows = self._payload if isinstance(self._payload, list) else [self._payload]
            inserted = []
            for r in rows:
                url = r.get("source_job_url")
                if url and any(existing.get("source_job_url") == url for existing in self.db.leads):
                    raise ConflictErr("duplicate source_job_url")
                row = {"id": f"00000000-0000-0000-0000-{len(self.db.leads) + 1:012d}", **r}
                self.db.leads.append(row)
                inserted.append(dict(row))
            return SimpleNamespace(data=inserted)
        if self._op == "delete":
            urls = self._in_filters.get("source_job_url")
            if urls is not None:
                self.db.leads = [r for r in self.db.leads if r.get("source_job_url") not in urls]
            return SimpleNamespace(data=[])
        if self._op == "select":
            urls = self._in_filters.get("source_job_url")
            if urls is not None:
                return SimpleNamespace(
                    data=[{"source_job_url": r["source_job_url"]} for r in self.db.leads if r.get("source_job_url") in urls]
                )
            return self._slice_response(list(self.db.leads))
        return SimpleNamespace(data=[])

    def _exec_token_usage(self) -> SimpleNamespace:
        if self._op == "insert":
            rows = self._payload if isinstance(self._payload, list) else [self._payload]
            inserted = []
            for r in rows:
                row = dict(r)
                row.setdefault("id", f"tu-{len(self.db.token_usage) + 1}")
                self.db.token_usage.append(row)
                inserted.append(dict(row))
            return SimpleNamespace(data=inserted)
        if self._op == "delete":
            self.db.token_usage = [
                r for r in self.db.token_usage if not all(r.get(fk) == fv for fk, fv in self._filters.items())
            ]
            return SimpleNamespace(data=[])
        rows = [
            dict(r)
            for r in self.db.token_usage
            if all(r.get(k) == v for k, v in self._filters.items())
            and all(r.get(ik) in ivs for ik, ivs in self._in_filters.items())
        ]
        return self._slice_response(rows)


class InMemorySupabase:
    def __init__(self, *, server_page_limit: int | None = None, return_exact_count: bool = False) -> None:
        self.receipts: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.receipt_items: dict[tuple[str, str, str, int], dict[str, Any]] = {}
        self.leads: list[dict[str, Any]] = []
        self.token_usage: list[dict[str, Any]] = []
        self.archon_logs: list[dict[str, Any]] = []
        self.fail_lead_insert: bool = False
        self.server_page_limit: int | None = server_page_limit
        self.return_exact_count: bool = return_exact_count

    def table(self, name: str) -> InMemoryTable:
        return InMemoryTable(self, name)


def make_job(idx: int, *, title: str = "AI Automation Engineer", company: str | None = None) -> JobData:
    return JobData(
        title=title,
        company=company or f"Corp {idx}",
        location="台北市大安區",
        salary="月薪 80,000元",
        url=f"https://www.104.com.tw/job/j{idx}",
        real_id=f"j{idx}",
        description="Build LLM agents and workflow automation.",
        source="104",
        keyword="AI",
    )


def make_harvester_config() -> SimpleNamespace:
    return SimpleNamespace(
        api_url="http://testserver",
        internal_token="test-only",
        keywords=["AI"],
        area_codes="",
        limit=30,
        max_pages=1,
        max_total=30,
        batch_size=10,
        ingest_timeout_secs=5.0,
        delay_min=0.0,
        delay_max=0.0,
        dry_run=False,
        auto_replay=True,
        max_replay_retries=1,
    )
