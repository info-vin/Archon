-- Phase 7.3.2 P2: Auditable per-item lead receipts, failure closure, and run/batch/item token usage correlation.
-- Additive, idempotent migration for human execution in Supabase SQL Editor.

BEGIN;

-- 1. Track closure timestamp on lead_receipts (supports status: pending | completed | failed)
ALTER TABLE public.lead_receipts
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- 2. Per-item auditable persistence for /internal/leads/ingest batches
CREATE TABLE IF NOT EXISTS public.lead_receipt_items (
    action TEXT NOT NULL DEFAULT 'ingest',
    run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    item_index INTEGER NOT NULL,
    source_job_url TEXT,
    payload_hash TEXT NOT NULL,
    item_status TEXT NOT NULL DEFAULT 'pending',
    decision TEXT,
    stage TEXT,
    error_code TEXT,
    error_detail TEXT,
    has_unknown_side_effect BOOLEAN NOT NULL DEFAULT false,
    lead_id UUID REFERENCES public.leads(id) ON DELETE SET NULL,
    model_calls INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (action, run_id, batch_id, item_index),
    CONSTRAINT fk_lead_receipt_items_receipt
        FOREIGN KEY (action, run_id, batch_id)
        REFERENCES public.lead_receipts(action, run_id, batch_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_lead_receipt_items_status
    ON public.lead_receipt_items (run_id, batch_id, item_status);

CREATE INDEX IF NOT EXISTS idx_lead_receipt_items_source_url
    ON public.lead_receipt_items (source_job_url)
    WHERE source_job_url IS NOT NULL;

ALTER TABLE public.lead_receipt_items ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.lead_receipt_items FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.lead_receipt_items TO service_role;

DROP POLICY IF EXISTS "service_role_only_lead_receipt_items" ON public.lead_receipt_items;
CREATE POLICY "service_role_only_lead_receipt_items"
    ON public.lead_receipt_items
    AS PERMISSIVE
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

-- 3. Correlate token_usage rows with lead ingest run/batch/item (nullable for backward compatibility)
ALTER TABLE public.token_usage
    ADD COLUMN IF NOT EXISTS run_id TEXT,
    ADD COLUMN IF NOT EXISTS batch_id TEXT,
    ADD COLUMN IF NOT EXISTS item_index INTEGER;

CREATE INDEX IF NOT EXISTS idx_token_usage_receipt_item
    ON public.token_usage (run_id, batch_id, item_index)
    WHERE run_id IS NOT NULL;

COMMIT;
