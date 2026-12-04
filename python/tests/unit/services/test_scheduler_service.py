from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from apscheduler.triggers.cron import CronTrigger

from src.server.services.scheduler.jobs.patrol import is_hf_awake
from src.server.services.scheduler_service import scheduler_service


def test_is_hf_awake_boundary_conditions():
    """
    Test boundary conditions for Hugging Face Sleep Awareness (17:18 ~ 07:20 CST).
    """
    # 17:17 CST -> Awake (True)
    cst_17_17 = datetime(2026, 6, 8, 17, 17, tzinfo=timezone(timedelta(hours=8)))
    with patch("src.server.services.scheduler.jobs.patrol.datetime") as mock_datetime:
        mock_datetime.now.return_value = cst_17_17
        assert is_hf_awake() is True

    # 17:18 CST -> Sleep (False)
    cst_17_18 = datetime(2026, 6, 8, 17, 18, tzinfo=timezone(timedelta(hours=8)))
    with patch("src.server.services.scheduler.jobs.patrol.datetime") as mock_datetime:
        mock_datetime.now.return_value = cst_17_18
        assert is_hf_awake() is False

    # 07:20 CST -> Sleep (False)
    cst_07_20 = datetime(2026, 6, 8, 7, 20, tzinfo=timezone(timedelta(hours=8)))
    with patch("src.server.services.scheduler.jobs.patrol.datetime") as mock_datetime:
        mock_datetime.now.return_value = cst_07_20
        assert is_hf_awake() is False

    # 07:21 CST -> Awake (True)
    cst_07_21 = datetime(2026, 6, 8, 7, 21, tzinfo=timezone(timedelta(hours=8)))
    with patch("src.server.services.scheduler.jobs.patrol.datetime") as mock_datetime:
        mock_datetime.now.return_value = cst_07_21
        assert is_hf_awake() is True


@pytest.mark.asyncio
async def test_scheduler_jobs_configuration():
    """
    Verify scheduler jobs are configured using correct CronTriggers.
    """
    # Initialize scheduler configuration
    await scheduler_service._schedule_jobs()
    assert scheduler_service._scheduler is not None
    jobs = scheduler_service._scheduler.get_jobs()

    # Create mapping of job ids to their triggers
    job_triggers = {job.id: job.trigger for job in jobs}

    # Verify alice_auto_fetch uses IntervalTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    alice_trigger = job_triggers.get("alice_auto_fetch_recurring")
    assert isinstance(alice_trigger, IntervalTrigger)
    assert alice_trigger.interval.total_seconds() == 12 * 3600

    # Verify token_analysis daily cron schedule (CST 08:20 -> hour=8, minute=20)
    token_trigger = job_triggers.get("token_analysis_recurring")
    assert isinstance(token_trigger, CronTrigger)
    assert str(token_trigger.timezone) == "Asia/Taipei"

    token_hour_field = next(f for f in token_trigger.fields if f.name == "hour")
    token_minute_field = next(f for f in token_trigger.fields if f.name == "minute")
    from src.server.schemas.settings import SchedulerConfig
    config = SchedulerConfig()
    assert str(token_hour_field) == str(config.dynamic_token_analysis_hour)
    assert str(token_minute_field) == str(config.dynamic_token_analysis_minute)

    # By default (enable_engineering_audit_jobs=False), low-ROI engineering audit & model_verification jobs are skipped
    assert "meta_twin_audit_recurring" not in job_triggers
    assert "monthly_agent_rules_compaction_recurring" not in job_triggers
    assert "infrastructure_audit_recurring" not in job_triggers
    assert "model_verification" not in job_triggers
    assert "system_probe_initial" not in job_triggers
    assert "task_dispatcher_initial" not in job_triggers
    dispatcher_job = next(j for j in jobs if j.id == "task_dispatcher")
    assert dispatcher_job.max_instances == 1
    whitelist_trigger = job_triggers.get("whitelist_crawler_patrol_recurring")
    assert isinstance(whitelist_trigger, CronTrigger)
    assert str(next(f for f in whitelist_trigger.fields if f.name == "day_of_week")) == config.whitelist_crawler_patrol_days
    assert len(job_triggers) == 21

    # When explicitly enabled via ENABLE_ENGINEERING_AUDIT_JOBS=True, verify monthly_agent_rules_compaction
    with patch(
        "src.server.services.settings_service.SettingsService.get_all_settings",
        return_value={"ENABLE_ENGINEERING_AUDIT_JOBS": True},
    ):
        await scheduler_service._schedule_jobs()
        enabled_triggers = {job.id: job.trigger for job in scheduler_service._scheduler.get_jobs()}

    agent_rules_trigger = enabled_triggers.get("monthly_agent_rules_compaction_recurring")
    assert isinstance(agent_rules_trigger, CronTrigger)
    assert str(agent_rules_trigger.timezone) == "Asia/Taipei"
    rules_day_field = next(f for f in agent_rules_trigger.fields if f.name == "day")
    rules_hour_field = next(f for f in agent_rules_trigger.fields if f.name == "hour")
    rules_minute_field = next(f for f in agent_rules_trigger.fields if f.name == "minute")
    assert str(rules_day_field) == str(config.monthly_agent_rules_compaction_day)
    assert str(rules_hour_field) == str(config.monthly_agent_rules_compaction_hour)
    assert str(rules_minute_field) == str(config.monthly_agent_rules_compaction_minute)

@pytest.mark.asyncio
async def test_should_run_daily_dynamic_reasons():
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch

    from apscheduler.triggers.cron import CronTrigger

    from src.server.services.scheduler_service import scheduler_service

    # 建立亞洲台北時區
    TAIPEI_TZ = timezone(timedelta(hours=8))

    trigger = CronTrigger(day_of_week='tue,wed,fri', hour=10, minute=25, timezone='Asia/Taipei')

    with patch("src.server.services.scheduler_service.datetime") as mock_datetime:
        # 情境 A: 當前時間 < 目標時間 (例如 09:05，禮拜二)
        mock_datetime.now.return_value = datetime(2026, 9, 1, 9, 5, tzinfo=TAIPEI_TZ) # 2026-09-01 is Tuesday
        with patch.object(scheduler_service, "_get_last_run", return_value=None):
            should_run, reason = await scheduler_service._should_run_daily("test_job", trigger)
            assert should_run is False
            assert "Time not reached" in reason

        # 情境 B: 非排程日 (例如 11:00，禮拜四)
        mock_datetime.now.return_value = datetime(2026, 9, 3, 11, 0, tzinfo=TAIPEI_TZ) # 2026-09-03 is Thursday
        with patch.object(scheduler_service, "_get_last_run", return_value=None):
            should_run, reason = await scheduler_service._should_run_daily("test_job", trigger)
            assert should_run is False
            assert "Not scheduled for thu" in reason

        # 情境 C: 同日重複觸發 (今日已執行)
        mock_datetime.now.return_value = datetime(2026, 9, 4, 11, 0, tzinfo=TAIPEI_TZ) # 2026-09-04 is Friday, time > 10:25
        last_run_time = datetime(2026, 9, 4, 10, 25, tzinfo=TAIPEI_TZ)
        with patch.object(scheduler_service, "_get_last_run", return_value=last_run_time):
            should_run, reason = await scheduler_service._should_run_daily("test_job", trigger)
            assert should_run is False
            assert "Already run today at" in reason

        # 情境 D: 正常觸發
        mock_datetime.now.return_value = datetime(2026, 9, 4, 11, 0, tzinfo=TAIPEI_TZ)
        last_run_time = datetime(2026, 9, 3, 10, 25, tzinfo=TAIPEI_TZ) # Yesterday
        with patch.object(scheduler_service, "_get_last_run", return_value=last_run_time):
            should_run, reason = await scheduler_service._should_run_daily("test_job", trigger)
            assert should_run is True
            assert reason == ""


@pytest.mark.asyncio
async def test_run_monthly_agent_rules_compaction_physical(tmp_path, mock_supabase_db):
    """
    Physical disk and stateful DB test for run_monthly_agent_rules_compaction:
    Verifies hallucinated dates are stripped, duplicate blocks are deduplicated,
    entries are capped at 5 core rules per file, and a real row is inserted into archon_logs
    without mocking LogService.create_log_entry.
    """
    from src.server.services.log_service import LogService
    from src.server.services.scheduler.jobs import agent_rules_compaction
    from src.server.services.scheduler.jobs.agent_rules_compaction import (
        run_monthly_agent_rules_compaction,
    )

    # Bind log_service to the stateful in-memory database (no method mocking!)
    agent_rules_compaction.log_service = LogService(supabase_client=mock_supabase_db)

    sample_md = tmp_path / "type_guardian.md"
    sample_md.write_text(
        "# TypeGuardian Guidelines (Consolidated)\n\n"
        "## 2024-05-18 - Rule Alpha\n"
        "**Learning:** First learning.\n\n"
        "## 2023-11-02 - Rule Alpha\n"
        "**Learning:** Duplicate title should be removed.\n\n"
        "## 2025-01-10 - Rule Beta\n"
        "**Learning:** Second learning.\n\n"
        "## Rule Gamma\n"
        "**Learning:** Second learning.\n\n"
        "## 4. Rule Delta\n"
        "**Learning:** Third unique learning.\n\n"
        "## 2024-05-19 - Rule Epsilon\n"
        "**Learning:** Fourth unique learning.\n\n"
        "## 2024-05-20 - Rule Zeta\n"
        "**Learning:** Fifth unique learning.\n\n"
        "## 2024-05-21 - Rule Eta (Excess 6th Rule)\n"
        "**Learning:** Sixth unique learning should be truncated.\n",
        encoding="utf-8",
    )

    stats = await run_monthly_agent_rules_compaction(rules_dir=tmp_path)
    assert stats["files_scanned"] == 1
    assert stats["files_modified"] == 1
    assert stats["entries_before"] == 8
    assert stats["entries_after"] == 5

    # Query archon_logs table directly to verify real LogService.create_log_entry execution
    logs_rows = mock_supabase_db.table("archon_logs").select("*").execute().data
    assert len(logs_rows) == 1
    log_row = logs_rows[0]
    assert log_row["source"] == "clockwork-scheduler"
    assert log_row["level"] == "INFO"
    assert log_row["details"]["user_input"] == "monthly_agent_rules_compaction"
    assert "entries 8 -> 5" in log_row["message"]

    compacted = sample_md.read_text(encoding="utf-8")
    assert "2024-05-18" not in compacted
    assert "2023-11-02" not in compacted
    assert "2025-01-10" not in compacted
    assert "## 1. Rule Alpha" in compacted
    assert "## 2. Rule Beta" in compacted
    assert "## 3. Rule Delta" in compacted
    assert "## 4. Rule Epsilon" in compacted
    assert "## 5. Rule Zeta" in compacted
    assert "Rule Eta" not in compacted

    # Running a second time should work idempotently (0 modified)
    stats_second = await run_monthly_agent_rules_compaction(rules_dir=tmp_path)
    assert stats_second["files_modified"] == 0
    assert len(mock_supabase_db.table("archon_logs").select("*").execute().data) == 2


@pytest.mark.asyncio
async def test_trigger_stateful_daily_event_tuple_unpacking_and_false_return():
    """
    Verifies _trigger_stateful_daily_event properly unpacks (should_run, reason)
    and does not update last_run when job_func returns False.
    """
    from unittest.mock import AsyncMock, MagicMock

    mock_sched = MagicMock()
    scheduler_service._scheduler = mock_sched

    # Case 1: _should_run_daily returns (False, "Already run today") -> job_func must NOT run
    job_func = AsyncMock(return_value=True)
    with (
        patch.object(scheduler_service, "_should_run_daily", new_callable=AsyncMock, return_value=(False, "Already run today")),
        patch.object(scheduler_service, "_update_last_run", new_callable=AsyncMock) as mock_update,
    ):
        scheduler_service._trigger_stateful_daily_event(job_func, "bob_market_report")
        wrapper = mock_sched.add_job.call_args[0][0]
        await wrapper()
        job_func.assert_not_awaited()
        mock_update.assert_not_awaited()

    # Case 2: _should_run_daily returns (True, ""), but job_func returns False (0 leads) -> last_run must NOT update
    job_func_noop = AsyncMock(return_value=False)
    with (
        patch.object(scheduler_service, "_should_run_daily", new_callable=AsyncMock, return_value=(True, "")),
        patch.object(scheduler_service, "_update_last_run", new_callable=AsyncMock) as mock_update,
    ):
        scheduler_service._trigger_stateful_daily_event(job_func_noop, "bob_market_report")
        wrapper = mock_sched.add_job.call_args[0][0]
        await wrapper()
        job_func_noop.assert_awaited_once()
        mock_update.assert_not_awaited()


def test_agent_dispatcher_normalizes_display_name_and_market_intelligence_titles():
    """
    Verifies MarketBot display name and both 'Market Intelligence' and 'Daily Market Intelligence'
    titles route to DailyMarketReportStrategy instead of falling through to DefaultLLMStrategy.
    """
    from src.server.services.agents.dispatcher import DailyMarketReportStrategy, agent_dispatcher
    from src.server.services.scheduler.utils import normalize_agent_identity
    from src.server.services.shared_constants import AgentUUIDs

    canon_id, disp_name = normalize_agent_identity("MarketBot (Sales)")
    assert canon_id == AgentUUIDs.MARKET_BOT
    assert disp_name == "MarketBot (Sales)"

    s1 = agent_dispatcher.get_strategy("MarketBot (Sales)", {"title": "Market Intelligence (2026-11-02)"})
    s2 = agent_dispatcher.get_strategy(AgentUUIDs.MARKET_BOT, {"title": "Daily Market Intelligence (2026-11-02)"})
    assert isinstance(s1, DailyMarketReportStrategy)
    assert isinstance(s2, DailyMarketReportStrategy)


@pytest.mark.asyncio
async def test_schedule_stateful_job_skips_last_run_on_false():
    from unittest.mock import AsyncMock, MagicMock

    mock_sched = MagicMock()
    job_func_fail = AsyncMock(return_value=False)
    trigger = CronTrigger(hour=9, minute=0, timezone="Asia/Taipei")

    with (
        patch.object(scheduler_service, "_scheduler", mock_sched),
        patch.object(scheduler_service, "_should_run_scheduled_job", new_callable=AsyncMock, return_value=(True, "")),
        patch.object(scheduler_service, "_update_last_run", new_callable=AsyncMock) as mock_update,
    ):
        await scheduler_service._schedule_stateful_job(
            job_func_fail, "alice_auto_fetch", 5, scheduler_service._should_run_scheduled_job, trigger
        )
        wrapper = mock_sched.add_job.call_args_list[0][0][0]
        await wrapper()
        job_func_fail.assert_awaited_once()
        mock_update.assert_not_awaited()


@pytest.mark.asyncio
async def test_acquire_job_lease_prevents_concurrent_duplicate_run():
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    recent_iso = datetime.now(UTC).isoformat()
    svc_mock = MagicMock()
    svc_mock.get_setting.return_value = recent_iso

    with patch("src.server.services.settings_service.SettingsService", return_value=svc_mock):
        acquired = await scheduler_service._acquire_job_lease("daily_executive_summary", cooldown_secs=120)
    assert acquired is False
    svc_mock.set_setting.assert_not_called()

    svc_mock.get_setting.return_value = None
    with patch("src.server.services.settings_service.SettingsService", return_value=svc_mock):
        acquired_fresh = await scheduler_service._acquire_job_lease("daily_executive_summary", cooldown_secs=120)
    assert acquired_fresh is True
    svc_mock.set_setting.assert_called_once()


@pytest.mark.asyncio
async def test_task_dispatcher_clears_reclaimed_retry_before_dispatch():
    from unittest.mock import AsyncMock, MagicMock

    from src.server.services.scheduler.jobs import task_dispatcher

    updated_payloads = []
    mock_sb = MagicMock()

    def _exec(query, context=""):
        if "Clear reclaimed_retry" in context:
            updated_payloads.append(query)
            return True, {"data": []}
        if "Fetch recurring and reclaimed tasks" in context:
            return True, {
                "data": [
                    {
                        "id": "task-retry-1",
                        "title": "Stuck Task",
                        "assignee_id": "ai-dev-bot",
                        "metadata": {"reclaim_count": 1, "reclaimed_retry": True},
                    }
                ]
            }
        return True, {"data": []}

    mock_repo = MagicMock()
    mock_repo.execute_query.side_effect = _exec
    mock_agent = MagicMock()
    mock_agent.run_agent_task = AsyncMock()
    mock_settings = MagicMock()
    mock_settings.get_all_settings.return_value = {}

    with (
        patch("src.server.services.scheduler.jobs.task_dispatcher.get_supabase_client", return_value=mock_sb),
        patch("src.server.repositories.base_repository.BaseRepository", return_value=mock_repo),
        patch("src.server.services.settings_service.SettingsService", return_value=mock_settings),
        patch("src.server.services.agent_service.agent_service", mock_agent),
    ):
        await task_dispatcher.run_task_dispatcher()

    mock_sb.table("archon_tasks").update.assert_any_call(
        {"metadata": {"reclaim_count": 1, "reclaimed_retry": False}}
    )
    mock_agent.run_agent_task.assert_awaited_once_with(task_id="task-retry-1", agent_id="ai-dev-bot")


@pytest.mark.asyncio
async def test_should_run_scheduled_job_handles_interval_execution_drift():
    from unittest.mock import AsyncMock

    from apscheduler.triggers.interval import IntervalTrigger

    trigger = IntervalTrigger(hours=12)
    # Finished 15m after start -> 11h45m elapsed at next 12h tick -> must run (>= 10h48m)
    drifted_last_run = datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=11, minutes=45)
    with patch.object(scheduler_service, "_get_last_run", new=AsyncMock(return_value=drifted_last_run)):
        should_run, reason = await scheduler_service._should_run_scheduled_job("alice_auto_fetch", trigger=trigger)
    assert should_run is True
    assert reason == ""


def test_manual_job_map_and_last_run_prefix_ssot():
    job_map = scheduler_service.get_manual_job_map()
    assert "whitelist_crawler_patrol" in job_map
    assert "weekly_executive_summary" in job_map
    assert "monthly_executive_summary" in job_map
    assert "model_verification" not in job_map

    with patch("src.server.config.config.get_config") as mock_cfg:
        mock_cfg.return_value.archon_env = "HF"
        assert scheduler_service.last_run_prefix() == "HF_LAST_RUN_"
        mock_cfg.return_value.archon_env = "HF_"
        assert scheduler_service.last_run_prefix() == "HF_LAST_RUN_"


def test_supervisor_config_independent_of_apscheduler_and_fallback_header():
    from src.server.services.agent_registry import get_agent_config
    from src.server.services.agent_service import AgentService
    from src.server.services.shared_constants import AgentUUIDs, normalize_agent_identity

    canon_id, _ = normalize_agent_identity(AgentUUIDs.SUPERVISOR)
    assert canon_id == AgentUUIDs.SUPERVISOR

    with patch.dict("sys.modules", {"apscheduler": None, "apscheduler.triggers": None}):
        cfg = get_agent_config(AgentUUIDs.SUPERVISOR)
    assert cfg is not None

    err_header = AgentService._format_fallback_header("Supervisor Error: No module named 'apscheduler'")
    assert "No module named 'apscheduler'" in err_header
    assert "未能在時限內收斂" not in err_header
    timeout_header = AgentService._format_fallback_header("Workflow execution timeout after 300s")
    assert "未能在時限內收斂" in timeout_header







