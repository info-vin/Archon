-- Phase 5.36: 《Archon: AI 導入決策沙盤》資料表與 SSOT 設定 (Idempotent)

BEGIN;

-- 1. Public card deck table (SSOT for the 12 main cards + 3 delayed backlash cards)
CREATE TABLE IF NOT EXISTS public.game_reigns_cards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    card_key TEXT UNIQUE NOT NULL,
    act SMALLINT NOT NULL CHECK (act IN (1, 2, 3)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_backlash BOOLEAN NOT NULL DEFAULT false,
    trigger_flag TEXT NULL,
    agent_role TEXT NOT NULL CHECK (agent_role IN ('alice', 'bob', 'charlie', 'david')),
    role_label TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    left_choice JSONB NOT NULL,
    right_choice JSONB NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_game_reigns_cards_active_order
    ON public.game_reigns_cards (is_active, is_backlash, act, sort_order);

ALTER TABLE public.game_reigns_cards OWNER TO postgres;
ALTER TABLE public.game_reigns_cards ENABLE ROW LEVEL SECURITY;

GRANT SELECT ON TABLE public.game_reigns_cards TO anon, authenticated;
GRANT ALL ON TABLE public.game_reigns_cards TO service_role;

DROP POLICY IF EXISTS "Public can read active reigns cards" ON public.game_reigns_cards;
CREATE POLICY "Public can read active reigns cards"
    ON public.game_reigns_cards
    FOR SELECT
    TO anon, authenticated
    USING (is_active = true);

COMMENT ON TABLE public.game_reigns_cards IS 'SSOT card deck and behavioral telemetry options for Archon: AI Readiness Tabletop Simulator.';

-- 2. Anonymous / authenticated run telemetry summary table
CREATE TABLE IF NOT EXISTS public.game_reigns_daily_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    seed_date DATE NOT NULL,
    player_key TEXT NOT NULL,
    turns_survived INTEGER NOT NULL,
    ending_key TEXT NOT NULL,
    telemetry_scores JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_game_reigns_daily_runs_date
    ON public.game_reigns_daily_runs (seed_date DESC);

ALTER TABLE public.game_reigns_daily_runs OWNER TO postgres;
ALTER TABLE public.game_reigns_daily_runs ENABLE ROW LEVEL SECURITY;

GRANT ALL ON TABLE public.game_reigns_daily_runs TO service_role;

COMMENT ON TABLE public.game_reigns_daily_runs IS 'Aggregated daily run outcomes and 4-axis diagnostic telemetry snapshots (written via service_role).';

-- 3. SSOT defaults in archon_settings (zero hardcoded game thresholds/weights in code)
INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected, updated_at)
VALUES
    ('REIGNS_DECK_SIZE', '12', false, 'game', 'Number of main dilemma cards per tabletop simulation run', false, NOW()),
    ('REIGNS_INITIAL_METER_VALUE', '50', false, 'game', 'Initial starting value for all 4 core meters', false, NOW()),
    ('REIGNS_METER_MIN', '0', false, 'game', 'Lower fatal boundary for core meters (0%)', false, NOW()),
    ('REIGNS_METER_MAX', '100', false, 'game', 'Upper fatal boundary for core meters (100%)', false, NOW()),
    ('REIGNS_WARNING_LOW', '20', false, 'game', 'Low danger pulse threshold for core meters', false, NOW()),
    ('REIGNS_WARNING_HIGH', '85', false, 'game', 'High danger pulse threshold for core meters', false, NOW()),
    ('REIGNS_FOG_BIG_DELTA_THRESHOLD', '14', false, 'game', 'Minimum absolute delta to show a large Information Fog dot', false, NOW()),
    ('REIGNS_DIAGNOSTIC_HIGH_RISK_MAX', '35', false, 'game', 'Upper bound (inclusive) for High-Risk red diagnostic badge', false, NOW()),
    ('REIGNS_DIAGNOSTIC_MODERATE_MAX', '65', false, 'game', 'Upper bound (inclusive) for Moderate warning diagnostic badge', false, NOW()),
    ('REIGNS_BG_OVERLAY_TOP_ALPHA', '0.38', false, 'game', 'Top alpha of backdrop gradient overlay (lighter to show artwork)', false, NOW()),
    ('REIGNS_BG_OVERLAY_BOTTOM_ALPHA', '0.56', false, 'game', 'Bottom alpha of backdrop gradient overlay', false, NOW()),
    ('REIGNS_BGM_DEFAULT_VOLUME', '0.35', false, 'game', 'Default BGM audio volume (0.0 - 1.0)', false, NOW()),
    ('REIGNS_SFX_DEFAULT_VOLUME', '0.65', false, 'game', 'Default SFX audio volume (0.0 - 1.0)', false, NOW()),
    ('REIGNS_DEFAULT_BGM_TRACK', 'bgm_cyberpunk', false, 'game', 'Default BGM track key matching REIGNS_ASSETS manifest', false, NOW())
ON CONFLICT (key) DO UPDATE
SET value = EXCLUDED.value,
    category = EXCLUDED.category,
    description = EXCLUDED.description,
    updated_at = NOW();

-- 4. Register migration version
INSERT INTO public.schema_migrations (version)
VALUES ('20261207_phase_5_36_reigns_tabletop')
ON CONFLICT (version) DO NOTHING;

COMMIT;
