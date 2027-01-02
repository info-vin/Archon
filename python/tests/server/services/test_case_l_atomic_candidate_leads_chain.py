"""Case L isolated tests: unified single/multi-lead candidate_leads + atomic task creation metadata (no post-create race)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.scheduler_settings import SchedulerConfig
from src.server.services.marketing.blog_generator import BlogGenerator
from src.server.services.marketing.blog_research_audit import resolve_daily_candidate_entries
from src.server.services.projects.task_service import TaskService
from src.server.services.scheduler.jobs.leads_patrol import run_market_report
from src.server.services.shared_constants import AgentUUIDs


class _RecordingTaskSupabase:
    """In-memory Supabase tracking exact call order of insert vs notify vs update to prove zero race."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.inserted_tasks: list[dict] = []
        self.update_calls: list[dict] = []

    def table(self, name: str) -> MagicMock:
        tbl = MagicMock()
        if name == "archon_tasks":
            def _insert(payload: dict) -> MagicMock:
                row = {"id": f"task-atomic-{len(self.inserted_tasks) + 1}", **payload}
                self.inserted_tasks.append(row)
                self.events.append(("insert", dict(row)))
                q = MagicMock()
                q.execute.return_value = SimpleNamespace(data=[row])
                return q

            def _update(payload: dict) -> MagicMock:
                self.update_calls.append(dict(payload))
                self.events.append(("update", dict(payload)))
                q = MagicMock()
                q.eq.return_value.execute.return_value = SimpleNamespace(data=[payload])
                return q

            tbl.insert.side_effect = _insert
            tbl.update.side_effect = _update
        elif name == "leads":
            tbl.select.return_value.in_.return_value.execute.return_value = SimpleNamespace(
                data=[{"company_name": "單筆科技"}]
            )
        else:
            tbl.select.return_value.limit.return_value.execute.return_value = SimpleNamespace(data=[{"id": "proj-1"}])
            tbl.insert.return_value.execute.return_value = SimpleNamespace(data=[{}])
        return tbl


@pytest.mark.asyncio
@pytest.mark.parametrize("lead_count", [1, 3])
async def test_case_l_single_and_multi_lead_atomic_candidate_leads_before_dispatch_and_consumption(lead_count: int) -> None:
    """Real run_market_report -> TaskService.create_task writes candidate_leads atomically BEFORE assignment notification, for both 1 and N leads."""
    rec_sb = _RecordingTaskSupabase()
    real_task_svc = TaskService(supabase_client=rec_sb)  # type: ignore[arg-type]

    def _record_notify(task_id: str, agent_id: str) -> None:
        # Assert metadata is ALREADY present in DB when dispatch notification fires!
        created = next(t for t in rec_sb.inserted_tasks if t["id"] == task_id)
        assert isinstance(created.get("metadata"), dict)
        assert len(created["metadata"].get("candidate_leads") or []) == lead_count
        rec_sb.events.append(("notify_dispatch", {"task_id": task_id, "agent_id": agent_id}))

    real_task_svc._notify_ai_agent_of_assignment = _record_notify  # type: ignore[method-assign]
    leads = [
        {
            "id": f"lead-uuid-{i}",
            "company_name": f"目標企業{i}",
            "job_title": f"AI 架構師 {i}",
            "enrichment_score": 95 - i,
            "identified_need": "多代理系統整合",
            "industry": "科技業",
        }
        for i in range(lead_count)
    ]

    with (
        patch("src.server.services.scheduler.jobs.leads_patrol.get_supabase_client", return_value=rec_sb),
        patch("src.server.services.scheduler.jobs.leads_patrol.log_patrol_event"),
        patch("src.server.services.scheduler.jobs.leads_patrol.fetch_qualified_leads_since", return_value=leads),
        patch("src.server.services.scheduler.utils.load_scheduler_config", return_value=SchedulerConfig()),
        patch("src.server.services.scheduler.utils.get_default_project_id", return_value="proj-1"),
        patch("src.server.services.settings_service.load_settings_model", return_value=BlogQualityConfig(blog_candidate_fallback_limit=3)),
        patch("src.server.services.scheduler_service.scheduler_service._get_last_run", AsyncMock(return_value=datetime.now(UTC))),
        patch("src.server.services.projects.task_service.task_service", real_task_svc),
    ):
        ok = await run_market_report()

    assert ok is True
    assert len(rec_sb.inserted_tasks) == 1
    assert len(rec_sb.update_calls) == 0  # ZERO post-create update race!
    assert [ev[0] for ev in rec_sb.events] == ["insert", "notify_dispatch"]

    # Consumer resolves exact lead_id and company_name (even for single lead!)
    task_row = rec_sb.inserted_tasks[0]
    entries = resolve_daily_candidate_entries(task_row, task_row["title"])
    assert len(entries) == lead_count
    assert entries[0]["lead_id"] == "lead-uuid-0"
    assert entries[0]["company_name"] == "目標企業0"


@pytest.mark.asyncio
async def test_case_l_draft_from_leads_writes_lead_ids_metadata_atomically() -> None:
    """BlogGenerator.draft_from_leads also writes metadata.lead_ids atomically in create_task with zero post-create update."""
    rec_sb = _RecordingTaskSupabase()
    real_task_svc = TaskService(supabase_client=rec_sb)  # type: ignore[arg-type]
    real_task_svc._notify_ai_agent_of_assignment = lambda *, task_id, agent_id: rec_sb.events.append(("notify", {"id": task_id, "agent": agent_id}))  # type: ignore[method-assign]
    gen = BlogGenerator(rec_sb)  # type: ignore[arg-type]

    with patch("src.server.services.projects.task_service.task_service", real_task_svc):
        ok, res = await gen.draft_from_leads(["lead-single-1"])

    assert ok is True and res["task_id"] == "task-atomic-1"
    assert len(rec_sb.update_calls) == 0
    assert rec_sb.inserted_tasks[0]["metadata"] == {"lead_ids": ["lead-single-1"]}
    assert rec_sb.inserted_tasks[0]["assignee_id"] == AgentUUIDs.MARKET_BOT
