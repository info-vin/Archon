-- Migration: Add dual-track (David job / Alice B2B) and 104 metadata fields to leads
-- Date: 2026-11-29
-- Idempotent: Safe to run multiple times in Supabase Cloud SQL Editor

ALTER TABLE public.leads
    ADD COLUMN IF NOT EXISTS location TEXT,
    ADD COLUMN IF NOT EXISTS salary TEXT,
    ADD COLUMN IF NOT EXISTS company_employees TEXT,
    ADD COLUMN IF NOT EXISTS industry TEXT,
    ADD COLUMN IF NOT EXISTS appear_date TEXT,
    ADD COLUMN IF NOT EXISTS track TEXT;

CREATE INDEX IF NOT EXISTS idx_leads_track ON public.leads (track);
CREATE INDEX IF NOT EXISTS idx_leads_location ON public.leads (location);
