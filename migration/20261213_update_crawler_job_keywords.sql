-- Replace noisy 'Python' keyword with '流程自動化' in CRAWLER_JOB_KEYWORDS
-- Keeps AI, AI系統整合, AI自動化流程, 大語言模型應用 intact.

INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected)
VALUES (
    'CRAWLER_JOB_KEYWORDS',
    '流程自動化, AI, AI系統整合, AI自動化流程, 大語言模型應用',
    false,
    'crawler',
    '104 每日商機爬蟲關鍵字（移除高雜訊 Python，改用流程自動化）',
    false
)
ON CONFLICT (key) DO UPDATE SET
    value = EXCLUDED.value,
    updated_at = NOW();
