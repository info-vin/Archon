import os
from typing import Any

from pydantic import BaseModel, Field, model_validator

# ---------------------------------------------------------
# Job Configuration Models (SSOT)
# ---------------------------------------------------------


def _hydrate_env_keys(data: Any, keys: tuple[str, ...]) -> Any:
    """Fill missing config dict entries from environment variables without overriding explicit values."""
    if not isinstance(data, dict):
        return data
    for key in keys:
        val = os.getenv(key)
        if val is not None and not data.get(key):
            data[key] = val
    return data

class PruningConfig(BaseModel):
    max_size_mb: float = Field(default=500.0, alias="PRUNING_MAX_SIZE_MB")
    l1_pct: float = Field(default=50.0, alias="PRUNING_L1_PCT")
    l2_pct: float = Field(default=80.0, alias="PRUNING_L2_PCT")

    l1_logs_days: int = Field(default=90, alias="PRUNING_L1_LOGS_DAYS")
    l1_tokens_days: int = Field(default=180, alias="PRUNING_L1_TOKENS_DAYS")

    l2_logs_days: int = Field(default=30, alias="PRUNING_L2_LOGS_DAYS")
    l2_leads_days: int = Field(default=90, alias="PRUNING_L2_LEADS_DAYS")
    l2_tokens_days: int = Field(default=90, alias="PRUNING_L2_TOKENS_DAYS")

    l3_logs_days: int = Field(default=14, alias="PRUNING_L3_LOGS_DAYS")
    l3_crawled_days: int = Field(default=30, alias="PRUNING_L3_CRAWLED_DAYS")
    l3_tokens_days: int = Field(default=30, alias="PRUNING_L3_TOKENS_DAYS")

    storage_podcast_ttl_days: int = Field(default=14, alias="STORAGE_PODCAST_TTL_DAYS")


class NetworkConfig(BaseModel):
    agents_service_url: str = Field(default="http://archon-agents:8052", alias="AGENTS_SERVICE_URL")
    mcp_service_url: str = Field(default="http://archon-mcp:8051", alias="MCP_SERVICE_URL")
    ollama_base_url: str = Field(default="http://host.docker.internal:11434", alias="LLM_BASE_URL")
    anthropic_base_url: str = Field(default="https://api.anthropic.com/v1/", alias="ANTHROPIC_BASE_URL")
    openrouter_base_url: str = Field(default="https://openrouter.ai/api/v1", alias="OPENROUTER_BASE_URL")
    google_base_url: str = Field(default="https://generativelanguage.googleapis.com/v1beta/openai/", alias="GOOGLE_BASE_URL")
    hf_base_url: str = Field(default="https://api-inference.huggingface.co/v1/", alias="HF_BASE_URL")
    frontend_url: str = Field(default="https://archon-enduser.vercel.app", alias="FRONTEND_URL")
    public_api_url: str = Field(default="https://chiawei6-myrmidon.hf.space", alias="ARCHON_PUBLIC_API_URL")
    huggingface_endpoint: str | None = Field(default=None, alias="HUGGINGFACE_ENDPOINT")

    @model_validator(mode="before")
    @classmethod
    def load_from_env(cls, data: Any) -> Any:
        return _hydrate_env_keys(
            data,
            (
                "AGENTS_SERVICE_URL",
                "MCP_SERVICE_URL",
                "LLM_BASE_URL",
                "ANTHROPIC_BASE_URL",
                "OPENROUTER_BASE_URL",
                "GOOGLE_BASE_URL",
                "HF_BASE_URL",
                "FRONTEND_URL",
                "ARCHON_PUBLIC_API_URL",
                "HUGGINGFACE_ENDPOINT",
            ),
        )

class NotificationConfig(BaseModel):
    telegram_api_base_url: str = Field(default="https://api.telegram.org", alias="TELEGRAM_API_BASE_URL")
    telegram_token: str | None = Field(default=None, alias="TELEGRAM_TOKEN")
    telegram_proxy_url: str | None = Field(default=None, alias="TELEGRAM_PROXY_URL")
    telegram_chat_id: str | None = Field(default=None, alias="TELEGRAM_TO")
    telegram_staging_chat_id: str | None = Field(default=None, alias="TELEGRAM_STAGING_CHAT_ID")
    telegram_max_message_chars: int = Field(default=4096, alias="TELEGRAM_MAX_MESSAGE_CHARS")
    telegram_callback_max_bytes: int = Field(default=64, alias="TELEGRAM_CALLBACK_MAX_BYTES")
    telegram_webhook_secret: str | None = Field(default=None, alias="TELEGRAM_WEBHOOK_SECRET")
    telegram_allowed_chat_ids: str | None = Field(default=None, alias="TELEGRAM_ALLOWED_CHAT_IDS")
    telegram_timeout: float = Field(default=30.0, alias="TELEGRAM_TIMEOUT")
    telegram_retries: int = Field(default=3, alias="TELEGRAM_RETRIES")
    telegram_snippet_length: int = Field(default=150, alias="TELEGRAM_SNIPPET_LENGTH")
    telegram_preview_max_chars: int = Field(default=800, alias="TELEGRAM_PREVIEW_MAX_CHARS")
    telegram_reply_max_chars: int = Field(default=3100, alias="TELEGRAM_REPLY_MAX_CHARS")
    blog_forbidden_terms: str = Field(
        default="Decisions API,A類,B類,C類,信心,求職,應徵,面試,履歷,Test Corp,AI 賦能,AI賦能,打破孤島",
        alias="BLOG_FORBIDDEN_TERMS",
    )
    b2b_meeting_minutes: int = Field(default=20, alias="B2B_MEETING_MINUTES")
    poc_days_label: str = Field(default="14 天", alias="POC_DAYS_LABEL")
    mvp_days_label: str = Field(default="30 天", alias="MVP_DAYS_LABEL")
    usd_to_twd_rate: float = Field(default=32.0, alias="USD_TO_TWD_RATE")
    promo_video_enabled: bool = Field(default=False, alias="PROMO_VIDEO_ENABLED")
    pitch_max_chars: int = Field(default=280, alias="PITCH_MAX_CHARS")
    telegraph_api_url: str = Field(default="https://api.telegra.ph", alias="TELEGRAPH_API_URL")
    telegraph_access_token: str | None = Field(default=None, alias="TELEGRAPH_ACCESS_TOKEN")
    telegraph_timeout: float = Field(default=5.0, alias="TELEGRAPH_TIMEOUT")
    telegraph_author_name: str = Field(default="Archon Bob", alias="TELEGRAPH_AUTHOR_NAME")
    briefing_font_family: str = Field(
        default="'PingFang TC', 'Noto Sans CJK TC', 'Microsoft JhengHei', -apple-system, sans-serif",
        alias="BRIEFING_FONT_FAMILY",
    )
    briefing_viewport_width: int = Field(default=1200, alias="BRIEFING_VIEWPORT_WIDTH")
    briefing_viewport_height: int = Field(default=675, alias="BRIEFING_VIEWPORT_HEIGHT")
    briefing_device_scale: int = Field(default=2, alias="BRIEFING_DEVICE_SCALE")
    promo_video_width: int = Field(default=1080, alias="PROMO_VIDEO_WIDTH")
    promo_video_height: int = Field(default=1920, alias="PROMO_VIDEO_HEIGHT")
    promo_video_fps: int = Field(default=30, alias="PROMO_VIDEO_FPS")
    promo_video_duration_sec: float = Field(default=15.0, alias="PROMO_VIDEO_DURATION_SEC")
    promo_video_max_tts_chars: int = Field(default=75, alias="PROMO_VIDEO_MAX_TTS_CHARS")
    promo_video_crf: int = Field(default=24, alias="PROMO_VIDEO_CRF")
    promo_video_maxrate: str = Field(default="1200k", alias="PROMO_VIDEO_MAXRATE")
    promo_video_bufsize: str = Field(default="2400k", alias="PROMO_VIDEO_BUFSIZE")
    promo_video_audio_bitrate: str = Field(default="128k", alias="PROMO_VIDEO_AUDIO_BITRATE")
    promo_video_beat_durations: str = Field(default="3.25,4.75,4.75,3.00", alias="PROMO_VIDEO_BEAT_DURATIONS")
    promo_video_transition_sec: float = Field(default=0.25, alias="PROMO_VIDEO_TRANSITION_SEC")
    promo_video_transitions: str = Field(default="slideleft,fadefast,slideup", alias="PROMO_VIDEO_TRANSITIONS")
    promo_video_max_tempo: float = Field(default=1.35, alias="PROMO_VIDEO_MAX_TEMPO")
    promo_video_default_cta_label: str = Field(default="免費閱讀完整深度解析 →", alias="PROMO_VIDEO_DEFAULT_CTA_LABEL")
    promo_video_source_max_chars: int = Field(default=3000, alias="PROMO_VIDEO_SOURCE_MAX_CHARS")
    promo_video_voice: str = Field(default="Puck", alias="PROMO_VIDEO_VOICE")

    @model_validator(mode="before")
    @classmethod
    def load_from_env(cls, data: Any) -> Any:
        return _hydrate_env_keys(
            data,
            (
                "TELEGRAM_API_BASE_URL",
                "TELEGRAM_TOKEN",
                "TELEGRAM_PROXY_URL",
                "TELEGRAM_TO",
                "TELEGRAM_WEBHOOK_SECRET",
                "TELEGRAM_ALLOWED_CHAT_IDS",
                "TELEGRAPH_API_URL",
                "TELEGRAPH_ACCESS_TOKEN",
            ),
        )

class BudgetConfig(BaseModel):
    weekly_budget_threshold: float = Field(default=0.25, alias="WEEKLY_BUDGET_THRESHOLD")


class TTSConfig(BaseModel):
    tts_truncation_limit: int = Field(default=4000, alias="TTS_TRUNCATION_LIMIT")


class TaskDispatcherConfig(BaseModel):
    task_reclaim_timeout: int = Field(default=60, alias="TASK_RECLAIM_TIMEOUT")
    zombie_task_alert_threshold: int = Field(default=3, alias="ZOMBIE_TASK_ALERT_THRESHOLD")
    max_reclaim_retries: int = Field(default=2, alias="MAX_RECLAIM_RETRIES")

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



class CrawlerJobConfig(BaseModel):
    crawler_job_keywords: str = Field(default="Python,AI,AI行銷自動化,AI自動化流程,大語言模型應用", alias="CRAWLER_JOB_KEYWORDS")
    crawler_job_limit: int = Field(default=32, alias="CRAWLER_JOB_LIMIT")
    crawler_max_pages: int = Field(default=3, alias="CRAWLER_MAX_PAGES")
    lead_gen_similarity_threshold: float = Field(default=0.70, alias="LEAD_GEN_SIMILARITY_THRESHOLD")
    lead_qualify_min_score: int = Field(default=50, alias="LEAD_QUALIFY_MIN_SCORE")
    crawler_waf_delay_min: float = Field(default=6.0, alias="CRAWLER_WAF_DELAY_MIN")
    crawler_waf_delay_max: float = Field(default=17.0, alias="CRAWLER_WAF_DELAY_MAX")
    crawler_104_area_codes: str = Field(default="6001001000,6001002000", alias="CRAWLER_104_AREA_CODES")
    david_allowed_regions: str = Field(default="台北市,臺北市,新北市", alias="DAVID_ALLOWED_REGIONS")
    david_excluded_regions: str = Field(default="內湖,汐止", alias="DAVID_EXCLUDED_REGIONS")
    david_exclude_reason_keywords: str = Field(default="SI,系統整合,派遣,獵頭", alias="DAVID_EXCLUDE_REASON_KEYWORDS")
    david_exclude_content_keywords: str = Field(default="tiktok", alias="DAVID_EXCLUDE_CONTENT_KEYWORDS")
    david_senior_title_keywords: str = Field(
        default="架構師,architect,總監,director,cto,vp,主管,chief",
        alias="DAVID_SENIOR_TITLE_KEYWORDS",
    )
    david_title_inflation_min_employees: int = Field(default=30, alias="DAVID_TITLE_INFLATION_MIN_EMPLOYEES")
    david_title_inflation_min_salary: int = Field(default=60000, alias="DAVID_TITLE_INFLATION_MIN_SALARY")
    david_negative_archive_reasons: str = Field(
        default="telegram_skipped,user_excluded_tiktok,cost_oriented_company,low_capital_title_inflation",
        alias="DAVID_NEGATIVE_ARCHIVE_REASONS",
    )
    non_official_website_domains: str = Field(
        default="104.com.tw,1111.com.tw,cake.me,cakeresume.com,yourator.co,facebook.com,linkedin.com,twincn.com,findcompany.com.tw,web66.tw,wikipedia.org",
        alias="NON_OFFICIAL_WEBSITE_DOMAINS",
    )
    ddg_html_search_url: str = Field(
        default="https://html.duckduckgo.com/html/",
        alias="DDG_HTML_SEARCH_URL",
    )
    alice_allowed_regions: str = Field(default="台北市,臺北市,新北市", alias="ALICE_ALLOWED_REGIONS")
    alice_excluded_regions: str = Field(default="", alias="ALICE_EXCLUDED_REGIONS")
    dual_track_remote_keywords: str = Field(default="遠端,remote,wfh,居家辦公,在家工作", alias="DUAL_TRACK_REMOTE_KEYWORDS")
    dual_track_exclude_title_keywords: str = Field(default="實習,工讀,兼職,intern,儲備人才", alias="DUAL_TRACK_EXCLUDE_TITLE_KEYWORDS")
    dual_track_exclude_salary_keywords: str = Field(default="時薪", alias="DUAL_TRACK_EXCLUDE_SALARY_KEYWORDS")
    dual_track_exclude_industry_keywords: str = Field(
        default="教育,補教,補習,學校,大學,學院,中學,小學,文教,人力仲介,派遣,獵頭",
        alias="DUAL_TRACK_EXCLUDE_INDUSTRY_KEYWORDS",
    )
    lead_followup_days: int = Field(default=3, alias="LEAD_FOLLOWUP_DAYS")
    generic_contact_labels: str = Field(default="HR,未提供", alias="GENERIC_CONTACT_LABELS")
    linkedin_xray_roles: str = Field(
        default="CEO OR CTO OR VP OR 總經理 OR 執行長 OR 資訊長",
        alias="LINKEDIN_XRAY_ROLES",
    )


class LeadScoringConfig(BaseModel):
    score_strategic: int = Field(default=95, alias="SCORE_STRATEGIC")
    score_technical: int = Field(default=85, alias="SCORE_TECHNICAL")
    score_operational: int = Field(default=70, alias="SCORE_OPERATIONAL")
    score_base: int = Field(default=40, alias="SCORE_BASE")


class EnrichmentConfig(BaseModel):
    scoring_base: int = Field(default=20, alias="SCORING_ENRICHMENT_BASE")
    scoring_vital_contact: int = Field(default=20, alias="SCORING_VITAL_CONTACT")
    scoring_news_funding: int = Field(default=30, alias="SCORING_NEWS_FUNDING")
    scoring_has_job_url: int = Field(default=15, alias="SCORING_HAS_JOB_URL")
    scoring_has_website: int = Field(default=10, alias="SCORING_HAS_WEBSITE")
    scoring_has_salary: int = Field(default=10, alias="SCORING_HAS_SALARY")
    enrichment_api_delay_long: float = Field(default=3.0, alias="ENRICHMENT_API_DELAY_LONG")
    enrichment_api_delay_short: float = Field(default=1.5, alias="ENRICHMENT_API_DELAY_SHORT")


class OracleConfig(BaseModel):
    oracle_telemetry_days: int = Field(default=7, alias="ORACLE_TELEMETRY_DAYS")
    oracle_max_payload_length: int = Field(default=1000, alias="ORACLE_MAX_PAYLOAD_LENGTH")


class SystemTaskConfig(BaseModel):
    background_cleanup_interval_secs: int = Field(default=300, alias="BACKGROUND_CLEANUP_INTERVAL_SECS")
    background_error_retry_secs: int = Field(default=60, alias="BACKGROUND_ERROR_RETRY_SECS")
    embedding_process_delay_secs: int = Field(default=15, alias="EMBEDDING_PROCESS_DELAY_SECS")
    default_llm_temperature: float = Field(default=0.7, alias="DEFAULT_LLM_TEMPERATURE")
    prompt_cache_ttl_secs: int = Field(default=300, alias="PROMPT_CACHE_TTL_SECS")


class CodeExtractionConfig(BaseModel):
    min_code_block_length: int = Field(default=250, alias="MIN_CODE_BLOCK_LENGTH")
    max_code_block_length: int = Field(default=5000, alias="MAX_CODE_BLOCK_LENGTH")
    enable_prose_filtering: bool = Field(default=True, alias="ENABLE_PROSE_FILTERING")
    max_prose_ratio: float = Field(default=0.15, alias="MAX_PROSE_RATIO")
    min_code_indicators: int = Field(default=3, alias="MIN_CODE_INDICATORS")
    enable_diagram_filtering: bool = Field(default=True, alias="ENABLE_DIAGRAM_FILTERING")
    enable_contextual_length: bool = Field(default=True, alias="ENABLE_CONTEXTUAL_LENGTH")
    context_window_size: int = Field(default=1000, alias="CONTEXT_WINDOW_SIZE")
    enable_code_summaries: bool = Field(default=True, alias="ENABLE_CODE_SUMMARIES")


class RagConfig(BaseModel):
    agents_enabled: bool = Field(default=False, alias="AGENTS_ENABLED")
    use_reranking: bool = Field(default=False, alias="USE_RERANKING")
    sentinel_rag_match_count: int = Field(default=2, alias="SENTINEL_RAG_MATCH_COUNT")


class ProjectConfig(BaseModel):
    default_business_project: str = Field(default="", alias="default_business_project")


class ReignsGameConfig(BaseModel):
    """SSOT configuration for Archon: AI Readiness Tabletop Simulator."""

    reigns_deck_size: int = Field(default=12, alias="REIGNS_DECK_SIZE")
    reigns_initial_meter_value: int = Field(default=50, alias="REIGNS_INITIAL_METER_VALUE")
    reigns_meter_min: int = Field(default=0, alias="REIGNS_METER_MIN")
    reigns_meter_max: int = Field(default=100, alias="REIGNS_METER_MAX")
    reigns_warning_low: int = Field(default=20, alias="REIGNS_WARNING_LOW")
    reigns_warning_high: int = Field(default=85, alias="REIGNS_WARNING_HIGH")
    reigns_fog_big_delta_threshold: int = Field(default=14, alias="REIGNS_FOG_BIG_DELTA_THRESHOLD")
    reigns_diagnostic_high_risk_max: int = Field(default=35, alias="REIGNS_DIAGNOSTIC_HIGH_RISK_MAX")
    reigns_diagnostic_moderate_max: int = Field(default=65, alias="REIGNS_DIAGNOSTIC_MODERATE_MAX")
    reigns_bg_overlay_top_alpha: float = Field(default=0.38, alias="REIGNS_BG_OVERLAY_TOP_ALPHA")
    reigns_bg_overlay_bottom_alpha: float = Field(default=0.56, alias="REIGNS_BG_OVERLAY_BOTTOM_ALPHA")
    reigns_bgm_default_volume: float = Field(default=0.35, alias="REIGNS_BGM_DEFAULT_VOLUME")
    reigns_sfx_default_volume: float = Field(default=0.65, alias="REIGNS_SFX_DEFAULT_VOLUME")
    reigns_default_bgm_track: str = Field(default="bgm_cyberpunk", alias="REIGNS_DEFAULT_BGM_TRACK")

