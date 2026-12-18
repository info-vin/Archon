-- Phase 6.12: Backfill legacy archon_tasks.feature IS NULL rows to canonical TaskFeatureEnum SSOT values
-- Execute in Cloud Supabase SQL Editor so historical tasks align with TaskFeatureEnum without frontend title regex.

BEGIN;

UPDATE public.archon_tasks
SET feature = 'daily_executive_summary'
WHERE feature IS NULL
  AND title LIKE '[%] Executive Summary%';

UPDATE public.archon_tasks
SET feature = 'content_marketing'
WHERE feature IS NULL
  AND (title LIKE 'Daily Market Intelligence%' OR title LIKE 'AI Draft from Leads%');

UPDATE public.archon_tasks
SET feature = 'sales_followup'
WHERE feature IS NULL
  AND (title LIKE '[Sales Follow-up]%' OR title LIKE '[Telegram]%' OR title LIKE '[總經理拍板]%');

COMMIT;
