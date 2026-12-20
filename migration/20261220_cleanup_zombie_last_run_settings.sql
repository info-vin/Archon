-- Cleanup 7 retired LAST_RUN_* zombie rows from archon_settings (removed in commit 20724ce4, Phase 5.42)
-- Execute in Cloud Supabase SQL Editor.

BEGIN;

DELETE FROM public.archon_settings
WHERE key IN (
    'LAST_RUN_ARCHITECTURE_HEALTH_AUDIT',
    'LAST_RUN_WEEKLY_ENGINEERING_RETRO',
    'LAST_RUN_INFRASTRUCTURE_AUDIT',
    'LAST_RUN_API_DEPRECATION_SCAN',
    'LAST_RUN_TECH_DEBT_AUDIT',
    'LAST_RUN_SSOT_AUDIT',
    'LAST_RUN_MONTHLY_AGENT_RULES_COMPACTION'
);

COMMIT;
