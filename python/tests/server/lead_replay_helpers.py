"""Shared test doubles and helpers for P2.1-B lead receipt & safe replay tests."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.server.api_routes.internal_api import router as internal_router  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler  # noqa: E402


def create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


def sample_job(url: str = "https://www.104.com.tw/job/8abcd") -> dict[str, Any]:
    return {
        "title": "AI Automation Engineer",
        "company": "Acme Corp",
        "location": "台北市大安區",
        "url": url,
        "description": "Build LLM agents and workflow automation.",
        "source": "104",
        "keyword": "AI",
    }


class FakeQuery:
    def __init__(self, store: dict[tuple[str, str, str], dict[str, Any]]) -> None:
        self._store = store
        self._op: str = "select"
        self._payload: dict[str, Any] = {}
        self._filters: dict[str, Any] = {}

    def insert(self, payload: dict[str, Any]) -> FakeQuery:
        self._op = "insert"
        self._payload = dict(payload)
        return self

    def update(self, payload: dict[str, Any]) -> FakeQuery:
        self._op = "update"
        self._payload = dict(payload)
        return self

    def select(self, *_args: Any) -> FakeQuery:
        self._op = "select"
        return self

    def eq(self, col: str, val: Any) -> FakeQuery:
        self._filters[col] = val
        return self

    def execute(self) -> SimpleNamespace:
        if self._op == "insert":
            key = (self._payload["action"], self._payload["run_id"], self._payload["batch_id"])
            self._store[key] = dict(self._payload)
            return SimpleNamespace(data=[dict(self._payload)])
        if self._op == "update":
            key = (self._filters["action"], self._filters["run_id"], self._filters["batch_id"])
            row = self._store.get(key)
            if not row:
                return SimpleNamespace(data=[])
            row.update(self._payload)
            return SimpleNamespace(data=[dict(row)])
        key = (
            self._filters["action"],
            self._filters["run_id"],
            self._filters["batch_id"],
        )
        row = self._store.get(key)
        return SimpleNamespace(data=[dict(row)] if row else [])


class FakeSupabase:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict[str, Any]] = {}

    def table(self, name: str) -> Any:
        if name == "lead_receipts":
            return FakeQuery(self.rows)
        empty = MagicMock()
        empty.select.return_value = empty
        empty.eq.return_value = empty
        empty.limit.return_value = empty
        empty.order.return_value = empty
        empty.range.return_value = empty
        empty.execute.return_value = SimpleNamespace(data=[])
        return empty


def build_replay_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    cfg = SimpleNamespace(
        api_url="http://testserver",
        internal_token="test-only",
        keywords=["one"],
        area_codes="",
        limit=2,
        max_pages=1,
        max_total=2,
        batch_size=1,
        ingest_timeout_secs=5,
        delay_min=0,
        delay_max=0,
        dry_run=False,
        auto_replay=True,
        max_replay_retries=1,
    )
    c = Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(session))
    c.check_job_is_open_sync = MagicMock(return_value=True)
    return SimpleNamespace(config=cfg, crawler=c, journal_path=tmp_path / "journal")
