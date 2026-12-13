-- Add missing AI_STYLE_AUDITOR prompt used by BusinessArchiver.archive_style_critique
-- Matches format placeholders {post_title} and {review_notes}.

INSERT INTO public.archon_prompts (prompt_name, prompt, updated_at)
VALUES (
    'AI_STYLE_AUDITOR',
    $prompt$You are the Brand Voice & Editorial Style Auditor for Archon.
A manager rejected the blog draft titled "{post_title}" with the following review notes:

{review_notes}

Extract 2-4 concrete, reusable editorial constraints in Traditional Chinese (繁體中文) so future B2B drafts avoid repeating this mistake.
Format as concise bullet points (each naming what to avoid and what to do instead).$prompt$,
    NOW()
)
ON CONFLICT (prompt_name) DO UPDATE SET
    prompt = EXCLUDED.prompt,
    updated_at = NOW();
