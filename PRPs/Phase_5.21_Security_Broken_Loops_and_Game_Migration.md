# Phase 5.21: 資安止血、斷鏈閉環修復與 `user_game_saves` 雲端對齊 (PRP)

> **狀態**: 程式碼與門禁驗證已完成（`ruff`、`make phase-audit`、`enduser-ui-fe` `vite build`、`pytest` `1065 passed`）；僅餘 `migration/20261201_create_user_game_saves.sql` 待於雲端 Supabase SQL Editor 執行。
> **原則**: 不留半成品、零虛假開發與驗證、嚴守 SSOT / DRY；**每一項實作皆附可物理比對的完成目標（DoD）**。

---

## 一、實作項目與可比對完成目標（Definition of Done）

### 1. 保留遊戲功能並補齊雲端 `user_game_saves` Migration（解決 `PGRST205` 必炸錯誤）
- **現況問題**：[migration/0.2.3/01_schema_core.sql](file:///Users/vincenta/GoogleKwok022/Archon/migration/0.2.3/01_schema_core.sql#L228-L255) 雖有定義 `public.user_game_saves`，但雲端 Supabase 實測回傳 `PGRST205: Could not find the table 'public.user_game_saves'`，導致 [game_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/game_service.py) 與 `POST /api/game/save`、`GET /api/game/load` 必失敗。
- **實作內容**：
  1. 產出獨立冪等 SQL 檔 `migration/20261201_create_user_game_saves.sql`（含 RLS 與 `service_role` / `authenticated` 權限），由使用者於雲端 Supabase SQL Editor 執行。
  2. 補齊 `tests/server/api_routes/test_game_api.py` 對 `save_game` / `load_game` 契約測試（不依賴假表名，欄位與 `user_game_saves` schema `user_id, save_data, created_at, updated_at` 100% 對齊）。
- **完成目標（可比對標準）**：
  - 雲端 Supabase 查詢 `sb.table("user_game_saves").select("*", count="exact").limit(1)` 回傳 HTTP 200（`count >= 0`，無 `PGRST205`）；
  - `test_game_api.py` 全數通過。

### 2. 資安止血：`agents_api.py` 補齊認證守門 ＋ 清除 `public/` 敏感檔案
- **現況問題**：
  1. [agents_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/agents_api.py#L53-L150) 的 `/approvals/pending`、`/tasks/{conversation_id}/resume`、`/checkpoints/{conversation_id}` 未掛 `Depends(get_current_user)`，未登入即可呼叫。
  2. `enduser-ui-fe/public/aus/` 混放 `159_notice/two_month_work_contract.md`、`151_require/`、`152_SA/*.md`、`153_testCase/sas_viya_features_table.md`、`aus/todo.md` 與 `enduser-ui-fe/playwright-report/`，隨 Vercel 靜態部署公開暴露。
- **實作內容**：
  1. 為上述 3 支 `agents_api.py` 端點補齊 `Depends(get_current_user)`（或管理員／主管權限依賴），並補寫未授權回傳 `401` 的單元測試。
  2. 刪除上述公開暴露的非種子文件與 `playwright-report/`，僅保留 [solutionsConfig.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/marketing/solutionsConfig.tsx#L70-L77) 引用的 3 個 `.html` 與 `156_resource/` 種子知識檔。
- **完成目標（可比對標準）**：
  - 未帶 Token 呼叫 `/api/agents/approvals/pending`、`/api/agents/tasks/{id}/resume`、`/api/agents/checkpoints/{id}` 實測皆回傳 `401`；
  - `enduser-ui-fe` `vite build` 通過且 `public/aus/` 不再存在合約／WBS／測試報告檔。

### 3. 修復三條既有功能斷鏈（MCP 404、Poisson Gate 誤殺、雙軌 RAG 分裂）
- **實作內容**：
  1. **MCP `/api/pages*` 404**：於 [main.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/main.py) 掛載 [pages_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/pages_api.py) `router`。
  2. **Poisson Gate 前綴錯位**：修正 [agent_tool_executor.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/agent_tool_executor.py#L41) `check_poisson_gate` 比對邏輯，統一相容 `ai-` 前綴與連字號（復用 `agent_registry` SSOT）。
  3. **雙軌 `RagService` 向量分裂**：修改根目錄 [services/rag_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/rag_service.py)，拔除硬編碼 HuggingFace `all-mpnet-base-v2`，統一改呼叫主系統 `create_embedding`（Google `gemini-embedding-001` SSOT）。
- **完成目標（可比對標準）**：
  - 測試實測 `GET /api/pages?source_id=...` 不再回傳 `404`（MCP `rag_tools.py` 端點可達）；
  - `check_poisson_gate("dev-bot", 1)` 面對 `stats_service.get_agent_xp_stats()` 回傳 `agent_id="ai-dev-bot"` 時能正確讀取真實等級而非誤判 `Unknown (XP 0)`；
  - 全庫搜尋 `all-mpnet-base-v2` 業務硬編碼歸零，雙端 `RagService` 向量模型一致。

### 4. 拔除無狀態容器「假改檔 / 假自癒」並統一 HITL 審批閉環
- **實作內容**：
  1. 移除 [self_tuning_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/self_tuning_service.py)（及 `patrol.py` 對它的呼叫，消除對已刪 `sales_prompts.py` 的 `FileNotFoundError`）；從雲端 `scheduler_service.py` 移除容器原地改檔的 `run_agent_rules_compaction` 排程。
  2. 清理 [meta_twin_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/meta_twin_service.py) 無人讀取的 `MODEL_OVERRIDE_*` 與錯位 Key `CRAWL_CONCURRENT_MAX_{AGENT}`，改為純遙測告警。
  3. 統一 HITL 審批與 Checkpoint 續跑：淘汰孤島 [execution_engine.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/agents/execution_engine.py)，將高風險工具攔截（寫入 `agent_pending_approvals` + `PENDING_APPROVAL` checkpoint + Telegram Inline 審批按鈕）收斂進 `WorkflowEngine` 單一執行引擎，並讓 `agents_api.py` `/tasks/{id}/resume` 與 Telegram 回呼共同呼叫 `WorkflowEngine.resume_from_checkpoint()`。
- **完成目標（可比對標準）**：
  - `python/src/` 內不再存在對已刪除 prompt 路徑的檔案讀取與容器端 `.agents/rules` 原地寫入；
  - 新增端對端 Mock 測試：高風險工具觸發 `PENDING_APPROVAL` 寫入 `agent_pending_approvals` → 經 `review_approval(approved=True)` → `WorkflowEngine.resume_from_checkpoint()` 成功續跑完成，消除雙引擎分裂。

---

## 二、全域門禁驗證標準（不可跳過）

1. `cd python && .venv/bin/ruff check src/ tests/`（`0` errors）
2. `make phase-audit`（`0` monoliths、`0` 空 `__init__.py`、`mypy src --disallow-untyped-defs` `0` errors）
3. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（`0` failed / `0` errors，且含本階段新增的認證、`/api/pages`、`Poisson Gate`、`user_game_saves` 與 HITL 統一閉環測試）
4. `cd enduser-ui-fe && pnpm run build`（確保清理 `public/aus/` 後前端建置無錯誤）
