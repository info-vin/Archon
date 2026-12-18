-- Phase 6.11: Remove 3 legacy published blog posts that fail current BlogQualityConfig gate
-- (missing image_url, missing publish_date -> 1970/1/1 on /blog, and failing GuardrailService scores: 20, 50, 63)
-- Execute in Cloud Supabase SQL Editor.

BEGIN;

DELETE FROM public.blog_posts
WHERE id IN (
    'bc96084c-7b33-4d06-9c87-6049fbcc68c8',
    '00f7c7ee-d21d-4fb7-8c4c-e9e79ddf17a9',
    '74af9f4b-26ba-46b2-9cef-053526e525a7'
);

-- Backfill publish_date from created_at for any remaining published posts missing publish_date
UPDATE public.blog_posts
SET publish_date = COALESCE(publish_date, publish_at, created_at)
WHERE status = 'published'
  AND publish_date IS NULL;

COMMIT;
