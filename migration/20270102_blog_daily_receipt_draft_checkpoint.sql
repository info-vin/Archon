-- Phase 7.5 0102-RCA: Additive durable draft checkpoint & single-consumer recovery lease columns
-- on public.blog_daily_candidate_receipts (service_role RLS only; never leaks draft text to tasks/logs/Telegram).
-- Idempotent migration for human execution in Supabase SQL Editor.

BEGIN;

ALTER TABLE public.blog_daily_candidate_receipts
    ADD COLUMN IF NOT EXISTS draft_checkpoint JSONB,
    ADD COLUMN IF NOT EXISTS checkpoint_stage TEXT,
    ADD COLUMN IF NOT EXISTS recovery_lock_owner TEXT,
    ADD COLUMN IF NOT EXISTS recovery_claimed_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_blog_daily_candidate_receipts_recoverable
    ON public.blog_daily_candidate_receipts (task_id, checkpoint_stage)
    WHERE recovery_lock_owner IS NULL AND blog_post_id IS NULL;

COMMIT;
