-- Phase 7.5 P75-20270101: Persistent per-candidate idempotency receipts for Daily Market Report.
-- Prevents duplicate drafting, rewriting, notifications, and billing across timeout reclamations
-- and concurrent workers without mutating any existing production blog_posts rows.
-- Additive, idempotent migration for human execution in Supabase SQL Editor.

BEGIN;

CREATE TABLE IF NOT EXISTS public.blog_daily_candidate_receipts (
    task_id TEXT NOT NULL,
    candidate_key TEXT NOT NULL,
    candidate_index INTEGER NOT NULL,
    lead_id TEXT,
    company_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    blog_post_id TEXT,
    ai_score INTEGER,
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    skip_reason TEXT,
    has_unknown_side_effect BOOLEAN NOT NULL DEFAULT true,
    notification_status TEXT NOT NULL DEFAULT 'not_needed',
    notification_error TEXT,
    usage_summary JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (task_id, candidate_key),
    CONSTRAINT chk_blog_daily_candidate_receipts_status
        CHECK (status IN ('pending', 'review', 'draft', 'skipped_no_evidence', 'failed')),
    CONSTRAINT chk_blog_daily_candidate_receipts_notification_status
        CHECK (notification_status IN ('not_needed', 'pending', 'sent', 'failed', 'unknown'))
);

CREATE INDEX IF NOT EXISTS idx_blog_daily_candidate_receipts_task_status
    ON public.blog_daily_candidate_receipts (task_id, status);

CREATE INDEX IF NOT EXISTS idx_blog_daily_candidate_receipts_lead_id
    ON public.blog_daily_candidate_receipts (lead_id)
    WHERE lead_id IS NOT NULL;

DROP TRIGGER IF EXISTS update_blog_daily_candidate_receipts_updated_at
    ON public.blog_daily_candidate_receipts;
CREATE TRIGGER update_blog_daily_candidate_receipts_updated_at
    BEFORE UPDATE ON public.blog_daily_candidate_receipts
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

ALTER TABLE public.blog_daily_candidate_receipts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.blog_daily_candidate_receipts FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.blog_daily_candidate_receipts TO service_role;

DROP POLICY IF EXISTS "service_role_only_blog_daily_candidate_receipts"
    ON public.blog_daily_candidate_receipts;
CREATE POLICY "service_role_only_blog_daily_candidate_receipts"
    ON public.blog_daily_candidate_receipts
    AS PERMISSIVE
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

COMMIT;
