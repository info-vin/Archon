# Phase 5.22: 殭屍代碼清除、Skills／分支整理與雲端 RAG/Blog 清淤 (PRP)

> **狀態**: 已完成（代碼、Skills、分支與雲端 RAG／Blog 清淤皆已實測完成並驗證：`ruff`、`make phase-audit`、`enduser-ui-fe`、`archon-ui-main`、`pytest` `1039 passed`，雲端 `archon_sources: 21 -> 6`、`crawled_pages: 66 -> 18`、`blog_posts: 23 -> 11`）
> **原則**: 零虛假開發與驗證、不改 A 壞 B；每項清理皆具備可物理比對的完成目標（DoD）。

---

## 一、實作項目與完成目標（Definition of Done）

### 1. 刪除前後端殭屍模組（共 `-16` 生產檔，含對應孤立測試）
- **後端（4 檔 / 506L）**：
  - `python/src/server/services/search/keyword_extractor.py` + `python/tests/test_keyword_extraction.py`（同步移除 `test_rag_simple.py` 孤立引用）
  - `python/src/server/api_routes/files_api.py` + `python/tests/server/api_routes/test_files_api.py`
  - `python/src/server/services/lean_compiler_service.py` + `python/tests/services/test_lean_compiler.py`
  - `python/src/server/utils/google_storage.py` + `python/tests/server/utils/test_google_storage.py`
- **前端 `enduser-ui-fe`（3 檔 / 359L）**：
  - `src/features/manager/components/ActiveForce.tsx`
  - `src/features/manager/components/OpLoadPanel.tsx`（同步更新 `ManagerNexus.test.tsx` 移除已退場元件測試）
  - `src/features/team/components/EthicsCard.tsx` + `EthicsCard.test.tsx`
- **前端 `archon-ui-main`（9 檔 / 1,331L）**：
  - `CoverageVisualization.tsx`、`OllamaInstanceHealthIndicator.tsx`、`usePaginatedInspectorData.ts`、`GlassCrawlDepthSelector.tsx`、`OllamaConfigurationPanel.tsx`、`ArchonChatPanel.tsx`、`radio-group.tsx`、`modalStandards.ts`、`PermissionGuard.tsx`
- **DoD**：雙前端 `tsc --noEmit` + `vite build` + 單元測試通過；後端 `ruff` + `make phase-audit` + 全量 `pytest` 通過。

### 2. 清理失效 Skills／Workflows／歷史 Docs、修正斷頭引用與刪除已合併遠端分支
- **實作內容**：
  1. 刪除 `.agents/skills/supabase_cloud_environment.md`、`.agents/workflows/`、`.claude/`、`archon-example-workflow/`、`.twin/diagnostics/`、`scratch/new_log.md`。
  2. 刪除 `scripts/archive/` 中 0 引用的 8 個過期檔（`auto_trim_sprites.py`, `cache_offline_packages.py`, `convert_videos.py`, `empty_tables_audit_report.md`, `process_isometric_assets.py`, `process_sprites.py`, `verify_notebooklm_lifecycle.py`, `verify_phase_5_11_4_ssot.py`）。
  3. 修正 `audit-qa/SKILL.md` 移除已刪的 `llm_judge_content`；修正 `twin-scout/SKILL.md` 與 `godot-4-audit/SKILL.md` 已刪腳本引用標註；刪除 `Makefile` 過時的 `sync-grounding`（`feat/twins`）。
  4. 刪除 6 條已 100% 合併進 `origin/dev/twins` 的遠端分支（`devbot/coverage-batch-1-2`, `devbot/weekly-audit-mypy-groups`, `devbot/backend-health-mypy`, `feat/telegram-success-log`, `ci/dev-twins-pr-checks`, `docs/gemini-md-cleanup-20261128`）。
- **DoD**：`git branch -r` 僅保留活躍分支；`.agents/` 無孤兒檔與幽靈腳本錯誤指令。

### 3. 雲端 Supabase RAG & Blog 清淤（先輸出精確 ID 清單供確認後執行）
- **實作內容**：查詢並列出雲端 `archon_sources`（重複 `b.pdf` / `d.pdf`、無關 `c.pdf`、11 筆內部 `phase-*.mdx`）與 `blog_posts`（2 篇測試文、7 篇 `2026-06-01` 假文、5 篇陳舊 `draft`）精確 ID 清單，經確認後安全清除。
- **DoD**：`archon_sources` 0 重複／無關 PDF 與內部開發日誌；`blog_posts` 僅留高含金量真實工程／業務報告。
