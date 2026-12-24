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

    assert "model_verification" not in job_triggers
    assert "system_probe_initial" not in job_triggers
    assert "task_dispatcher_initial" not in job_triggers
    dispatcher_job = next(j for j in jobs if j.id == "task_dispatcher")
    assert dispatcher_job.max_instances == 1
    whitelist_trigger = job_triggers.get("whitelist_crawler_patrol_recurring")
    assert isinstance(whitelist_trigger, CronTrigger)
    assert str(next(f for f in whitelist_trigger.fields if f.name == "day_of_week")) == config.whitelist_crawler_patrol_days
    assert len(job_triggers) == 21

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

    class _DuplicateLockTable:
        def insert(self, _payload):
            return self

        def execute(self):
            raise RuntimeError("23505 duplicate key value violates unique constraint")

    class _FakeSb:
        def table(self, _name):
            return _DuplicateLockTable()

    svc_atomic = MagicMock(supabase_client=_FakeSb())
    svc_atomic.get_setting.return_value = None
    with patch("src.server.services.settings_service.SettingsService", return_value=svc_atomic):
        acquired_race = await scheduler_service._acquire_job_lease("daily_executive_summary", cooldown_secs=900)
    assert acquired_race is False
    svc_atomic.set_setting.assert_not_called()


@pytest.mark.asyncio
async def test_schedule_stateless_guards_patrols_with_lease_and_exempts_task_dispatcher():
    from unittest.mock import AsyncMock, MagicMock

    added: dict[str, tuple[object, bool]] = {}
    fake_sched = MagicMock()

    def _capture(fn, **_kw):
        added[_kw["id"]] = (fn, True)

    fake_sched.add_job.side_effect = _capture
    with patch.object(scheduler_service, "_scheduler", fake_sched):
        patrol_fn = AsyncMock(return_value="ok")
        disp_fn = AsyncMock(return_value="disp")
        scheduler_service._schedule_stateless(patrol_fn, "system_probe", 1, 60)
        scheduler_service._schedule_stateless(disp_fn, "task_dispatcher", 3, 15, use_lease=False)

    with patch.object(scheduler_service, "_acquire_job_lease", new=AsyncMock(return_value=False)):
        res_patrol = await added["system_probe"][0]()  # type: ignore[operator]
        res_disp = await added["task_dispatcher"][0]()  # type: ignore[operator]
    assert res_patrol is None
    patrol_fn.assert_not_awaited()
    assert res_disp == "disp"
    disp_fn.assert_awaited_once()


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
    mock_repo.execute_query_async = AsyncMock(side_effect=_exec)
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







