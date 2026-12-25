-- Phase 7.3.2 P2.1-A: Server-side idempotency receipts for internal leads endpoints.

CREATE TABLE IF NOT EXISTS public.lead_receipts (
    action TEXT NOT NULL,
    run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    response JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (action, run_id, batch_id)
);

ALTER TABLE public.lead_receipts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.lead_receipts FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.lead_receipts TO service_role;

DROP POLICY IF EXISTS "service_role_only_lead_receipts" ON public.lead_receipts;
CREATE POLICY "service_role_only_lead_receipts"
    ON public.lead_receipts
    AS PERMISSIVE
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
