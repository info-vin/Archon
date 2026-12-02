-- Consolidated 2026 Schema, Security, Bot SSOT UUIDs & Historical Done-Task Archival
-- Consolidates:
--   20261118_revoke_truncate_and_test_rpcs.sql
--   20261125_align_bot_ssot_uuids.sql
--   20261129_add_leads_dual_track_fields.sql
--   20261201_create_user_game_saves.sql
-- + Phase 5.26 historical done-task archival maintenance
-- Idempotent: safe to run multiple times in Supabase Cloud SQL Editor.

BEGIN;

-- 1. Security hardening: revoke TRUNCATE & public test RPC execution
REVOKE TRUNCATE ON TABLE public.leads, public.archon_tasks, public.archon_settings FROM authenticated;

REVOKE EXECUTE ON FUNCTION public.reset_test_database() FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.seed_test_database() FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.reset_test_database() TO service_role;
GRANT EXECUTE ON FUNCTION public.seed_test_database() TO service_role;

-- 2. Align Bot SSOT UUIDs (Supervisor f0f0..., Clockwork e1bf..., POBot c0a0..., retire d0d0...)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.archon_agents WHERE agent_key = 'supervisor' AND id = 'd0e00000-0000-0000-0000-000000000000'::uuid) THEN
        DELETE FROM public.archon_agents WHERE agent_key = 'supervisor' AND id = 'd0e00000-0000-0000-0000-000000000000'::uuid;
    END IF;
END $$;

INSERT INTO public.archon_agents (id, agent_key, name, model_tier, default_tool, description)
VALUES
    ('f0f00000-0000-0000-0000-000000000000'::uuid, 'supervisor', 'Archon Supervisor', 'pro', NULL, 'Workflow Routing supervisor.'),
    ('e1bf7a99-44bf-44ce-a460-cb4e31e798f4'::uuid, 'clockwork', 'Clockwork (Ops)', 'lite', NULL, 'Automated system patrol and lifecycle scheduler.')
ON CONFLICT (agent_key) DO UPDATE
SET id = EXCLUDED.id,
    name = EXCLUDED.name,
    model_tier = EXCLUDED.model_tier,
    description = EXCLUDED.description,
    updated_at = NOW();

UPDATE public.profiles
SET id = 'c0a00000-0000-0000-0000-000000000000'
WHERE id = 'p0b00000-0000-0000-0000-000000000000'
  AND NOT EXISTS (SELECT 1 FROM public.profiles WHERE id = 'c0a00000-0000-0000-0000-000000000000');

DELETE FROM public.profiles
WHERE id = 'p0b00000-0000-0000-0000-000000000000'
  AND EXISTS (SELECT 1 FROM public.profiles WHERE id = 'c0a00000-0000-0000-0000-000000000000');

DELETE FROM public.profiles
WHERE id = 'd0d00000-0000-0000-0000-000000000000';

-- 3. Leads dual-track (David job / Alice B2B) and 104 metadata fields
ALTER TABLE public.leads
    ADD COLUMN IF NOT EXISTS location TEXT,
    ADD COLUMN IF NOT EXISTS salary TEXT,
    ADD COLUMN IF NOT EXISTS company_employees TEXT,
    ADD COLUMN IF NOT EXISTS industry TEXT,
    ADD COLUMN IF NOT EXISTS appear_date TEXT,
    ADD COLUMN IF NOT EXISTS track TEXT;

CREATE INDEX IF NOT EXISTS idx_leads_track ON public.leads (track);
CREATE INDEX IF NOT EXISTS idx_leads_location ON public.leads (location);

-- 4. Tycoon cloud saves table + RLS
CREATE TABLE IF NOT EXISTS public.user_game_saves (
    user_id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    save_data JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

ALTER TABLE public.user_game_saves OWNER TO postgres;
ALTER TABLE public.user_game_saves ENABLE ROW LEVEL SECURITY;

GRANT ALL ON TABLE public.user_game_saves TO authenticated;
GRANT ALL ON TABLE public.user_game_saves TO service_role;

DROP POLICY IF EXISTS "Users can manage their own game saves" ON public.user_game_saves;
CREATE POLICY "Users can manage their own game saves"
    ON public.user_game_saves
    FOR ALL
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

COMMENT ON TABLE public.user_game_saves IS 'Stores serialized tycoon game progress for authenticated users.';

-- 5. Archive completed tasks older than 14 days (declutter Charlie active task list)
UPDATE public.archon_tasks
SET archived = true
WHERE status = 'done'
  AND COALESCE(archived, false) = false
  AND updated_at < NOW() - INTERVAL '14 days';

-- 6. Clean up historical orphaned Auto-Repair tasks stuck in todo (>24h)
UPDATE public.archon_tasks
SET status = 'failed',
    archived = true
WHERE title LIKE 'Auto-Repair: System Errors Detected%'
  AND status = 'todo'
  AND COALESCE(archived, false) = false
  AND created_at < NOW() - INTERVAL '24 hours';

INSERT INTO public.schema_migrations (version)
VALUES ('2026_01_schema_and_security')
ON CONFLICT (version) DO NOTHING;

COMMIT;
