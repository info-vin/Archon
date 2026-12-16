"""SSOT Scheduler & Clockwork job configuration extracted from settings.py."""

from datetime import datetime, timedelta

from pydantic import BaseModel, Field


class SchedulerConfig(BaseModel):
    # 🚨 絕對鐵律：若修改以下 HF 睡眠時間，必須「先檢查並同步修改」
    # .github/workflows/hf-pause.yml 與 hf-restart.yml 的 Cron 排程！
    hf_sleep_start: str = Field(default="17:18", alias="HF_SLEEP_START")
    hf_sleep_end: str = Field(default="07:20", alias="HF_SLEEP_END")

    def _dynamic_schedule_time(self, *, minutes: int = 0, hours: int = 0) -> datetime:
        return datetime.strptime(self.hf_sleep_start, "%H:%M") - timedelta(minutes=minutes, hours=hours)

    @property
    def dynamic_token_analysis_hour(self) -> int:
        return self._dynamic_schedule_time(minutes=30).hour

    @property
    def dynamic_token_analysis_minute(self) -> int:
        return self._dynamic_schedule_time(minutes=30).minute

    @property
    def dynamic_daily_summary_hour(self) -> int:
        return self._dynamic_schedule_time(hours=1).hour

    @property
    def dynamic_daily_summary_minute(self) -> int:
        return self._dynamic_schedule_time(hours=1).minute

    scheduler_misfire_grace_time: int = Field(default=600, alias="SCHEDULER_MISFIRE_GRACE_TIME")
    scheduler_job_lease_seconds: int = Field(default=900, alias="SCHEDULER_JOB_LEASE_SECONDS")
    system_timezone: str = Field(default="Asia/Taipei", alias="SYSTEM_TIMEZONE")
    management_steering_focus: str | None = Field(default=None, alias="MANAGEMENT_STEERING_FOCUS")
    market_report_fallback_hours: int = Field(default=24, alias="MARKET_REPORT_FALLBACK_HOURS")

    system_probe_interval_mins: int = Field(default=60, alias="SYSTEM_PROBE_INTERVAL_MINS")
    log_patrol_interval_mins: int = Field(default=30, alias="LOG_PATROL_INTERVAL_MINS")
    log_patrol_cooldown_mins: int = Field(default=120, alias="LOG_PATROL_COOLDOWN_MINS")
    task_dispatcher_interval_mins: int = Field(default=15, alias="TASK_DISPATCHER_INTERVAL_MINS")

    # Category 2: Stateful Daily Jobs
    system_probe_cleanup_hour: int = Field(default=11, alias="SYSTEM_PROBE_CLEANUP_HOUR")
    system_probe_cleanup_minute: int = Field(default=45, alias="SYSTEM_PROBE_CLEANUP_MINUTE")
    prune_stale_leads_hour: int = Field(default=11, alias="PRUNE_STALE_LEADS_HOUR")
    prune_stale_leads_minute: int = Field(default=55, alias="PRUNE_STALE_LEADS_MINUTE")
    alice_auto_fetch_interval_hours: int = Field(default=12, alias="ALICE_AUTO_FETCH_INTERVAL_HOURS")
    business_sentinel_hour: int = Field(default=8, alias="BUSINESS_SENTINEL_HOUR")
    business_sentinel_minute: int = Field(default=40, alias="BUSINESS_SENTINEL_MINUTE")
    stale_lead_threshold_days: int = Field(default=14, alias="STALE_LEAD_THRESHOLD_DAYS")
    whitelist_crawler_patrol_days: str = Field(default="mon", alias="WHITELIST_CRAWLER_PATROL_DAYS")
    whitelist_crawler_patrol_hour: int = Field(default=10, alias="WHITELIST_CRAWLER_PATROL_HOUR")
    whitelist_crawler_patrol_minute: int = Field(default=15, alias="WHITELIST_CRAWLER_PATROL_MINUTE")

    # Category 3: Stateful Weekly / Monthly Jobs
    weekly_executive_summary_days: str = Field(default="sun", alias="WEEKLY_EXECUTIVE_SUMMARY_DAYS")
    monthly_summary_day: int = Field(default=1, alias="MONTHLY_SUMMARY_DAY")
    monthly_summary_hour: int = Field(default=9, alias="MONTHLY_SUMMARY_HOUR")
    monthly_summary_minute: int = Field(default=0, alias="MONTHLY_SUMMARY_MINUTE")
    task_archive_retention_days: int = Field(default=14, alias="TASK_ARCHIVE_RETENTION_DAYS")
    auto_repair_dispatch_enabled: bool = Field(default=False, alias="AUTO_REPAIR_DISPATCH_ENABLED")
