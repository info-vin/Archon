# Phase 6.7: 全域韌性收斂計畫（Embedding / Scheduler / LLM 429 降階與 Audit 門禁補強）

> **狀態**：已完成核心防線並上線（`e01a4849` + `8c5b7884`；備註：第 2.3 節之 HF/Ollama 429 假備援已於 `a6d1be91` 主動移除，改於 `8aaa5e1b` 以 `GROUNDING_TEXT = gemini-2.5-flash-lite` 實測打通 `GoogleSearch()`）
> **核心原則**：**不打補丁、一次全域收斂、嚴守 SSOT / DRY、不造輪子、補齊 `phase_audit` 與 Skills 防線**

---

## 1. 為什麼同樣的問題一直發生？（`phase-audit` 與 `skills` 盲區盤點）

比對 [scripts/phase_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/phase_audit.py)（Step 1–13）與 [.agents/skills/](file:///Users/vincenta/GoogleKwok022/Archon/.agents/skills/)：
- 現有 `phase_audit.py` 只檢查**靜態程式碼品質與架構邊界**（Monolith、`<50L` 碎檔、`mypy`、Schema、魔術數字、`os.getenv`、Repository `.execute()` 旁路、重複密度、CC、14 天 fix ratio）。
- `cross-container-preflight` 只檢查 `agents/` 是否誤匯入 `apscheduler` 以及是否重複 `create_task + run_agent_task`。
- **現有門禁完全沒有檢查**：
  1. 健康探測／Patrol 是否在迴圈中偷打外部付費／限額 API（`health_service` 每小時打 Google Embedding）；
  2. 所有排程（含 Category 1 Stateless Patrol）是否全數納入跨實例互斥與冪等設計；
  3. 雙軌 LLM 呼叫端（`gemini_client.py` vs `llm/base.py`）在 `429` 時是否真正接到離線／備援模型。

---

## 2. 三大全域斷點實體盤點與統一收斂方案

### 斷點一：Embedding 查詢／探測未貫穿降階，且健康探測每小時白燒配額
- **現況盤點**：
  - [health_service.py:118-123](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/health_service.py#L118-L123) 每小時 `system_probe` 執行 `rag.search_documents(query="Archon", match_count=1)`，直接打 Google Embedding API（`gemini-embedding-001`）。
  - [embeddings/batch_processor.py:240-241](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/embeddings/batch_processor.py#L240-L241) 只有在 `get_config().offline_mode == True` 時才走 `_embed_offline()`；線上遇到 `429` 直接 `raise`，不會降階（且需注意 Supabase pgvector 維度一致性，若 `768` 維表不可混入 `384` 維向量，健康檢查更不應呼叫外部 Embedding API）。
- **全域收斂方案**：
  1. `health_service.py` 的 Search Responsiveness Check 改為 **零外部 Token 的 DB/pgvector 唯讀探測**（直接查詢 `archon_crawled_pages` 既有已索引向量或 `match_archon_crawled_pages` RPC 健康檢查，**徹底消除每小時 24 次無意義 Google Embedding 呼叫**）。
  2. `batch_processor.py` 補齊維度相容的 Provider 降階鏈（例如在線 `429` 時依 `Settings` 順序切換備援 Embedding Provider 或顯式標記降階，不靜默吞錯）。

### 斷點二：排程防重鎖只覆蓋 Category 2/3，Category 1（Stateless Patrol）仍雙開互撞
- **現況盤點**：
  - [scheduler_service.py:182-186](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler_service.py#L182-L186)：`system_probe`、`log_patrol`、`task_dispatcher` 走 `_schedule_stateless()`，完全沒有經過 `acquire_job_lease_flow()`。
  - 當本機 Docker 與雲端 HF 雙開時，`system_probe` 與 `log_patrol` 兩邊各自每小時跑一遍，雙倍消耗配額並重複告警。
- **全域收斂方案**：
  1. `system_probe`、`log_patrol` 統一納入共用 `acquire_job_lease_flow`（各自以合理間隔如 `interval_mins * 60` 作為時間桶鎖，雙開時只由一台執行探測）。
  2. `task_dispatcher` 維持高頻輪詢，但依賴資料庫任務狀態原子認領（`todo -> doing`），確保不重複派工。

### 斷點三：LLM `429` 降階雙軌分裂（`gemini_client.py` 未接既有 `HF_FALLBACK_MODEL` / `OLLAMA_FALLBACK_MODEL`）
- **現況盤點**：
  - [llm/base.py:130-150](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/llm/base.py#L130-L150)（`ResilientCompletions`）已有 `HF_FALLBACK_MODEL`（`google/gemma-2-2b-it`）與 `OLLAMA_FALLBACK_MODEL`（`gemma3`）。
  - 全系統共 **8 處服務**（`sales_pitch.py`、`blog_generator.py`、`lead_evaluator.py`、`report_service.py`、`content_handler.py`、`web_research_strategy.py`、`ai_operations.py`、`business_archiver.py`）直接呼叫 [gemini_client.py:24-62](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/llm/gemini_client.py#L24-L62) 的 `generate_content_with_fallback()`，該函式只在 Gemini 雙 Key 間切換，兩把 Key 同專案 `429` 即整條業務線中斷。
- **全域收斂方案**：
  1. 在 `gemini_client.py` 統一加入 `429 RESOURCE_EXHAUSTED` 最終降階出口（受 SSOT 開關控制，複用既有 `HF_FALLBACK_MODEL` / `OLLAMA_FALLBACK_MODEL` 呼叫介面，**不重造輪子**），讓上述 8 處呼叫端**一次全面受益**。
  2. 若呼叫端帶有 Gemini 專屬 `GoogleSearch()` tool，降階至 HF/Ollama 時自動剝除該 tool 並保留純文字推理，避免因不支援 tool schema 而二次報錯。

---

## 3. 制度化防線：升級 `phase_audit.py` 與 Skills（防止再犯）
1. 在 `scripts/phase_audit.py` 新增靜態韌性檢查（Step 14）：
   - 掃描 `health_service.py` / `jobs/patrol*.py` 是否在健康探測路徑直接呼叫付費/限額外部 Embedding 或 LLM API；
   - 掃描 `scheduler_service.py` 所有排程任務（除 DB 原子認領的 `task_dispatcher` 外）是否皆受跨實例鎖保護。
2. 更新 `.agents/skills/audit-qa/SKILL.md` 與 `cross-container-preflight/SKILL.md` 檢核表，將上述檢查列為必跑門禁。

---

## 4. 驗收門禁
1. `uv run --directory python ruff check src/ tests/ && uv run --directory python mypy src/`
2. `uv run --directory python python ../scripts/tia_tests.py --run`
3. 單元測試實證：模擬 Gemini 雙 Key 全 `429` 時 `generate_content_with_fallback()` 自動降階至 `HF_FALLBACK_MODEL` 成功回傳；`health_service` 探測 `0` 次 Google Embedding 呼叫；`system_probe` 雙開搶鎖互斥。
4. `make phase-audit` Exit 0。
