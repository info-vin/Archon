"""
Scheduler Service (Phase 5.9.17: DRY Refactoring & Dynamic Times)

The central Clockwork engine for Archon.
Implements a consistent Lifecycle & State-Driven architecture:
1. Stateless Patrols (High frequency)
2. Stateful Daily Jobs (Run once per UTC day)
3. Stateful Bi-weekly Maintenance (Run once every 14 days)
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from tenacity import retry, stop_after_attempt, wait_chain, wait_fixed

from src.server.config.logfire_config import get_logger
from src.server.services.report_service import report_service
from src.server.services.scheduler.jobs import (
    cleanup_patrol,
    crawler_patrol,
    leads_patrol,
    patrol,
    sales_radar_patrol,
    sentinel_patrol,
    task_dispatcher,
)
from src.server.services.scheduler.utils import (
    acquire_job_lease_flow,
    get_last_run_flow,
    get_system_timezone,
    load_scheduler_config,
    should_run_daily_flow,
    should_run_scheduled_job_flow,
    update_last_run_flow,
)

logger = get_logger(__name__)

API_RETRY_POLICY = retry(
    stop=stop_after_attempt(6),
    wait=wait_chain(*[wait_fixed(m * 60) for m in [5, 15, 45, 120, 240]]),
    reraise=True,
)

class SchedulerService:
    _instance = None
    _scheduler = None

    def __new__(cls) -> "SchedulerService":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._scheduler = AsyncIOScheduler(job_defaults={'misfire_grace_time': 600})
        return cls._instance

    async def start(self) -> None:
        if self._scheduler and not self._scheduler.running:
            logger.info("🕒 Clockwork: Starting Lifecycle-Driven Scheduler Service...")
            await self._schedule_jobs()
            self._scheduler.start()
            try:
                from src.server.services.scheduler.jobs.leads_patrol import check_and_resume_dag
                await check_and_resume_dag(self)
            except Exception as e:
                logger.error(f"Failed to run L2 DAG catchup: {e}")
        else:
            logger.warning("Clockwork: Scheduler already running.")

    def shutdown(self) -> None:
        if self._scheduler and self._scheduler.running:
            logger.info("🛑 Clockwork: Shutting down Scheduler...")
            self._scheduler.shutdown()

    @staticmethod
    def last_run_prefix() -> str:
        from src.server.config.config import get_config

        env_prefix = get_config().archon_env
        if env_prefix and not env_prefix.endswith("_"):
            env_prefix += "_"
        return f"{env_prefix}LAST_RUN_"

    @classmethod
    def _last_run_key(cls, job_id: str) -> str:
        return f"{cls.last_run_prefix()}{job_id.upper()}"

    async def _update_last_run(self, job_id: str, supabase: Any = None) -> None:
        await update_last_run_flow(self._last_run_key(job_id), job_id, supabase=supabase)

    async def _get_last_run(self, job_id: str, supabase: Any = None) -> datetime | None:
        return await get_last_run_flow(self._last_run_key(job_id), supabase=supabase)

    async def _should_run_daily(self, job_id: str, trigger: CronTrigger | None = None) -> tuple[bool, str]:
        return await should_run_daily_flow(job_id, trigger, self._get_last_run, now_fn=datetime.now)

    async def _should_run_scheduled_job(self, job_id: str, trigger: BaseTrigger | None = None) -> tuple[bool, str]:
        return await should_run_scheduled_job_flow(job_id, trigger, self._get_last_run, now_fn=datetime.now)

    def _schedule_stateless(
        self, job_func: Callable[..., Any], job_id: str, delay_mins: int, interval_mins: int, *, use_lease: bool = True
    ) -> None:
        if not self._scheduler:
            return

        async def _guarded_job() -> Any:
            if use_lease and not await self._acquire_job_lease(job_id, cooldown_secs=max(60, interval_mins * 50)):
                logger.info(f"⏭️ Stateless: Skipped '{job_id}' (Active cross-instance lease)")
                return None
            return await job_func()

        next_run = datetime.now(UTC) + timedelta(minutes=delay_mins)
        self._scheduler.add_job(
            _guarded_job,
            trigger=IntervalTrigger(minutes=interval_mins),
            id=job_id,
            replace_existing=True,
            max_instances=1,
            next_run_time=next_run,
        )
        logger.info(f"✅ Scheduled Stateless: {job_id} (Start: +{delay_mins}m, Loop: {interval_mins}m)")

    async def _acquire_job_lease(self, job_id: str, cooldown_secs: int | None = None) -> bool:
        return await acquire_job_lease_flow(job_id, cooldown_secs=cooldown_secs)

    def _build_stateful_wrapper(
        self,
        job_func: Callable[..., Any],
        job_id: str,
        check_func: Callable[..., Any],
        *,
        trigger: BaseTrigger | None = None,
        label: str = "🕒 Clockwork",
    ) -> Callable[[], Any]:
        async def wrapper() -> None:
            should_run, reason = await check_func(job_id, trigger=trigger) if trigger is not None else await check_func(job_id)
            if should_run:
                if not await self._acquire_job_lease(job_id):
                    logger.info(f"⏭️ {label.split(' ', 1)[-1]}: Skipped '{job_id}' (Active cross-instance lease)")
                    return
                logger.info(f"{label}: Executing stateful job '{job_id}'")
                try:
                    result = await job_func()
                    if result is not False:
                        await self._update_last_run(job_id)
                except Exception as e:
                    logger.error(f"Job {job_id} failed: {e}")
                    raise
            else:
                logger.info(f"⏭️ {label.split(' ', 1)[-1]}: Skipped '{job_id}' ({reason})")

        return wrapper

    async def _schedule_stateful_job(self, job_func: Callable[..., Any], job_id: str, delay_mins: int, check_func: Callable[..., Any], trigger: BaseTrigger) -> None:
        if not self._scheduler:
            return
        wrapper = self._build_stateful_wrapper(job_func, job_id, check_func, trigger=trigger, label="🕒 Clockwork")
        run_time = datetime.now(UTC) + timedelta(minutes=delay_mins)
        self._scheduler.add_job(wrapper, trigger=DateTrigger(run_date=run_time), id=f"{job_id}_catchup", replace_existing=True)
        self._scheduler.add_job(wrapper, trigger=trigger, id=f"{job_id}_recurring", replace_existing=True)
        logger.info(f"✅ Scheduled Stateful: {job_id} (Catchup: +{delay_mins}m, Cron: {trigger})")

    def _trigger_stateful_daily_event(self, job_func: Callable[..., Any], job_id: str) -> None:
        if not self._scheduler:
            return
        wrapper = self._build_stateful_wrapper(job_func, job_id, self._should_run_daily, label="🔗 Event-Driven")
        self._scheduler.add_job(wrapper, id=f"{job_id}_event", replace_existing=True)

    def _parse_dynamic_hf_time(self, config: Any, offset_hours: int) -> tuple[int, int]:
        start_str = config.hf_sleep_start
        try:
            sh, sm = map(int, start_str.split(":"))
        except Exception:
            sh, sm = 20, 18
        total_mins = (sh * 60 + sm - (offset_hours * 60)) % (24 * 60)
        return total_mins // 60, total_mins % 60

    async def _schedule_jobs(self) -> None:
        if not self._scheduler:
            return

        config = load_scheduler_config()
        tz = get_system_timezone()

        self._scheduler.configure(job_defaults={'misfire_grace_time': config.scheduler_misfire_grace_time})

        # --- Category 1: Stateless Patrols ---
        self._schedule_stateless(self._run_system_probe, "system_probe", 1, config.system_probe_interval_mins)
        self._schedule_stateless(self._run_log_patrol, "log_patrol", 2, config.log_patrol_interval_mins)
        self._schedule_stateless(self._run_task_dispatcher, "task_dispatcher", 3, config.task_dispatcher_interval_mins, use_lease=False)

        # --- Category 2: Stateful Daily Jobs ---
        await self._schedule_stateful_job(self._cleanup_system_probes, "system_probe_cleanup", 5, self._should_run_daily, CronTrigger(hour=config.system_probe_cleanup_hour, minute=config.system_probe_cleanup_minute, timezone=tz))
        await self._schedule_stateful_job(self._run_prune_stale_leads, "prune_stale_leads", 15, self._should_run_daily, CronTrigger(hour=config.prune_stale_leads_hour, minute=config.prune_stale_leads_minute, timezone=tz))
        await self._schedule_stateful_job(self._analyze_token_usage, "token_analysis", 20, self._should_run_daily, CronTrigger(hour=config.dynamic_token_analysis_hour, minute=config.dynamic_token_analysis_minute, timezone=tz))
        await self._schedule_stateful_job(self._run_business_sentinel, "business_sentinel", 25, self._should_run_daily, CronTrigger(hour=config.business_sentinel_hour, minute=config.business_sentinel_minute, timezone=tz))
        await self._schedule_stateful_job(self._run_daily_executive_summary, "daily_executive_summary", 30, self._should_run_daily, CronTrigger(hour=config.dynamic_daily_summary_hour, minute=config.dynamic_daily_summary_minute, timezone=tz))

        # --- Category 3: Stateful Periodic / Weekly / Monthly Business Jobs ---
        weekly_h, weekly_m = self._parse_dynamic_hf_time(config, offset_hours=2)
        await self._schedule_stateful_job(self._run_auto_fetch_leads, "alice_auto_fetch", 5, self._should_run_scheduled_job, IntervalTrigger(hours=config.alice_auto_fetch_interval_hours))
        await self._schedule_stateful_job(self._run_whitelist_crawler_patrol, "whitelist_crawler_patrol", 28, self._should_run_scheduled_job, CronTrigger(day_of_week=config.whitelist_crawler_patrol_days, hour=config.whitelist_crawler_patrol_hour, minute=config.whitelist_crawler_patrol_minute, timezone=tz))
        await self._schedule_stateful_job(self._run_weekly_executive_summary, "weekly_executive_summary", 38, self._should_run_scheduled_job, CronTrigger(day_of_week=config.weekly_executive_summary_days, hour=weekly_h, minute=weekly_m, timezone=tz))
        await self._schedule_stateful_job(self._run_monthly_executive_summary, "monthly_executive_summary", 42, self._should_run_scheduled_job, CronTrigger(day=config.monthly_summary_day, hour=config.monthly_summary_hour, minute=config.monthly_summary_minute, timezone=tz))

    # Delegation Methods
    async def _run_system_probe(self) -> None: await patrol.run_system_probe()
    async def _run_log_patrol(self) -> None: await patrol.run_log_patrol()
    async def _cleanup_system_probes(self) -> bool: return await cleanup_patrol.cleanup_system_probes()
    async def _run_prune_stale_leads(self) -> bool: return await leads_patrol.run_prune_stale_leads()
    async def _run_whitelist_crawler_patrol(self) -> int: return await crawler_patrol.run_whitelist_crawler_patrol()
    async def _analyze_token_usage(self) -> bool: return await sentinel_patrol.analyze_token_usage()
    async def _run_business_sentinel(self) -> bool: return await sentinel_patrol.run_business_sentinel()
    async def run_business_sentinel(self) -> bool: return await sentinel_patrol.run_business_sentinel()
    @API_RETRY_POLICY
    async def _run_daily_executive_summary(self) -> None:
        await report_service.generate_daily_executive_summary()

    @API_RETRY_POLICY
    async def _run_weekly_executive_summary(self) -> None:
        await report_service.generate_weekly_executive_summary()

    @API_RETRY_POLICY
    async def _run_monthly_executive_summary(self) -> None:
        await report_service.generate_monthly_executive_summary()
    async def _run_task_dispatcher(self) -> None: await task_dispatcher.run_task_dispatcher()

    def trigger_lead_downstream_events(self) -> list[str]:
        """Trigger event-driven sales radar and market report jobs via stateful daily events."""
        triggered: list[str] = []
        for job_id, job_func in (
            ("alice_sales_radar", self._run_alice_sales_radar),
            ("bob_market_report", self._run_market_report),
        ):
            self._trigger_stateful_daily_event(job_func, job_id)
            triggered.append(job_id)
        return triggered

    @API_RETRY_POLICY
    async def _run_auto_fetch_leads(self) -> bool:
        ok = await leads_patrol.run_auto_fetch_leads()
        if ok:
            self.trigger_lead_downstream_events()
        return ok

    @API_RETRY_POLICY
    async def _run_alice_sales_radar(self) -> bool:
        return await sales_radar_patrol.run_alice_sales_radar()

    @API_RETRY_POLICY
    async def _run_market_report(self) -> bool:
        return await leads_patrol.run_market_report()

    @staticmethod
    def build_manual_job_map(svc: Any) -> dict[str, Callable[..., Any]]:
        """SSOT map of manually triggerable Clockwork jobs for admin & internal routes."""
        return {
            "system_probe": svc._run_system_probe,
            "log_patrol": svc._run_log_patrol,
            "task_dispatcher": svc._run_task_dispatcher,
            "system_probe_cleanup": svc._cleanup_system_probes,
            "alice_auto_fetch": svc._run_auto_fetch_leads,
            "alice_sales_radar": svc._run_alice_sales_radar,
            "bob_market_report": svc._run_market_report,
            "prune_stale_leads": svc._run_prune_stale_leads,
            "whitelist_crawler_patrol": svc._run_whitelist_crawler_patrol,
            "token_analysis": svc._analyze_token_usage,
            "business_sentinel": svc._run_business_sentinel,
            "daily_executive_summary": svc._run_daily_executive_summary,
            "weekly_executive_summary": svc._run_weekly_executive_summary,
            "monthly_executive_summary": svc._run_monthly_executive_summary,
        }

    def get_manual_job_map(self) -> dict[str, Callable[..., Any]]:
        return self.build_manual_job_map(self)

scheduler_service = SchedulerService()
