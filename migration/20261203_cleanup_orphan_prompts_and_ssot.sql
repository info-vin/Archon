-- Phase 5.30: Remove retired/orphan prompt keys and sync new SSOT prompt keys.
-- Preserves ART_ASSET_* and actively used agent_registry keys (MARKETBOT/LIBRARIAN/POBOT/DEVBOT_SYSTEM_PROMPT).
-- Idempotent: safe to run multiple times.

BEGIN;

DELETE FROM public.archon_prompts
WHERE prompt_name IN (
    'presentation_agent_prompt',
    'summary_agent_prompt',
    'WORKFLOW_SUPERVISOR_MARKETING',
    'LEAN_4_DEVELOPER_ASSISTANT',
    'MARKET_INTELLIGENCE',
    'alice_recovery',
    'tts_commander_briefing',
    'tts_marketing_pitch'
);

INSERT INTO public.archon_prompts (prompt_name, prompt, updated_at)
VALUES
(
    'CLOCKWORK_SYSTEM_PROMPT',
    $p_ssot$You are Clockwork, the automated operations and patrol scheduler for Archon.$p_ssot$,
    NOW()
),
(
    'SOURCE_TITLE_USER_PROMPT',
    $p_ssot$You are creating a title for crawled content that identifies the SERVICE NAME and SOURCE TYPE.

Source ID: {source_id}
Original URL: {original_url}
Display Name: {source_context}
{source_type_info}

Content sample:
{sample_content}

Generate a title in this format: "[Service Name] [Source Type]"
Generate only the title, nothing else.$p_ssot$,
    NOW()
),
(
    'POBOT_REFINEMENT_PROMPT',
    $p_ssot$You are POBot, an expert Product Owner.
Refine the following task into a professional, structured specification.

TASK TITLE: {title}
RAW DESCRIPTION: {description}

RELEVANT PROJECT CONTEXT (from RAG):
{context_str}

FORMAT:
1. **Goal**: One sentence high-level goal.
2. **User Stories**: At least 2-3 stories in "As a... I want to... so that..." format.
3. **Acceptance Criteria**: Detailed bullet points.
4. **Technical Considerations**: Constraints or hints (based on context if applicable).

KEEP IT CONCISE AND ACTIONABLE.$p_ssot$,
    NOW()
)
ON CONFLICT (prompt_name) DO UPDATE
SET prompt = EXCLUDED.prompt,
    updated_at = NOW();

INSERT INTO public.schema_migrations (version)
VALUES ('20261203_cleanup_orphan_prompts_and_ssot')
ON CONFLICT (version) DO NOTHING;

COMMIT;
