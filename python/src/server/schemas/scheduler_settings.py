"""SSOT Scheduler & Clockwork job configuration extracted from settings.py."""

from typing import Any

from pydantic import BaseModel, Field, model_validator


class SchedulerConfig(BaseModel):
    # 🚨 絕對鐵律：若修改以下 HF 睡眠時間，必須「先檢查並同步修改」
    # .github/workflows/hf-pause.yml 與 hf-restart.yml 的 Cron 排程！
    hf_sleep_start: str = Field(default="17:18", alias="HF_SLEEP_START")
    hf_sleep_end: str = Field(default="07:20", alias="HF_SLEEP_END")

    @property
    def dynamic_token_analysis_hour(self) -> int:
        from datetime import datetime, timedelta

        t = datetime.strptime(self.hf_sleep_start, "%H:%M") - timedelta(minutes=30)
        return t.hour

    @property
    def dynamic_token_analysis_minute(self) -> int:
        from datetime import datetime, timedelta

        t = datetime.strptime(self.hf_sleep_start, "%H:%M") - timedelta(minutes=30)
        return t.minute

    @property
    def dynamic_daily_summary_hour(self) -> int:
        from datetime import datetime, timedelta

        t = datetime.strptime(self.hf_sleep_start, "%H:%M") - timedelta(hours=1)
        return t.hour

    @property
    def dynamic_daily_summary_minute(self) -> int:
        from datetime import datetime, timedelta

        t = datetime.strptime(self.hf_sleep_start, "%H:%M") - timedelta(hours=1)
        return t.minute

    scheduler_misfire_grace_time: int = Field(default=600, alias="SCHEDULER_MISFIRE_GRACE_TIME")
    enable_engineering_audit_jobs: bool = Field(default=False, alias="ENABLE_ENGINEERING_AUDIT_JOBS")
    system_timezone: str = Field(default="Asia/Taipei", alias="SYSTEM_TIMEZONE")
    management_steering_focus: str | None = Field(default=None, alias="MANAGEMENT_STEERING_FOCUS")
    market_report_fallback_hours: int = Field(default=24, alias="MARKET_REPORT_FALLBACK_HOURS")

    system_probe_interval_mins: int = Field(default=60, alias="SYSTEM_PROBE_INTERVAL_MINS")
    log_patrol_interval_mins: int = Field(default=30, alias="LOG_PATROL_INTERVAL_MINS")
    log_patrol_cooldown_mins: int = Field(default=120, alias="LOG_PATROL_COOLDOWN_MINS")
    task_dispatcher_interval_mins: int = Field(default=15, alias="TASK_DISPATCHER_INTERVAL_MINS")
    meta_twin_audit_interval_mins: int = Field(default=45, alias="META_TWIN_AUDIT_INTERVAL_MINS")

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
    architecture_health_audit_days: str = Field(default="fri", alias="ARCHITECTURE_HEALTH_AUDIT_DAYS")
    weekly_engineering_retro_days: str = Field(default="sat", alias="WEEKLY_ENGINEERING_RETRO_DAYS")
    weekly_engineering_retro_lookback_days: int = Field(default=7, alias="WEEKLY_ENGINEERING_RETRO_LOOKBACK_DAYS")
    monthly_summary_day: int = Field(default=1, alias="MONTHLY_SUMMARY_DAY")
    monthly_summary_hour: int = Field(default=9, alias="MONTHLY_SUMMARY_HOUR")
    monthly_summary_minute: int = Field(default=0, alias="MONTHLY_SUMMARY_MINUTE")
    monthly_agent_rules_compaction_day: int = Field(default=1, alias="MONTHLY_AGENT_RULES_COMPACTION_DAY")
    monthly_agent_rules_compaction_hour: int = Field(default=9, alias="MONTHLY_AGENT_RULES_COMPACTION_HOUR")
    task_archive_retention_days: int = Field(default=14, alias="TASK_ARCHIVE_RETENTION_DAYS")
    monthly_agent_rules_compaction_minute: int = Field(default=30, alias="MONTHLY_AGENT_RULES_COMPACTION_MINUTE")
    agent_rules_max_entries_per_file: int = Field(default=5, alias="AGENT_RULES_MAX_ENTRIES_PER_FILE")

    # Backward compatibility aliases
    monthly_jules_compaction_day: int = Field(default=1, alias="MONTHLY_JULES_COMPACTION_DAY")
    monthly_jules_compaction_hour: int = Field(default=9, alias="MONTHLY_JULES_COMPACTION_HOUR")
    monthly_jules_compaction_minute: int = Field(default=30, alias="MONTHLY_JULES_COMPACTION_MINUTE")
    jules_max_entries_per_file: int = Field(default=5, alias="JULES_MAX_ENTRIES_PER_FILE")

    @model_validator(mode="before")
    @classmethod
    def _sync_compaction_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for old_key, new_key in (
                ("MONTHLY_JULES_COMPACTION_DAY", "MONTHLY_AGENT_RULES_COMPACTION_DAY"),
                ("MONTHLY_JULES_COMPACTION_HOUR", "MONTHLY_AGENT_RULES_COMPACTION_HOUR"),
                ("MONTHLY_JULES_COMPACTION_MINUTE", "MONTHLY_AGENT_RULES_COMPACTION_MINUTE"),
                ("JULES_MAX_ENTRIES_FILE", "AGENT_RULES_MAX_ENTRIES_PER_FILE"),
                ("JULES_MAX_ENTRIES_PER_FILE", "AGENT_RULES_MAX_ENTRIES_PER_FILE"),
            ):
                if old_key in data and new_key not in data:
                    data[new_key] = data[old_key]
                elif new_key in data and old_key not in data:
                    data[old_key] = data[new_key]
        return data

    # Category 4: Stateful Bi-weekly Maintenance
    maintenance_audit_hour: int = Field(default=14, alias="MAINTENANCE_AUDIT_HOUR")
    maintenance_audit_minute: int = Field(default=0, alias="MAINTENANCE_AUDIT_MINUTE")
    maintenance_audit_days: str = Field(default="sat,sun", alias="MAINTENANCE_AUDIT_DAYS")
    auto_repair_dispatch_enabled: bool = Field(default=False, alias="AUTO_REPAIR_DISPATCH_ENABLED")
