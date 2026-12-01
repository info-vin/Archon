-- Migration: Create user_game_saves table for Archon Agency Tycoon cloud saves
-- Aligned with migration/0.2.3/01_schema_core.sql and python/src/server/services/game_service.py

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
