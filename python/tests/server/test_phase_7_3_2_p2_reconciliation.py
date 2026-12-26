"""Comprehensive offline tests for Phase 7.3.2 P2: per-item persistence, 9+1+20 resume, partial DB, concurrency, ROI."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal, inspect_journal  # noqa: E402
from scripts.reconcile_lead_run import (  # noqa: E402
    extract_unresolved_batch_details,
    generate_reconciliation_sql,
    select_target_ingest_batch,
)
from scripts.verify_lead_receipts import verify_all as verify_isolated_script  # noqa: E402

from scripts import grok_vm_lead_harvester as h  # noqa: E402
from src.server.api_routes.internal_api import router as internal_router  # noqa: E402
from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.config.model_ssot import get_model_path  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402
from src.server.services.crawling.lead_evaluator import parse_judge_response  # noqa: E402
from src.server.services.lead_receipt_audit import build_run_reconciliation_report, compute_verifiable_roi  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from src.server.services.token_usage_service import TokenUsageService  # noqa: E402


def _create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


class _ConflictErr(Exception):
    def __init__(self, msg: str = "duplicate") -> None:
        super().__init__(msg)
        self.code = "23505"


class _InMemoryTable:
    def __init__(self, db: _InMemorySupabase, name: str) -> None:
        self.db = db
        self.name = name
        self._op = "select"
        self._payload: Any = None
        self._filters: dict[str, Any] = {}
        self._in_filters: dict[str, set[Any]] = {}
        self._contains_filters: dict[str, dict[str, Any]] = {}
        self._orders: list[str] = []
        self._range: tuple[int, int] | None = None

    def select(self, *_args: Any) -> _InMemoryTable:
        self._op = "select"
        return self

    def insert(self, payload: Any) -> _InMemoryTable:
        self._op = "insert"
        self._payload = payload
        return self

    def upsert(self, payload: Any, **_kwargs: Any) -> _InMemoryTable:
        self._op = "upsert"
        self._payload = payload
        return self

    def update(self, payload: dict[str, Any]) -> _InMemoryTable:
        self._op = "update"
        self._payload = dict(payload)
        return self

    def delete(self) -> _InMemoryTable:
        self._op = "delete"
        return self

    def eq(self, col: str, val: Any) -> _InMemoryTable:
        self._filters[col] = val
        return self

    def in_(self, col: str, vals: list[Any]) -> _InMemoryTable:
        self._in_filters[col] = set(vals)
        return self

    def contains(self, col: str, val: dict[str, Any]) -> _InMemoryTable:
        self._contains_filters[col] = dict(val)
        return self

    def ilike(self, *_args: Any, **_kwargs: Any) -> _InMemoryTable:
        return self

    def order(self, col: str, *_args: Any, **_kwargs: Any) -> _InMemoryTable:
        self._orders.append(col)
        return self

    def limit(self, *_args: Any, **_kwargs: Any) -> _InMemoryTable:
        return self

    def range(self, start: int, end: int) -> _InMemoryTable:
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
                raise _ConflictErr()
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
                    raise _ConflictErr("duplicate source_job_url")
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


class _InMemorySupabase:
    def __init__(self, *, server_page_limit: int | None = None, return_exact_count: bool = False) -> None:
        self.receipts: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.receipt_items: dict[tuple[str, str, str, int], dict[str, Any]] = {}
        self.leads: list[dict[str, Any]] = []
        self.token_usage: list[dict[str, Any]] = []
        self.archon_logs: list[dict[str, Any]] = []
        self.fail_lead_insert: bool = False
        self.server_page_limit: int | None = server_page_limit
        self.return_exact_count: bool = return_exact_count

    def table(self, name: str) -> _InMemoryTable:
        return _InMemoryTable(self, name)


def _job(idx: int, *, title: str = "AI Automation Engineer", company: str | None = None) -> JobData:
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


def _harvester_config() -> SimpleNamespace:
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


@pytest.mark.asyncio
async def test_9_plus_1_plus_20_failure_closure_and_cross_day_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """9 eliminated + 1 Judge technical failure closes batch 3 as failed (503); cross-day resume sends 20 unsent with 0 re-eval."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = _InMemorySupabase()
    all_jobs = [_job(i) for i in range(30)]
    # Mark batch 3 items 0..8 as rejected via Judge X, item 9 as Judge invalid JSON once, remaining 20 as qualified A
    fail_once = {"j9": True}
    llm_calls_by_url: dict[str, int] = {}

    async def _fake_generate_llm(self: Any, prompt_name: str, **_kwargs: Any) -> str:
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE baseline"
        if prompt_name == "ALICE_INFER_NEED":
            return "Automate manual workflow"
        title = _kwargs["format_kwargs"]["title"]
        url_key = title.split("::")[-1] if "::" in title else title
        llm_calls_by_url[url_key] = llm_calls_by_url.get(url_key, 0) + 1
        await TokenUsageService.log_usage(
            request_id=f"req-{prompt_name}-{url_key}",
            model=get_model_path("DEFAULT_TEXT"),
            provider="gemini",
            input_tokens=100,
            output_tokens=20,
            context_type=f"lead_evaluator_{prompt_name}",
        )
        idx = int(url_key.lstrip("j"))
        if idx == 9 and fail_once["j9"]:
            fail_once["j9"] = False
            return "NOT_VALID_JSON_RAW_SECRET_LEAK"
        if idx < 9:
            return '{"category": "X", "confidence": 0.9, "reason": "Not a fit"}'
        return '{"category": "A", "confidence": 0.92, "reason": "Strong fit", "role_level": "architect_lead", "tech_depth": "system_architecture"}'

    # Encode job index into title suffix so mock LLM knows which item is evaluated
    all_jobs = [_job(i, title=f"AI Engineer::j{i}") for i in range(30)]

    crawler = h.Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(session))
    crawler._fetch_from_104_sync = MagicMock(return_value=all_jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": f"desc {i}"} for i in range(30)])
    crawler.check_job_is_open_sync = MagicMock(return_value=True)

    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar", "bob_market_report"])

    cfg = _harvester_config()
    journal_path = tmp_path / "harvest.sqlite3"
    app = _create_app()

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", _fake_generate_llm),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            # Day 1: batch 1 (items 0..9 -> 9 rejected + 1 Judge failure) fails with 503, leaving 20 unsent!
            journal = HarvestJournal(journal_path)
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await h.run_harvester(cfg, crawler=crawler, http_client=client, journal=journal)
            assert exc_info.value.response.status_code == 503
            run_id = journal.run_id
            # Simulate cross-day boundary (yesterday's unfinished run across all SQLite journal tables)
            old_day = journal.day
            for tbl in ("runs", "pages", "items", "batches"):
                journal.db.execute(f"UPDATE {tbl} SET day='2026-12-25' WHERE day=?", (old_day,))
            journal.db.commit()
            journal.db.close()

            assert len(db.leads) == 0
            assert len(db.receipt_items) == 10
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "rejected") == 9
            failed_item_row = [r for r in db.receipt_items.values() if r["item_status"] == "failed"][0]
            assert failed_item_row["error_code"] == "judge_non_object_json"
            assert failed_item_row["has_unknown_side_effect"] is False
            # Token usage correlated with run_id, batch_id, item_index
            assert any(u.get("run_id") == run_id and u.get("item_index") == 9 for u in db.token_usage)

            # Day 2 cross-day resume: reconciles closed failed batch 1 without re-running LLM on those 10, sends 20 unsent
            calls_before_resume = dict(llm_calls_by_url)
            journal2 = HarvestJournal(journal_path)
            res = await h.run_harvester(cfg, crawler=crawler, http_client=client, journal=journal2)
            journal2.db.close()

            assert res["status"] == "completed_with_failures"
            assert res["saved"] == 20
            assert res["failed"] == 1
            assert res["downstream_triggered"] is True
            assert len(db.leads) == 20
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1
            # Zero new model calls for items 0..9 during replay/resume!
            for idx in range(10):
                assert llm_calls_by_url[f"j{idx}"] == calls_before_resume[f"j{idx}"]

            # Run-level reconciliation audit endpoint
            audit_resp = await client.get(
                f"/internal/leads/run-audit/{run_id}",
                headers={INTERNAL_HEADER: "test-only"},
            )
            assert audit_resp.status_code == 200
            audit = audit_resp.json()
            assert audit["unique_saved_leads"] == 20
            assert audit["downstream_trigger_count"] == 1
            assert audit["token_usage"]["calls"] >= 30
            assert audit["roi"]["roi_status"] == "insufficient_data"
            assert audit["roi"]["roi"] is None


@pytest.mark.asyncio
async def test_partial_persist_saves_qualified_and_triggers_downstream_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Partial DB persist in a failing batch persists the 2 valid leads, closes batch as failed (503), and triggers downstream once on resume."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = _InMemorySupabase()
    jobs = [_job(i, title=f"AI Engineer::j{i}") for i in range(10)]

    async def _fake_generate_llm(self: Any, prompt_name: str, **_kwargs: Any) -> str:
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE"
        if prompt_name == "ALICE_INFER_NEED":
            return "Need AI"
        title = _kwargs["format_kwargs"]["title"]
        url_key = title.split("::")[-1]
        await TokenUsageService.log_usage(
            request_id=f"req-{prompt_name}-{url_key}",
            model=get_model_path("DEFAULT_TEXT"),
            provider="gemini",
            input_tokens=100,
            output_tokens=20,
            context_type=f"lead_evaluator_{prompt_name}",
        )
        idx = int(url_key.lstrip("j"))
        if idx in (0, 1):
            return '{"category": "A", "confidence": 0.9, "reason": "Great fit"}'
        if idx == 9:
            return '{"category": "Z", "confidence": 0.9}'
        return '{"category": "X", "confidence": 0.9, "reason": "Skip"}'

    crawler = h.Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(session))
    crawler._fetch_from_104_sync = MagicMock(return_value=jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": f"desc {i}"} for i in range(10)])
    crawler.check_job_is_open_sync = MagicMock(return_value=True)

    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])
    cfg = _harvester_config()
    cfg.max_total = 10
    journal_path = tmp_path / "partial.sqlite3"
    app = _create_app()

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", _fake_generate_llm),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            journal = HarvestJournal(journal_path)
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await h.run_harvester(cfg, crawler=crawler, http_client=client, journal=journal)
            assert exc_info.value.response.status_code == 503
            journal.db.close()

            # Server persisted the 2 valid leads + 7 rejected + 1 failed before returning 503
            assert len(db.leads) == 2
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "saved") == 2
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "rejected") == 7
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "failed") == 1

            # Resume reconciles saved=2 without re-sending and triggers downstream once
            journal2 = HarvestJournal(journal_path)
            res = await h.run_harvester(cfg, crawler=crawler, http_client=client, journal=journal2)
            journal2.db.close()
            assert res["status"] == "completed_with_failures"
            assert res["saved"] == 2
            assert res["failed"] == 1
            assert res["downstream_triggered"] is True
            assert len(db.leads) == 2
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1


@pytest.mark.asyncio
async def test_persisted_then_lost_response_concurrency_and_conflict_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify persisted-then-lost-response zero-model replay, true concurrent 409, and different-content 409."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = _InMemorySupabase()
    app = _create_app()
    asgi = httpx.ASGITransport(app=app)
    job = _job(1).model_dump(mode="json")

    started = asyncio.Event()
    release = asyncio.Event()
    service_calls = 0

    async def _slow_save(_jobs: list[JobData], **_kw: Any) -> int:
        nonlocal service_calls
        service_calls += 1
        started.set()
        await release.wait()
        return 1

    mock_svc = MagicMock()
    mock_svc.identify_leads_and_save = AsyncMock(side_effect=_slow_save)

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService", return_value=mock_svc),
    ):
        # 1. Concurrency 409 & different-content 409
        async with httpx.AsyncClient(transport=asgi, base_url="http://testserver") as client:
            p1 = {"run_id": "run-conc", "batch_id": "b-1", "jobs": [job]}
            p1_diff = {"run_id": "run-conc", "batch_id": "b-1", "jobs": [_job(99).model_dump(mode="json")]}
            t1 = asyncio.create_task(client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1))
            await started.wait()
            r_conc = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1)
            r_diff = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1_diff)
            release.set()
            r1 = await t1
            assert r_conc.status_code == 409
            assert r_diff.status_code == 409
            assert r1.status_code == 200
            assert service_calls == 1

            # 2. Persisted-then-lost-response reconciles via receipt-status with zero new model calls
            drop_once = True

            async def _drop_handler(request: httpx.Request) -> httpx.Response:
                nonlocal drop_once
                resp = await asgi.handle_async_request(request)
                if request.url.path == "/internal/leads/ingest" and drop_once:
                    drop_once = False
                    raise httpx.RemoteProtocolError("lost response after DB commit")
                return resp

            cfg = _harvester_config()
            cfg.max_total = 1
            c = h.Job104Crawler()
            sess = MagicMock()
            sess.get.return_value.status_code = 200
            monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(sess))
            c._fetch_from_104_sync = MagicMock(return_value=[_job(2)])
            c._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "d"})
            c.check_job_is_open_sync = MagicMock(return_value=True)

            mock_scheduler = MagicMock()
            mock_scheduler._scheduler = MagicMock(running=True)
            mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

            jpath = tmp_path / "lost.sqlite3"
            with patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler):
                async with httpx.AsyncClient(transport=httpx.MockTransport(_drop_handler), base_url="http://testserver") as drop_client:
                    journal = HarvestJournal(jpath)
                    with pytest.raises(httpx.RemoteProtocolError):
                        await h.run_harvester(cfg, crawler=c, http_client=drop_client, journal=journal)
                    journal.db.close()

                    calls_after_drop = service_calls
                    journal2 = HarvestJournal(jpath)
                    res = await h.run_harvester(cfg, crawler=c, http_client=drop_client, journal=journal2)
                    journal2.db.close()

            assert res["status"] == "success"
            assert res["saved"] == 1
            assert service_calls == calls_after_drop


@pytest.mark.asyncio
async def test_unknown_states_and_old_pending_remain_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Old pending receipts and unknown side-effect failures (LeadPersistError / transport) stay blocked for manual reconciliation."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = _InMemorySupabase()
    job = _job(1).model_dump(mode="json")
    canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]

    # Case A: Old pre-patch pending receipt in DB -> 409 on /ingest, pending on /receipt-status, blocked in harvester
    db.receipts[("ingest", "run-old-pend", "b-old")] = {
        "action": "ingest",
        "run_id": "run-old-pend",
        "batch_id": "b-old",
        "payload_hash": compute_payload_hash(canonical_jobs),
        "status": "pending",
        "response": None,
    }
    cfg = _harvester_config()
    j1 = HarvestJournal(tmp_path / "old_pending.sqlite3")
    j1.begin(cfg)
    j1.page("AI", 1)
    j1.save(JobData.model_validate(job))
    j1.sending({"run_id": "run-old-pend", "batch_id": "b-old", "jobs": canonical_jobs}, action="ingest")

    app = _create_app()
    with patch("src.server.utils.get_supabase_client", return_value=db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            r_ingest = await client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "test-only"},
                json={"run_id": "run-old-pend", "batch_id": "b-old", "jobs": [job]},
            )
            assert r_ingest.status_code == 409
            with pytest.raises(RuntimeError, match="POST still pending on server"):
                await h.reconcile_unresolved_posts(j1, "http://testserver", "test-only", http_client=client)
            assert j1.db.execute("SELECT replay_blocked FROM batches").fetchone()[0] == 1

            # Reconcile CLI tool extracts the blocked batch & generates safe audit SQL
            j1.db.close()
            unresolved = extract_unresolved_batch_details(tmp_path / "old_pending.sqlite3")
            assert len(unresolved) == 1
            assert unresolved[0]["run_id"] == "run-old-pend"
            sql_text = generate_reconciliation_sql(
                run_id="run-old-pend",
                batch_id="b-old",
                payload_hash=unresolved[0]["payload_hash"],
                urls=unresolved[0]["urls"],
                saved=0,
                rejected=0,
                failed=1,
                failed_urls=unresolved[0]["urls"],
                failed_stage="verified_stage",
                failed_error_code="verified_error_code",
                manual_audit_confirmed=True,
                usage_confirmed=True,
            )
            assert "UPDATE public.lead_receipts" in sql_text
            assert f"AND payload_hash = '{unresolved[0]['payload_hash']}'" in sql_text
            assert "AND status = 'pending'" in sql_text

    # Case B: LeadPersistError marks has_unknown_side_effect=True -> harvester stays blocked
    db.fail_lead_insert = True
    j2 = HarvestJournal(tmp_path / "unknown_se.sqlite3")
    j2.begin(cfg)
    j2.page("AI", 1)
    j2.save(JobData.model_validate(job))
    j2.sending({"run_id": "run-unk", "batch_id": "b-unk", "jobs": canonical_jobs}, action="ingest")

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response",
            AsyncMock(return_value='{"category":"A","confidence":0.9,"reason":"fit"}'),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            r_err = await client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "test-only"},
                json={"run_id": "run-unk", "batch_id": "b-unk", "jobs": [job]},
            )
            assert r_err.status_code == 503
            assert db.receipts[("ingest", "run-unk", "b-unk")]["response"]["has_unknown_side_effect"] is True
            with pytest.raises(RuntimeError, match="unknown side effects"):
                await h.reconcile_unresolved_posts(j2, "http://testserver", "test-only", http_client=client)
    j2.db.close()

    # Verify inspect_journal includes terminal_status/failed_batches without crashing
    inspected = inspect_journal(tmp_path / "old_pending.sqlite3")
    assert len(inspected["unresolved_posts"]) == 1
    assert json.loads(json.dumps(inspected))["unresolved_posts"][0]["replay_blocked"] == 1


def test_judge_error_classification_and_verifiable_roi() -> None:
    """Verify safe Judge error codes and ROI formula edge cases (zero denominator & missing data)."""
    assert parse_judge_response("").error_code == "judge_empty_response"
    assert parse_judge_response("[]").error_code == "judge_non_object_json"
    assert parse_judge_response("{bad").error_code == "judge_invalid_json"
    assert parse_judge_response('{"confidence":0.8}').error_code == "judge_missing_category"
    assert parse_judge_response('{"category":"Q","confidence":0.8}').error_code == "judge_unknown_category"
    assert parse_judge_response('{"category":"A","confidence":2.0}').error_code == "judge_invalid_confidence"

    # Missing inputs -> insufficient_data
    missing_roi = compute_verifiable_roi(token_cost_usd=0.05)
    assert missing_roi["roi_status"] == "insufficient_data"
    assert missing_roi["roi"] is None

    # Zero denominator -> insufficient_data
    zero_roi = compute_verifiable_roi(
        token_cost_usd=0.0,
        dev_deploy_hours=0.0,
        maintenance_hours=0.0,
        hourly_rate_usd=50.0,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=2.0,
        manual_hourly_rate_usd=30.0,
    )
    assert zero_roi["roi_status"] == "insufficient_data"
    assert zero_roi["roi"] is None

    # Full verified inputs -> exact ROI
    ok_roi = compute_verifiable_roi(
        token_cost_usd=1.0,
        dev_deploy_hours=1.0,
        maintenance_hours=1.0,
        hourly_rate_usd=49.5,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=5.0,
        manual_hourly_rate_usd=40.0,
        avoided_duplicate_cost_usd=10.0,
    )
    assert ok_roi["roi_status"] == "computed"
    assert ok_roi["total_investment_usd"] == 100.0
    assert ok_roi["total_benefit_usd"] == 210.0
    assert ok_roi["roi"] == 1.1

    # Unconfirmed usage forces insufficient_data even when all other inputs are present
    unconfirmed_roi = compute_verifiable_roi(
        token_cost_usd=0.0,
        dev_deploy_hours=1.0,
        maintenance_hours=1.0,
        hourly_rate_usd=50.0,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=5.0,
        manual_hourly_rate_usd=40.0,
        usage_confirmed=False,
    )
    assert unconfirmed_roi["roi_status"] == "insufficient_data"
    assert unconfirmed_roi["roi"] is None
    assert unconfirmed_roi["token_cost_usd"] is None


@pytest.mark.asyncio
async def test_strict_receipt_validation_rejects_codex_counterexamples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject inconsistent sums, mismatched failed_items URL/index, item unknown flag, and completed-with-failed."""
    expected_jobs = [_job(i).model_dump(mode="json") for i in range(10)]
    bad_payloads: list[tuple[dict[str, Any], str | None]] = [
        # Exact Codex example: received=10, saved=10, failed=1, failed_items=[], unknown=false
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 10,
                "rejected": 0,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [],
            },
            "failed",
        ),
        # Four-category sum != received
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 2,
                "rejected": 6,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
            },
            "failed",
        ),
        # Duplicate item_index in failed_items
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 8,
                "skipped_existing": 0,
                "failed": 2,
                "has_unknown_side_effect": False,
                "failed_items": [
                    {"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False},
                    {"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False},
                ],
            },
            "failed",
        ),
        # URL mismatch against original payload
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": "https://www.104.com.tw/job/wrong", "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": True},
            },
            "failed",
        ),
        # Per-item unknown=True while batch unknown=False
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": True}],
                "model_usage": {"usage_confirmed": True},
            },
            "failed",
        ),
        # Unconfirmed usage while batch unknown=False
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": False},
            },
            "failed",
        ),
        # Missing model_usage / non-bool usage_confirmed (None / str) must all be rejected
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": None},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": "true"},
            },
            "failed",
        ),
        # Outer completed must not accept inner status=failed
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": True},
            },
            "success",
        ),
    ]
    for payload, expected_status in bad_payloads:
        with pytest.raises(ValueError):
            h._validate_receipt_response(
                "ingest",
                payload,
                expected_received=10,
                expected_status=expected_status,
                expected_jobs=expected_jobs,
            )

    # Outer receipt-status="completed" carrying inner status="failed" must be rejected without resolving SQLite
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    cfg = _harvester_config()
    journal = HarvestJournal(tmp_path / "outer_completed_inner_failed.sqlite3")
    journal.begin(cfg)
    journal.page("AI", 1)
    for i in range(10):
        journal.save(_job(i))
    journal.sending({"run_id": "run-bad-outer", "batch_id": "b-1", "jobs": expected_jobs}, action="ingest")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "protocol_version": "lead-receipts-v1",
                    "status": "completed",
                    "action": "ingest",
                    "run_id": "run-bad-outer",
                    "batch_id": "b-1",
                    "response": bad_payloads[6][0],
                },
            )
        ),
        base_url="http://testserver",
    ) as client:
        with pytest.raises(ValueError, match="Unexpected ingest receipt status"):
            await h.reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
    assert len(journal.unresolved_batches()) == 1
    journal.db.close()


@pytest.mark.asyncio
async def test_usage_failure_or_missing_metadata_blocks_failed_closure_and_item_read_error_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing usage_metadata or token_usage persist error marks cost unconfirmed/unknown and blocks resume; item DB failure returns 503."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = _InMemorySupabase()
    job = _job(1)
    app = _create_app()

    # 1. Simulate real LeadEvaluator.generate_llm_response receiving a response WITHOUT usage_metadata
    fake_llm_resp = SimpleNamespace(text="NOT_JSON", usage_metadata=None)
    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
            AsyncMock(return_value=[1.0, 0.0]),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=fake_llm_resp)),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload = {"run_id": "run-no-meta", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            resp = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert resp.status_code == 503
            rec = db.receipts[("ingest", "run-no-meta", "b-1")]["response"]
            assert rec["has_unknown_side_effect"] is True
            assert rec["model_usage"]["usage_confirmed"] is False
            assert rec["model_usage"]["cost_usd"] is None

            # Harvester reconcile must block on unconfirmed usage / unknown side effect
            cfg = _harvester_config()
            j = HarvestJournal(tmp_path / "unconfirmed_usage.sqlite3")
            j.begin(cfg)
            j.page("AI", 1)
            j.save(job)
            j.sending(payload, action="ingest")
            with pytest.raises(RuntimeError, match="unknown side effects or charges"):
                await h.reconcile_unresolved_posts(j, "http://testserver", "test-only", http_client=client)
            j.db.close()

    # 2. Simulate token_usage DB insert failure even when usage_metadata IS present
    failing_token_db = _InMemorySupabase()
    orig_table = failing_token_db.table

    def _failing_table(name: str) -> Any:
        tbl = orig_table(name)
        if name == "token_usage":
            def _boom() -> Any:
                raise RuntimeError("token_usage write failed")
            tbl.execute = _boom  # type: ignore[method-assign]
        return tbl

    failing_token_db.table = _failing_table  # type: ignore[method-assign]
    valid_meta_resp = SimpleNamespace(
        text="NOT_JSON",
        usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=10),
    )
    with (
        patch("src.server.utils.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
            AsyncMock(return_value=[1.0, 0.0]),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=valid_meta_resp)),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload2 = {"run_id": "run-tok-fail", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            resp2 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload2)
            assert resp2.status_code == 503
            rec2 = failing_token_db.receipts[("ingest", "run-tok-fail", "b-1")]["response"]
            assert rec2["has_unknown_side_effect"] is True
            assert rec2["model_usage"]["usage_confirmed"] is False
            assert rec2["model_usage"]["cost_usd"] is None

    # 3. Receipt-status item DB read failure must return 503 (never swallowed as None)
    bad_items_db = _InMemorySupabase()
    canonical_jobs = [job.model_dump(mode="json")]
    bad_items_db.receipts[("ingest", "run-items-err", "b-1")] = {
        "action": "ingest",
        "run_id": "run-items-err",
        "batch_id": "b-1",
        "payload_hash": compute_payload_hash(canonical_jobs),
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    orig_items_table = bad_items_db.table

    def _bad_items_table(name: str) -> Any:
        tbl = orig_items_table(name)
        if name == "lead_receipt_items":
            def _items_boom() -> Any:
                raise RuntimeError("lead_receipt_items unreadable")
            tbl.execute = _items_boom  # type: ignore[method-assign]
        return tbl

    bad_items_db.table = _bad_items_table  # type: ignore[method-assign]
    with patch("src.server.utils.get_supabase_client", return_value=bad_items_db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            rs_err = await client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "test-only"},
                json={"action": "ingest", "run_id": "run-items-err", "batch_id": "b-1", "jobs": canonical_jobs},
            )
            assert rs_err.status_code == 503


def test_cli_exit_code_for_completed_with_failures_and_reconcile_sql_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI main() returns EXIT_COMPLETED_WITH_FAILURES (4) on partial failures while preserving cross-day progress; reconcile SQL matches validator."""
    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setenv("GROK_HARVESTER_KEYWORDS", "AI")
    monkeypatch.setenv("HARVESTER_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["grok_vm_lead_harvester.py"])

    with patch(
        "scripts.grok_vm_lead_harvester.run_harvester",
        AsyncMock(
            return_value={
                "status": "completed_with_failures",
                "harvested": 30,
                "received": 30,
                "saved": 20,
                "failed": 1,
                "failed_items": [{"item_index": 9}],
                "downstream_triggered": True,
            }
        ),
    ):
        assert h.main() == h.EXIT_COMPLETED_WITH_FAILURES
        assert h.EXIT_COMPLETED_WITH_FAILURES == 4

    # Reconcile SQL for 10 URLs where index 9 failed produces exact item_index=9 and passes strict _validate_receipt_response
    jobs = [_job(i).model_dump(mode="json") for i in range(10)]
    urls = [str(j["url"]) for j in jobs]
    p_hash = compute_payload_hash(jobs)
    sql = generate_reconciliation_sql(
        run_id="run-1226",
        batch_id="batch-3",
        payload_hash=p_hash,
        urls=urls,
        day="2026-12-26",
        saved=0,
        rejected=9,
        skipped_existing=0,
        failed=1,
        failed_urls=[urls[9]],
        failed_stage="verified_stage",
        failed_error_code="verified_code",
        manual_audit_confirmed=True,
        usage_confirmed=True,
    )
    assert "LIMIT 100" not in sql
    assert f"AND payload_hash = '{p_hash}'" in sql
    marker = "response = '"
    raw_json = sql.split(marker, 1)[1].split("'::jsonb", 1)[0]
    parsed = json.loads(raw_json)
    assert parsed["failed_items"][0]["item_index"] == 9
    assert parsed["skipped_existing"] == 0
    h._validate_receipt_response(
        "ingest",
        parsed,
        expected_received=10,
        expected_status="failed",
        expected_jobs=jobs,
    )

    with pytest.raises(ValueError, match="Four-category sum"):
        generate_reconciliation_sql(
            run_id="run-1226",
            batch_id="batch-3",
            payload_hash=p_hash,
            urls=urls,
            saved=10,
            rejected=0,
            failed=1,
            failed_urls=[urls[9]],
            failed_stage="verified_stage",
            failed_error_code="verified_code",
            manual_audit_confirmed=True,
        )


@pytest.mark.asyncio
async def test_outer_items_validation_and_manual_audit_without_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify outer items strict checks (pending, non-bool unknown, count/index mismatch) vs manual_audit without items."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    cfg = _harvester_config()
    jobs = [_job(i).model_dump(mode="json") for i in range(10)]
    urls = [str(j["url"]) for j in jobs]
    base_failed_resp = {
        "status": "failed",
        "received": 10,
        "saved": 0,
        "rejected": 9,
        "skipped_existing": 0,
        "failed": 1,
        "has_unknown_side_effect": False,
        "failed_items": [{"item_index": 9, "url": urls[9], "has_unknown_side_effect": False}],
        "model_usage": {"usage_confirmed": True},
    }

    def _make_items(*, override_idx: int | None = None, override_fields: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        rows = [
            {
                "item_index": i,
                "source_job_url": urls[i],
                "item_status": "failed" if i == 9 else "rejected",
                "has_unknown_side_effect": False,
            }
            for i in range(10)
        ]
        if override_idx is not None and override_fields:
            rows[override_idx].update(override_fields)
        return rows

    # 1. Automated failed batch without items (missing manual_audit) must block
    bad_cases: list[dict[str, Any]] = [
        {"status": "failed", "response": base_failed_resp, "items": None},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"item_status": "pending"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"has_unknown_side_effect": None})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"has_unknown_side_effect": "false"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"item_status": "saved"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=8, override_fields={"item_status": "failed"})},
        {
            "status": "completed",
            "response": {"status": "success", "received": 10, "saved": 10},
            "items": _make_items(override_idx=9, override_fields={"item_status": "failed"}),
        },
    ]

    for idx, case in enumerate(bad_cases):
        j = HarvestJournal(tmp_path / f"bad_items_{idx}.sqlite3")
        j.begin(cfg)
        j.page("AI", 1)
        for i in range(10):
            j.save(_job(i))
        j.sending({"run_id": f"run-bi-{idx}", "batch_id": "b-1", "jobs": jobs}, action="ingest")
        resp_body = {
            "protocol_version": "lead-receipts-v1",
            "action": "ingest",
            "run_id": f"run-bi-{idx}",
            "batch_id": "b-1",
            **case,
        }
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req, b=resp_body: httpx.Response(200, json=b)),
            base_url="http://testserver",
        ) as client:
            with pytest.raises((RuntimeError, ValueError)):
                await h.reconcile_unresolved_posts(j, "http://testserver", "test-only", http_client=client)
        assert j.db.execute("SELECT replay_blocked, response IS NULL FROM batches").fetchone() == (1, 1)
        j.db.close()

    # 2. Manually approved legacy batch (items=None, reconciled_manually=True, manual_audit=True, usage_confirmed=True) succeeds
    sql = generate_reconciliation_sql(
        run_id="run-1226-manual",
        batch_id="batch-3",
        payload_hash=compute_payload_hash(jobs),
        urls=urls,
        day="2026-12-26",
        saved=0,
        rejected=9,
        skipped_existing=0,
        failed=1,
        failed_urls=[urls[9]],
        failed_stage="verified_stage",
        failed_error_code="verified_code",
        manual_audit_confirmed=True,
        usage_confirmed=True,
    )
    manual_json = json.loads(sql.split("response = '", 1)[1].split("'::jsonb", 1)[0])
    jm = HarvestJournal(tmp_path / "manual_approved.sqlite3")
    jm.begin(cfg)
    jm.page("AI", 1)
    for i in range(10):
        jm.save(_job(i))
    jm.sending({"run_id": "run-1226-manual", "batch_id": "batch-3", "jobs": jobs}, action="ingest")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "protocol_version": "lead-receipts-v1",
                    "status": "failed",
                    "action": "ingest",
                    "run_id": "run-1226-manual",
                    "batch_id": "batch-3",
                    "response": manual_json,
                    "items": None,
                },
            )
        ),
        base_url="http://testserver",
    ) as client:
        await h.reconcile_unresolved_posts(jm, "http://testserver", "test-only", http_client=client)
    assert jm.failure_summary()["failed"] == 1
    assert jm.totals() == {"received": 10, "saved": 0}
    jm.db.close()


@pytest.mark.asyncio
async def test_round4_audit_report_rejects_missing_pending_null_cost_and_paginates() -> None:
    """Gap 1: build_run_reconciliation_report never reports confirmed $0 on missing/pending/untracked/NULL-cost runs and paginates >1000 rows."""
    from fastapi import HTTPException

    from src.server.repositories.lead_receipt_repository import list_receipt_items

    # 1. Nonexistent run -> not_found, usage_confirmed=False, cost_usd=None
    empty_db = _InMemorySupabase()
    rep_nf = await build_run_reconciliation_report(lambda: empty_db, "run-does-not-exist")
    assert rep_nf["run_status"] == "not_found"
    assert rep_nf["token_usage"]["usage_confirmed"] is False
    assert rep_nf["token_usage"]["cost_usd"] is None
    assert rep_nf["roi"]["roi_status"] == "insufficient_data"

    # 2. Pending receipt -> usage_confirmed=False, cost_usd=None
    pend_db = _InMemorySupabase()
    pend_db.receipts[("ingest", "run-p", "b-1")] = {
        "action": "ingest",
        "run_id": "run-p",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "pending",
        "response": None,
    }
    rep_pend = await build_run_reconciliation_report(lambda: pend_db, "run-p")
    assert rep_pend["run_status"] == "pending"
    assert rep_pend["token_usage"]["usage_confirmed"] is False
    assert rep_pend["token_usage"]["cost_usd"] is None

    # 3. Completed batch missing lead_receipt_items -> usage_confirmed=False
    no_items_db = _InMemorySupabase()
    no_items_db.receipts[("ingest", "run-ni", "b-1")] = {
        "action": "ingest",
        "run_id": "run-ni",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    rep_ni = await build_run_reconciliation_report(lambda: no_items_db, "run-ni")
    assert rep_ni["token_usage"]["usage_confirmed"] is False
    assert "missing_or_incomplete_items:b-1" in rep_ni["token_usage"]["unconfirmed_reasons"]

    # 4. Missing token_usage tracking row when model_calls=1 -> usage_confirmed=False
    missing_tok_db = _InMemorySupabase()
    missing_tok_db.receipts[("ingest", "run-mt", "b-1")] = {
        "action": "ingest",
        "run_id": "run-mt",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    missing_tok_db.receipt_items[("ingest", "run-mt", "b-1", 0)] = {
        "action": "ingest",
        "run_id": "run-mt",
        "batch_id": "b-1",
        "item_index": 0,
        "source_job_url": "https://www.104.com.tw/job/j0",
        "item_status": "saved",
        "stage": "persist_leads",
        "has_unknown_side_effect": False,
        "model_calls": 1,
    }
    rep_mt = await build_run_reconciliation_report(lambda: missing_tok_db, "run-mt")
    assert rep_mt["token_usage"]["usage_confirmed"] is False
    assert "missing_token_usage_rows:b-1:0" in rep_mt["token_usage"]["unconfirmed_reasons"]

    # 5. NULL cost_usd in token_usage -> usage_confirmed=False, cost_usd=None
    null_cost_db = _InMemorySupabase()
    null_cost_db.receipts = dict(missing_tok_db.receipts)
    null_cost_db.receipt_items = dict(missing_tok_db.receipt_items)
    null_cost_db.receipts[("ingest", "run-nc", "b-1")] = {
        **missing_tok_db.receipts[("ingest", "run-mt", "b-1")],
        "run_id": "run-nc",
    }
    null_cost_db.receipt_items[("ingest", "run-nc", "b-1", 0)] = {
        **missing_tok_db.receipt_items[("ingest", "run-mt", "b-1", 0)],
        "run_id": "run-nc",
    }
    null_cost_db.token_usage.append(
        {"request_id": "r1", "run_id": "run-nc", "batch_id": "b-1", "item_index": 0, "cost_usd": None}
    )
    rep_nc = await build_run_reconciliation_report(lambda: null_cost_db, "run-nc")
    assert rep_nc["token_usage"]["usage_confirmed"] is False
    assert rep_nc["token_usage"]["cost_usd"] is None
    assert "null_or_invalid_token_cost" in rep_nc["token_usage"]["unconfirmed_reasons"]

    # 6. Malformed DB response raises 503 instead of returning []
    malformed_q = MagicMock()
    malformed_q.select.return_value = malformed_q
    malformed_q.eq.return_value = malformed_q
    malformed_q.order.return_value = malformed_q
    malformed_q.range.return_value = malformed_q
    malformed_q.execute.return_value = SimpleNamespace(data=None)
    malformed_db = MagicMock()
    malformed_db.table.return_value = malformed_q
    with pytest.raises(HTTPException) as exc_503:
        await build_run_reconciliation_report(lambda: malformed_db, "run-bad")
    assert exc_503.value.status_code == 503

    # 7. Pagination fetches >1000 rows without truncation
    big_db = _InMemorySupabase()
    for idx in range(1250):
        big_db.receipt_items[("ingest", "run-big", "b-1", idx)] = {
            "action": "ingest",
            "run_id": "run-big",
            "batch_id": "b-1",
            "item_index": idx,
            "source_job_url": f"https://www.104.com.tw/job/{idx}",
            "item_status": "rejected",
            "has_unknown_side_effect": False,
        }
    fetched = list_receipt_items(big_db, "ingest", "run-big", "b-1")
    assert len(fetched) == 1250


@pytest.mark.asyncio
async def test_round4_persist_items_failure_blocks_fake_completion_and_reconcile_script_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gap 2 & Gap 3: lead_receipt_items persist outage returns 503 (never 200) and blocks 409 replay; reconcile script guards ambiguity & hardcoding."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = _InMemorySupabase()
    orig_table = db.table

    def _fail_items_upsert(name: str) -> Any:
        tbl = orig_table(name)
        if name == "lead_receipt_items":
            orig_exec = tbl.execute

            def _guarded_exec() -> Any:
                if tbl._op in ("insert", "upsert"):
                    raise RuntimeError("lead_receipt_items write failed")
                return orig_exec()

            tbl.execute = _guarded_exec  # type: ignore[method-assign]
        return tbl

    db.table = _fail_items_upsert  # type: ignore[method-assign]
    app = _create_app()
    job = _job(1)

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
            AsyncMock(return_value=[1.0, 0.0]),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response",
            AsyncMock(return_value='{"category":"A","confidence":0.9,"reason":"Strong fit"}'),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.infer_need", AsyncMock(return_value="Need AI")),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload = {"run_id": "run-items-fail", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            r1 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert r1.status_code == 503
            assert len(db.leads) == 1
            rec = db.receipts[("ingest", "run-items-fail", "b-1")]
            assert rec["status"] == "failed"
            assert rec["response"]["saved"] == 1
            assert rec["response"]["has_unknown_side_effect"] is True

            # Replay must return 409 and NOT re-insert leads
            r2 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert r2.status_code == 409
            assert len(db.leads) == 1

    # Gap 2: reconcile_lead_run guards (no UPDATE without confirm-manual-audit, ambiguity fails, no usage assumption)
    urls = [str(job.url)]
    p_hash = compute_payload_hash([job.model_dump(mode="json")])
    ro_sql = generate_reconciliation_sql(
        run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls, day="2026-12-26"
    )
    assert "UPDATE public.lead_receipts" not in ro_sql
    assert "LIMIT 100" not in ro_sql
    assert "run_id IS NULL" in ro_sql

    with pytest.raises(ValueError, match="confirm-manual-audit"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            failed_stage="s", failed_error_code="e", manual_audit_confirmed=False,
        )
    with pytest.raises(ValueError, match="failed-stage"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            manual_audit_confirmed=True,
        )
    with pytest.raises(ValueError, match="Multiple unresolved ingest batches"):
        select_target_ingest_batch(
            [
                {"action": "ingest", "run_id": "r1", "batch_id": "b1"},
                {"action": "ingest", "run_id": "r1", "batch_id": "b2"},
            ]
        )

    unconfirmed_sql = generate_reconciliation_sql(
        run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
        saved=0, rejected=0, failed=1, failed_urls=urls,
        failed_stage="custom_stage", failed_error_code="custom_code",
        manual_audit_confirmed=True, usage_confirmed=False,
    )
    unconf_json = json.loads(unconfirmed_sql.split("response = '", 1)[1].split("'::jsonb", 1)[0])
    assert unconf_json["model_usage"]["usage_confirmed"] is False
    assert unconf_json["has_unknown_side_effect"] is True


@pytest.mark.asyncio
async def test_round4_verify_lead_receipts_script_end_to_end_offline() -> None:
    """Gap 4 & 4b: verify_lead_receipts.verify_all isolates agent_registry.get_agent_config (no archon_agents) and cleans up."""
    db = _InMemorySupabase()
    orig_table = db.table

    def _forbid_non_target_tables(name: str) -> Any:
        if name == "archon_agents":
            raise AssertionError("Non-target table archon_agents must not be queried; agent_registry must be isolated")
        return orig_table(name)

    db.table = _forbid_non_target_tables  # type: ignore[method-assign]
    await verify_isolated_script(supabase_client=db)
    assert db.receipts == {}
    assert db.receipt_items == {}
    assert db.token_usage == []
    assert db.leads == []


def test_round4b_fetch_paginated_short_page_exact_count_and_stable_order() -> None:
    """Round 4b: _fetch_paginated handles server page cap < 1000 cleanly with stable ordering and exact count stop."""
    from src.server.repositories.lead_receipt_repository import (
        list_receipt_items,
        list_run_receipts,
        list_run_token_usage,
    )

    short_db = _InMemorySupabase(server_page_limit=2)
    # Insert items out of order to verify deterministic sorting across short pages
    for idx in (4, 1, 3, 0, 2):
        short_db.receipt_items[("ingest", "run-short", "b-1", idx)] = {
            "action": "ingest",
            "run_id": "run-short",
            "batch_id": "b-1",
            "item_index": idx,
            "source_job_url": f"https://www.104.com.tw/job/{idx}",
            "item_status": "rejected",
            "has_unknown_side_effect": False,
        }
    short_db.receipts[("ingest", "run-short", "b-2")] = {
        "action": "ingest", "run_id": "run-short", "batch_id": "b-2",
        "payload_hash": "h2", "status": "completed", "response": {}, "created_at": "2026-12-26T00:00:00Z",
    }
    short_db.receipts[("ingest", "run-short", "b-1")] = {
        "action": "ingest", "run_id": "run-short", "batch_id": "b-1",
        "payload_hash": "h1", "status": "completed", "response": {}, "created_at": "2026-12-26T00:00:00Z",
    }
    for tok_id in ("id-c", "id-a", "id-b"):
        short_db.token_usage.append(
            {"id": tok_id, "request_id": tok_id, "run_id": "run-short", "created_at": "2026-12-26T00:00:00Z", "cost_usd": 0.01}
        )

    items = list_receipt_items(short_db, "ingest", "run-short", "b-1")
    assert [it["item_index"] for it in items] == [0, 1, 2, 3, 4]

    receipts = list_run_receipts(short_db, "run-short")
    assert [r["batch_id"] for r in receipts] == ["b-1", "b-2"]

    usages = list_run_token_usage(short_db, "run-short")
    assert [u["id"] for u in usages] == ["id-a", "id-b", "id-c"]

    # Exact count stops immediately when collected == count without a trailing empty roundtrip
    ranges_seen: list[tuple[int, int]] = []
    exact_db = _InMemorySupabase(server_page_limit=2, return_exact_count=True)
    exact_db.receipt_items = dict(short_db.receipt_items)
    orig_table = exact_db.table

    def _spy_table(name: str) -> Any:
        tbl = orig_table(name)
        orig_range = tbl.range

        def _spy_range(start: int, end: int) -> Any:
            ranges_seen.append((start, end))
            return orig_range(start, end)

        tbl.range = _spy_range  # type: ignore[method-assign]
        return tbl

    exact_db.table = _spy_table  # type: ignore[method-assign]
    exact_items = list_receipt_items(exact_db, "ingest", "run-short", "b-1")
    assert [it["item_index"] for it in exact_items] == [0, 1, 2, 3, 4]
    assert ranges_seen == [(0, 999), (2, 1001), (4, 1003)]


def test_round4b_reconcile_script_rejects_conflicting_payload_hash_in_journal_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 4b: --journal with an explicit mismatched --payload-hash must fail instead of overwriting."""
    from scripts.reconcile_lead_run import main as reconcile_main

    cfg = _harvester_config()
    job = _job(0)
    j = HarvestJournal(tmp_path / "conflict_hash.sqlite3")
    j.begin(cfg)
    j.page("AI", 1)
    j.save(job)
    j.sending(
        {"run_id": "run-hc", "batch_id": "b-hc", "jobs": [job.model_dump(mode="json")]},
        action="ingest",
    )
    j.db.close()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "reconcile_lead_run.py",
            "--journal",
            str(tmp_path / "conflict_hash.sqlite3"),
            "--payload-hash",
            "wrong-hash-must-reject",
        ],
    )
    with pytest.raises(ValueError, match="conflicts with selected journal batch payload_hash"):
        reconcile_main()
