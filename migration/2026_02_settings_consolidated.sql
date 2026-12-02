-- Consolidated 2026 System Settings (SSOT)
-- Consolidates:
--   20260819_add_hybrid_router_settings.sql
--   20260819_update_rag_threshold.sql
--   20260920_add_telegram_proxy_setting.sql
--   20261020_add_steering_focus_and_storage_ttl.sql
--   20261125_cleanup_stale_104_crawler_settings.sql
-- + TASK_ARCHIVE_RETENTION_DAYS for automatic done-task archival
-- Idempotent: safe to run multiple times.

BEGIN;

INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected, updated_at)
VALUES
    ('offline_word_limit', '50', false, 'system', 'Word count limit for routing to local offline models', false, NOW()),
    ('online_keywords', '["crawl", "search", "fetch", "live", "latest", "realtime", "google", "news", "code", "寫程式", "程式碼"]', false, 'system', 'Keywords that trigger cloud routing', false, NOW())
ON CONFLICT (key) DO NOTHING;

INSERT INTO public.archon_settings (key, value, description)
VALUES ('LEAD_GEN_SIMILARITY_THRESHOLD', '0.70', 'RAG Cosine Similarity Threshold for Crawler Layer 1 Filtering')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;

INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected, updated_at)
VALUES
    ('TELEGRAM_PROXY_URL', 'https://archon-enduser.vercel.app/api/telegram', false, 'system', 'Vercel Proxy URL for Telegram Egress Firewall bypass', false, NOW()),
    ('STORAGE_PODCAST_TTL_DAYS', '14', false, 'storage', 'Supabase Storage 歷史 Podcast 音檔過期清理天數 (TTL in days)', false, NOW()),
    ('TASK_ARCHIVE_RETENTION_DAYS', '14', false, 'scheduler', 'Auto-archive completed (done) tasks older than N days', false, NOW()),
    ('LOG_PATROL_COOLDOWN_MINS', '120', false, 'scheduler', 'Cooldown window (minutes) between Auto-Repair log patrol tasks to prevent ticket storms', false, NOW()),
    ('MAX_RECLAIM_RETRIES', '2', false, 'scheduler', 'Maximum reclaim retries before marking stuck tasks as errored', false, NOW()),
    ('CRAWLER_104_AREA_CODES', '6001001000,6001002000', false, 'crawler', '104 Job Board area filter codes (SSOT: 台北市,新北市)', false, NOW()),
    ('ALICE_ALLOWED_REGIONS', '台北市,臺北市,新北市', false, 'crawler', 'Alice B2B consulting allowed service regions (SSOT)', false, NOW()),
    ('ALICE_EXCLUDED_REGIONS', '', false, 'crawler', 'Alice B2B consulting excluded regions (SSOT)', false, NOW()),
    ('BLOG_FORBIDDEN_TERMS', 'Decisions API,A類,B類,C類,信心,求職,應徵,面試,履歷', false, 'marketing', 'Comma-separated internal or off-audience terms flagged on Telegram blog review cards', false, NOW()),
    ('TELEGRAPH_API_URL', 'https://api.telegra.ph', false, 'system', 'Telegraph API base URL for Instant View blog previews', false, NOW())
ON CONFLICT (key) DO UPDATE
SET value = EXCLUDED.value,
    description = EXCLUDED.description,
    updated_at = NOW();

INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected, updated_at)
VALUES
    ('MANAGEMENT_STEERING_FOCUS', '', false, 'scheduler', '每週/每月高階戰略會議之管理者重點關注焦點與驗證假設 (Management Steering Focus)', false, NOW())
ON CONFLICT (key) DO UPDATE
SET description = EXCLUDED.description,
    updated_at = NOW();

DELETE FROM public.archon_settings
WHERE key IN (
    'CRAWLER_104_SEARCH_API',
    'CRAWLER_104_DETAIL_API',
    'SCHEDULER_SENTINEL_INTERVAL_HOURS',
    'SCHEDULER_PROBE_INTERVAL_MINS',
    'SCHEDULER_PATROL_INTERVAL_MINS',
    'LAST_RUN_MONTHLY_JULES_COMPACTION'
);

INSERT INTO public.schema_migrations (version)
VALUES ('2026_02_settings_consolidated')
ON CONFLICT (version) DO NOTHING;

COMMIT;
