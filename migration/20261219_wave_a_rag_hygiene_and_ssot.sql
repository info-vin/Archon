-- Wave A: RAG Hygiene, Authoritative Taiwan B2B Crawler Targets & Knowledge Governance SSOT
-- Execute in Cloud Supabase SQL Editor.
-- 1. Remove unrelated test crawler target ('農民曆') while preserving table schema & Engineering targets (RV-4).
-- 2. Remove ONLY the uploaded test file 'a.pdf' (file-apdf-9ff2e578), preserving real Archon docs/case studies
--    (integration_casestudy_wItem.md, backend.md, user_interface.md, archon_core_overview.md).
-- 3. Seed verified Taiwan B2B governance, subsidy/case-study, and OWASP/NIST official URLs into archon_crawler_targets.
-- 4. Upsert SSOT RagConfig governance keys into archon_settings (zero hardcoding).

BEGIN;

-- 1. Remove '農民曆' test target, WAF-blocked sme.gov.tw/drsme/, and old redirected NIST URL
DELETE FROM public.archon_crawler_targets
WHERE id = 'be8eeb18-ee35-45d1-a9df-1202b3b2a645'
   OR target_url IN (
       'https://www.sme.gov.tw/drsme/',
       'https://airc.nist.gov/AI_RMF_Knowledge_Base/AI_RMF'
   );

-- 2. Remove ONLY stale uploaded test PDF (preserve real architecture & integration case study sources)
DELETE FROM public.archon_crawled_pages
WHERE source_id = 'file-apdf-9ff2e578';

DELETE FROM public.archon_sources
WHERE source_id = 'file-apdf-9ff2e578';

-- 3. Seed authoritative Taiwan B2B & AI governance URLs (idempotent via WHERE NOT EXISTS)
INSERT INTO public.archon_crawler_targets (target_url, max_depth, is_active, description, whitelist, update_frequency, department)
SELECT v.target_url, v.max_depth, true, v.description, v.whitelist, v.update_frequency, v.department
FROM (
    VALUES
        (
            'https://www.aiec.org.tw',
            2,
            '數發部 AI 產品與系統評測中心（AIEC 10 大評測規範）',
            ARRAY['www.aiec.org.tw'],
            'bi-weekly',
            'Sales'
        ),
        (
            'https://www.fsc.gov.tw/ch/home.jsp?id=478&parentpath=0,7',
            2,
            '金管會金融業運用人工智慧(AI)指引六大核心原則',
            ARRAY['www.fsc.gov.tw'],
            'bi-weekly',
            'Sales'
        ),
        (
            'https://www.smebiz.org.tw/',
            2,
            '經濟部商業服務業智慧轉型專區（服務業 AI 補助與案例）',
            ARRAY['www.smebiz.org.tw'],
            'bi-weekly',
            'Marketing'
        ),
        (
            'https://genai.owasp.org/llm-top-10/',
            2,
            'OWASP Top 10 for LLM Applications（資安與權限隔離依據）',
            ARRAY['genai.owasp.org/llm-top-10'],
            'bi-weekly',
            'Sales'
        ),
        (
            'https://airc.nist.gov/airmf-resources/airmf/',
            2,
            'NIST AI Risk Management Framework（企業 AI 治理框架）',
            ARRAY['airc.nist.gov/airmf-resources'],
            'bi-weekly',
            'Sales'
        )
) AS v(target_url, max_depth, description, whitelist, update_frequency, department)
WHERE NOT EXISTS (
    SELECT 1 FROM public.archon_crawler_targets t WHERE t.target_url = v.target_url
);

-- 4. Upsert Knowledge Governance SSOT settings
INSERT INTO public.archon_settings (key, value, category, description, is_encrypted)
VALUES
    (
        'KNOWLEDGE_ALLOWED_CATEGORIES',
        'offering_architecture,verified_case_study,sales_playbook,editorial_constraint',
        'rag',
        'SSOT allowlist of B2B knowledge base categories for RAG ingestion',
        false
    ),
    (
        'KNOWLEDGE_TTL_DAYS',
        '90',
        'rag',
        'Freshness TTL (days) before unverified RAG sources are flagged stale',
        false
    ),
    (
        'KNOWLEDGE_AUTO_ARCHIVE_MIN_SCORE',
        '85',
        'rag',
        'Minimum AI quality score required to auto-archive sales pitches and approved blogs into RAG',
        false
    )
ON CONFLICT (key) DO UPDATE SET
    value = EXCLUDED.value,
    category = EXCLUDED.category,
    description = EXCLUDED.description,
    updated_at = NOW();

COMMIT;
