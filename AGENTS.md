# AGENTS.md

Archon 專案所有 AI 代理（Codex、Gemini CLI / Antigravity、Claude）共用之唯一常駐規則 SSOT。
請保持本檔 **< 150 行**：只記錄無法從程式碼推導的硬邊界與關鍵入口；長篇流程放 `.agents/skills/`，歷史紀錄放 `docs/archive/`。

## 環境與拓樸邊界
- **雲端資料庫**：連接雲端 Supabase。遇權限或 Schema 問題**嚴禁使用 `docker exec` 強修**；一律產出 `migration/` SQL 交由人類執行。修改欄位前先讀 `migration/` 實體 SQL，禁止憑空猜測欄位名。
- **服務拓樸**：後端 API / Scheduler / Worker 部署於 Hugging Face Spaces；前端部署於 Vercel；正式採集主機為 Mac mini。
- **Admin UI 連接埠**：`enduser-ui-fe` 的 Port 永遠是 **`5173`**，**不是 `3737`**（`3737` 為 `archon-ui-main`）。
- **Docker 拓樸對帳**：修改 Dockerfile、`.env` 或建置依賴前，先掃描 `docker-compose.yml` 所有 `build.dockerfile`，確保修復同等覆蓋所有受影響容器。
- **網路隔離**：嚴防 Docker 內部 DNS（如 `supabase_kong`）洩漏至瀏覽器。

## 不可妥協的程式與驗證紅線
- **Fix-forward / 無向後相容**：移除廢棄代碼，不留 legacy wrapper 或向後相容別名。
- **Fail-Fast & 禁假資料**：啟動失敗、缺環境變數、驗證或權限錯誤必須立刻拋出明確錯誤（保留 `exc_info=True`）。嚴禁回傳 `None` 掩蓋失敗，嚴禁以假資料冒充真實結果。批次處理可跳過失敗項並完整回報成功數與失敗清單。
- **Model SSOT**：禁止在程式碼中硬編碼 LLM 模型名稱，一律由 DB 或環境變數統一管理。
- **資料庫查詢**：後端嚴禁使用 `.single()`，改用安全陣列查詢防止 HTTP 500。
- **RBAC 權限**：後端 Service 嚴禁手寫 `profile["permissions"] = []`，由 `RBACService` 動態注入。
- **路由防禦**：FastAPI 子路由已含 `prefix` 時，主入口嚴禁重複加上前綴（防 `/api/api` 404）。
- **前後端契約與測試同步**：修改 Service/Repository 回傳型別時，同步以 `grep` 更新所有測試 Mock，嚴防單元測試掩護型別斷層；UI 開發前先讀 `PRPs/ai_docs/UI_STANDARDS.md`。
- **零虛假驗證**：未實際執行的項目不得宣稱通過；修改完畢需附實際命令與結果。
- **註解紀律**：只解釋功能與原因，不寫 `CHANGED`、`SIMPLIFIED`、`LEGACY`、`beta` 等歷程字眼。

## 常用工具與指令
- **Python 後端 (`python/`)**：使用 `uv`（`uv run pytest`、`uv run ruff check`、`uv run mypy src/`）
- **前端 (`archon-ui-main/`)**：`/src/features` 使用 Biome（`npm run biome`、`npm run biome:fix`），舊程式使用 ESLint（`npm run lint:files <path>`），型別 `npx tsc --noEmit`，測試 `vitest run`
- **根目錄標準門禁**：
  - `make lint`（前後端靜態與型別檢查）
  - `make test`（前後端測試）
  - `make audit-qa`（無破壞性全量品質公證，不重置 DB）
  - `make phase-audit`（架構與 400 行 Monolith 門禁）

## 按需文件與 Skills 索引（用時再讀，勿搬入本檔）
- **架構與規範**：
  - `PRPs/ai_docs/ARCHITECTURE.md`（系統架構）
  - `PRPs/ai_docs/API_NAMING_CONVENTIONS.md`（API 命名）
  - `PRPs/ai_docs/DATA_FETCHING_ARCHITECTURE.md`、`PRPs/ai_docs/QUERY_PATTERNS.md`（TanStack Query）
  - `PRPs/ai_docs/ETAG_IMPLEMENTATION.md`（ETag）
  - `PRPs/ai_docs/UI_STANDARDS.md`（前端 UI 規範與 Anti-Patterns）
- **專案 Skills (`.agents/skills/`)**：
  - `code-review`（審查 `git diff`）、`audit-qa`（交付前公證）、`phase-audit`（文件與代碼對帳）
  - `anti-fragmentation`（Python 碎檔收斂）、`cross-container-preflight`（跨容器依賴與單一入隊）
  - `b2b-content-hygiene`（Telegram 預演與護欄）、`twin-scout`（數位雙生驗證）
  - `token-hygiene`（雙模型 Token 稽核、`agy` 派工與切窗規範）
- **歷史日誌封存**：`docs/archive/journal_2026_12.md`（2026 年 11–12 月完整紀錄；請勿再寫回常駐規則檔）
