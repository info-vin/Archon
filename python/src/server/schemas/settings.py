import os
from typing import Any

from pydantic import BaseModel, Field, model_validator

from .scheduler_settings import SchedulerConfig as SchedulerConfig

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
    google_oauth_token_uri: str = Field(default="https://oauth2.googleapis.com/token", alias="GOOGLE_OAUTH_TOKEN_URI")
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
    pitch_enable_search_grounding: bool = Field(default=True, alias="PITCH_ENABLE_SEARCH_GROUNDING")
    usd_to_twd_rate: float = Field(default=32.0, alias="USD_TO_TWD_RATE")
    promo_video_enabled: bool = Field(default=False, alias="PROMO_VIDEO_ENABLED")
    pitch_max_chars: int = Field(default=0, alias="PITCH_MAX_CHARS")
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
    promo_video_duration_sec: float = Field(default=40.0, alias="PROMO_VIDEO_DURATION_SEC")
    promo_video_max_tts_chars: int = Field(default=210, alias="PROMO_VIDEO_MAX_TTS_CHARS")
    promo_video_crf: int = Field(default=24, alias="PROMO_VIDEO_CRF")
    promo_video_maxrate: str = Field(default="1200k", alias="PROMO_VIDEO_MAXRATE")
    promo_video_bufsize: str = Field(default="2400k", alias="PROMO_VIDEO_BUFSIZE")
    promo_video_audio_bitrate: str = Field(default="128k", alias="PROMO_VIDEO_AUDIO_BITRATE")
    promo_video_beat_durations: str = Field(default="6.0,9.0,9.0,9.0,8.0", alias="PROMO_VIDEO_BEAT_DURATIONS")
    promo_video_transition_sec: float = Field(default=0.25, alias="PROMO_VIDEO_TRANSITION_SEC")
    promo_video_transitions: str = Field(default="slideleft,fadefast,slideleft,slideup", alias="PROMO_VIDEO_TRANSITIONS")
    promo_video_max_tempo: float = Field(default=1.35, alias="PROMO_VIDEO_MAX_TEMPO")
    promo_video_default_cta_label: str = Field(default="免費閱讀完整深度解析 →", alias="PROMO_VIDEO_DEFAULT_CTA_LABEL")
    promo_video_source_max_chars: int = Field(default=3000, alias="PROMO_VIDEO_SOURCE_MAX_CHARS")
    promo_video_voice: str = Field(default="Puck", alias="PROMO_VIDEO_VOICE")
    youtube_upload_enabled: bool = Field(default=False, alias="YOUTUBE_UPLOAD_ENABLED")
    youtube_privacy_status: str = Field(default="private", alias="YOUTUBE_PRIVACY_STATUS")
    youtube_category_id: str = Field(default="28", alias="YOUTUBE_CATEGORY_ID")
    youtube_video_maxrate: str = Field(default="4500k", alias="YOUTUBE_VIDEO_MAXRATE")
    youtube_video_bufsize: str = Field(default="9000k", alias="YOUTUBE_VIDEO_BUFSIZE")
    youtube_video_crf: int = Field(default=19, alias="YOUTUBE_VIDEO_CRF")
    youtube_storage_bucket: str = Field(default="archon_documents", alias="YOUTUBE_STORAGE_BUCKET")
    blog_assets_bucket: str = Field(default="blog_assets", alias="BLOG_ASSETS_BUCKET")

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
                "PROMO_VIDEO_ENABLED",
                "YOUTUBE_UPLOAD_ENABLED",
                "YOUTUBE_PRIVACY_STATUS",
                "BLOG_ASSETS_BUCKET",
                "TELEGRAM_ALLOWED_CHAT_IDS",
                "TELEGRAPH_API_URL",
                "TELEGRAPH_ACCESS_TOKEN",
            ),
        )

class BudgetConfig(BaseModel):
    weekly_budget_threshold: float = Field(default=0.80, alias="WEEKLY_BUDGET_THRESHOLD")


class TTSConfig(BaseModel):
    tts_truncation_limit: int = Field(default=4000, alias="TTS_TRUNCATION_LIMIT")


class TaskDispatcherConfig(BaseModel):
    task_reclaim_timeout: int = Field(default=60, alias="TASK_RECLAIM_TIMEOUT")
    zombie_task_alert_threshold: int = Field(default=3, alias="ZOMBIE_TASK_ALERT_THRESHOLD")
    max_reclaim_retries: int = Field(default=2, alias="MAX_RECLAIM_RETRIES")

class CrawlerJobConfig(BaseModel):
    crawler_job_keywords: str = Field(default="大語言模型應用,AI系統整合,AI Agent,RPA 自動化", alias="CRAWLER_JOB_KEYWORDS")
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
    lead_min_employees: int = Field(default=50, alias="LEAD_MIN_EMPLOYEES")
    lead_min_monthly_salary_cap: int = Field(default=80000, alias="LEAD_MIN_MONTHLY_SALARY_CAP")
    lead_min_open_salary_floor: int = Field(default=60000, alias="LEAD_MIN_OPEN_SALARY_FLOOR")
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
    dual_track_exclude_title_keywords: str = Field(default="實習,工讀,兼職,intern,儲備人才,接案,外包,外部合作", alias="DUAL_TRACK_EXCLUDE_TITLE_KEYWORDS")
    dual_track_exclude_salary_keywords: str = Field(default="時薪,論件計酬", alias="DUAL_TRACK_EXCLUDE_SALARY_KEYWORDS")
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
    commute_comfort_minutes: float = Field(default=30.0, alias="COMMUTE_COMFORT_MINUTES")
    commute_decay_slope: float = Field(default=0.12, alias="COMMUTE_DECAY_SLOPE")
    commute_max_penalty: float = Field(default=25.0, alias="COMMUTE_MAX_PENALTY")
    commute_missing_alpha: float = Field(default=0.4, alias="COMMUTE_MISSING_ALPHA")
    commute_alice_beta: float = Field(default=0.0, alias="COMMUTE_ALICE_BETA")
    commute_tier_minutes_json: str = Field(
        default='{"松山":20,"大安":20,"信義":20,"中正":20,"中山":20,"大同":20,"萬華":20,"南港":20,"板橋":25,"三重":25,"中和":25,"永和":25,"新莊":25,"新店":25,"土城":25,"蘆洲":25,"文山":40,"士林":40,"北投":40,"內湖":50,"汐止":50,"淡水":55,"林口":55,"三峽":55,"樹林":55,"五股":45,"泰山":45,"桃園":75,"基隆":65,"新竹":85,"台中":120,"臺中":120,"彰化":125,"雲林":135,"嘉義":140,"台南":150,"臺南":150,"高雄":160,"南投":135,"屏東":170,"宜蘭":80,"花蓮":150,"台東":180,"臺東":180}',
        alias="COMMUTE_TIER_MINUTES_JSON",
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
    knowledge_allowed_categories: str = Field(
        default="offering_architecture,verified_case_study,sales_playbook,editorial_constraint",
        alias="KNOWLEDGE_ALLOWED_CATEGORIES",
    )
    knowledge_ttl_days: int = Field(default=90, alias="KNOWLEDGE_TTL_DAYS")
    knowledge_auto_archive_min_score: int = Field(default=85, alias="KNOWLEDGE_AUTO_ARCHIVE_MIN_SCORE")

    def allowed_category_list(self) -> list[str]:
        return [c.strip() for c in self.knowledge_allowed_categories.split(",") if c.strip()]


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

