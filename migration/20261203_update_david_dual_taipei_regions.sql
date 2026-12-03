-- Update David job-search regions (include New Taipei, exclude Neihu & Xizhi) and reason exclusion SSOT
INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected)
VALUES
    ('DAVID_ALLOWED_REGIONS', '台北市,臺北市,新北市', false, 'crawler_config', 'David 求職軌道允許縣市（含雙北）', false),
    ('DAVID_EXCLUDED_REGIONS', '內湖,汐止', false, 'crawler_config', 'David 求職軌道排除行政區（交通瓶頸區）', false),
    ('DAVID_EXCLUDE_REASON_KEYWORDS', 'SI,系統整合,派遣,獵頭', false, 'crawler_config', 'David 求職軌道於 C 類中仍須排除之原因關鍵字', false)
ON CONFLICT (key) DO UPDATE SET
    value = EXCLUDED.value,
    description = EXCLUDED.description,
    updated_at = NOW();

INSERT INTO public.schema_migrations (version)
VALUES ('20261203_update_david_dual_taipei_regions')
ON CONFLICT (version) DO NOTHING;
