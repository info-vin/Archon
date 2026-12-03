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
    agent_rules_compaction,
    architecture_patrol,
    cleanup_patrol,
    crawler_patrol,
    leads_patrol,
    patrol,
    patrol_infra,
    sentinel_patrol,
    task_dispatcher,
    tech_debt_patrol,
)
from src.server.services.scheduler.utils import get_system_timezone, load_scheduler_config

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
        """Persists the last run timestamp to the database."""
        try:
            from src.server.services.settings_service import SettingsService

            SettingsService(supabase).set_setting(self._last_run_key(job_id), datetime.now(UTC).isoformat())
        except Exception as e:
            logger.error(f"Scheduler: Failed to update last run for {job_id}: {e}")

    async def _get_last_run(self, job_id: str, supabase: Any = None) -> datetime | None:
        """Retrieves the last run timestamp from the database."""
        try:
            from src.server.services.settings_service import SettingsService

            val = SettingsService(supabase).get_setting(self._last_run_key(job_id))
            if val:
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            pass
        return None

    async def _should_run_daily(self, job_id: str, trigger: CronTrigger | None = None) -> tuple[bool, str]:
        tz = get_system_timezone()
        now_local = datetime.now(tz)
        if trigger:
            try:
                target_hour = int(str(trigger.fields[5]))
                target_minute = int(str(trigger.fields[6]))
                if now_local.hour < target_hour or (now_local.hour == target_hour and now_local.minute < target_minute):
                    return False, f"Time not reached (Target: {target_hour:02d}:{target_minute:02d})"

                target_days = str(trigger.fields[4]).lower()
                if target_days != "*":
                    current_day_name = now_local.strftime("%a").lower()
                    if current_day_name not in target_days:
                        return False, f"Not scheduled for {current_day_name} (Target: {target_days})"
            except Exception:
                pass
        last_run = await self._get_last_run(job_id)
        if not last_run:
            return True, ""

        if last_run.astimezone(tz).date() >= now_local.date():
            return False, f"Already run today at {last_run.astimezone(tz).strftime('%H:%M:%S')}"
        return True, ""

    async def _should_run_scheduled_job(self, job_id: str, trigger: BaseTrigger | None = None) -> tuple[bool, str]:
        from src.server.config.config import get_config
        config = get_config()
        if job_id == "alice_auto_fetch" and config.space_id is not None:
            return False, "Skipped in remote cloud environment"

        last_run = await self._get_last_run(job_id)
        if not last_run:
            return True, ""

        tz = get_system_timezone()
        now_local = datetime.now(tz)
        last_run_local = last_run.astimezone(tz)

        if isinstance(trigger, IntervalTrigger):
            min_interval = trigger.interval * 0.9
            if (now_local - last_run_local) < min_interval:
                next_expected = last_run_local + min_interval
                return False, f"Not reached next schedule {next_expected.strftime('%Y-%m-%d %H:%M:%S')}"
            return True, ""

        if trigger:
            try:
                next_expected = trigger.get_next_fire_time(last_run_local, last_run_local)
                if next_expected and now_local < next_expected:
                    return False, f"Not reached next schedule {next_expected.strftime('%Y-%m-%d %H:%M:%S')}"
            except Exception:
                pass

        return True, ""

    def _schedule_stateless(self, job_func: Callable[..., Any], job_id: str, delay_mins: int, interval_mins: int) -> None:
        if not self._scheduler:
            return
        next_run = datetime.now(UTC) + timedelta(minutes=delay_mins)
        self._scheduler.add_job(
            job_func,
            trigger=IntervalTrigger(minutes=interval_mins),
            id=job_id,
            replace_existing=True,
            max_instances=1,
            next_run_time=next_run,
        )
        logger.info(f"✅ Scheduled Stateless: {job_id} (Start: +{delay_mins}m, Loop: {interval_mins}m)")

    async def _acquire_job_lease(self, job_id: str, cooldown_secs: int = 120) -> bool:
        """Prevent near-simultaneous cross-instance runs (e.g. local + HF Space) via short lease key."""
        try:
            from src.server.services.settings_service import SettingsService

            svc = SettingsService()
            lease_key = f"SCHEDULER_LEASE_{job_id.upper()}"
            now_utc = datetime.now(UTC)
            raw = svc.get_setting(lease_key)
            if raw:
                lease_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if (now_utc - lease_dt).total_seconds() < cooldown_secs:
                    return False
            svc.set_setting(lease_key, now_utc.isoformat())
        except Exception as e:
            logger.debug(f"Scheduler: Lease check skipped for {job_id}: {e}")
        return True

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
        self._schedule_stateless(self._run_task_dispatcher, "task_dispatcher", 3, config.task_dispatcher_interval_mins)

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

        # --- Category 4: Optional Engineering Audit Jobs (Disabled by default; handled by CI / make phase-audit) ---
        if config.enable_engineering_audit_jobs:
            self._schedule_stateless(self._run_meta_twin_audit, "meta_twin_audit", 4, config.meta_twin_audit_interval_mins)
            health_h, health_m = self._parse_dynamic_hf_time(config, offset_hours=3)
            await self._schedule_stateful_job(self._run_architecture_health_audit, "architecture_health_audit", 40, self._should_run_scheduled_job, CronTrigger(day_of_week=config.architecture_health_audit_days, hour=health_h, minute=health_m, timezone=tz))
            retro_h, retro_m = self._parse_dynamic_hf_time(config, offset_hours=4)
            await self._schedule_stateful_job(self._run_engineering_retrospective, "weekly_engineering_retro", 41, self._should_run_scheduled_job, CronTrigger(day_of_week=config.weekly_engineering_retro_days, hour=retro_h, minute=retro_m, timezone=tz))
            await self._schedule_stateful_job(self._run_monthly_agent_rules_compaction, "monthly_agent_rules_compaction", 43, self._should_run_scheduled_job, CronTrigger(day=config.monthly_agent_rules_compaction_day, hour=config.monthly_agent_rules_compaction_hour, minute=config.monthly_agent_rules_compaction_minute, timezone=tz))
            await self._schedule_stateful_job(self._run_infrastructure_audit, "infrastructure_audit", 48, self._should_run_scheduled_job, CronTrigger(day_of_week=config.maintenance_audit_days, hour=config.maintenance_audit_hour, minute=config.maintenance_audit_minute, timezone=tz))
            await self._schedule_stateful_job(self._run_api_deprecation_scan, "api_deprecation_scan", 50, self._should_run_scheduled_job, CronTrigger(day_of_week=config.maintenance_audit_days, hour=config.maintenance_audit_hour, minute=(config.maintenance_audit_minute + 15) % 60, timezone=tz))
            await self._schedule_stateful_job(self._run_tech_debt_audit, "tech_debt_audit", 45, self._should_run_scheduled_job, CronTrigger(day_of_week=config.maintenance_audit_days, hour=config.maintenance_audit_hour, minute=(config.maintenance_audit_minute + 30) % 60, timezone=tz))
            await self._schedule_stateful_job(self._run_ssot_audit, "ssot_audit", 47, self._should_run_scheduled_job, CronTrigger(day_of_week=config.maintenance_audit_days, hour=config.maintenance_audit_hour, minute=(config.maintenance_audit_minute + 45) % 60, timezone=tz))

    # Delegation Methods
    async def _run_system_probe(self) -> None: await patrol.run_system_probe()
    async def _run_log_patrol(self) -> None: await patrol.run_log_patrol()
    async def _cleanup_system_probes(self) -> bool: return await cleanup_patrol.cleanup_system_probes()
    async def _run_tech_debt_audit(self) -> None: await tech_debt_patrol.run_tech_debt_audit()
    async def _run_ssot_audit(self) -> None: await tech_debt_patrol.run_ssot_audit()
    async def _run_monthly_agent_rules_compaction(self) -> None: await agent_rules_compaction.run_monthly_agent_rules_compaction()
    async def _run_infrastructure_audit(self) -> None: await patrol_infra.run_infrastructure_audit()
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
    async def _run_api_deprecation_scan(self) -> None: await sentinel_patrol.run_api_deprecation_scan()
    async def _run_task_dispatcher(self) -> None: await task_dispatcher.run_task_dispatcher()
    async def _run_architecture_health_audit(self) -> None:
        verdict = await architecture_patrol.run_architecture_health_audit()
        logger.info(
            "architecture_health_audit status=%s errors=%s baseline_errors=%s",
            verdict.get("status"),
            verdict.get("errors"),
            verdict.get("baseline_errors"),
        )

    @API_RETRY_POLICY
    async def _run_engineering_retrospective(self) -> None: await tech_debt_patrol.run_engineering_retrospective()

    @API_RETRY_POLICY
    async def _run_auto_fetch_leads(self) -> bool:
        ok = await leads_patrol.run_auto_fetch_leads()
        if ok:
            self._trigger_stateful_daily_event(self._run_market_report, "bob_market_report")
        return ok

    @API_RETRY_POLICY
    async def _run_market_report(self) -> bool:
        return await leads_patrol.run_market_report()

    async def _run_meta_twin_audit(self) -> None:
        from .system.meta_twin_service import meta_twin_service
        await meta_twin_service.run_telemetry_audit()

    @staticmethod
    def build_manual_job_map(svc: Any) -> dict[str, Callable[..., Any]]:
        """SSOT map of manually triggerable Clockwork jobs for admin & internal routes."""
        return {
            "system_probe": svc._run_system_probe,
            "log_patrol": svc._run_log_patrol,
            "task_dispatcher": svc._run_task_dispatcher,
            "system_probe_cleanup": svc._cleanup_system_probes,
            "alice_auto_fetch": svc._run_auto_fetch_leads,
            "bob_market_report": svc._run_market_report,
            "prune_stale_leads": svc._run_prune_stale_leads,
            "whitelist_crawler_patrol": svc._run_whitelist_crawler_patrol,
            "token_analysis": svc._analyze_token_usage,
            "business_sentinel": svc._run_business_sentinel,
            "daily_executive_summary": svc._run_daily_executive_summary,
            "weekly_executive_summary": svc._run_weekly_executive_summary,
            "monthly_executive_summary": svc._run_monthly_executive_summary,
            "tech_debt_audit": svc._run_tech_debt_audit,
            "api_deprecation_scan": svc._run_api_deprecation_scan,
            "meta_twin_audit": svc._run_meta_twin_audit,
            "monthly_agent_rules_compaction": svc._run_monthly_agent_rules_compaction,
        }

    def get_manual_job_map(self) -> dict[str, Callable[..., Any]]:
        return self.build_manual_job_map(self)

scheduler_service = SchedulerService()
