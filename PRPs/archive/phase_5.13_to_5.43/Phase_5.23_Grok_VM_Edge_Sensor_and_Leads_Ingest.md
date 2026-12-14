# Phase 5.23: Grok Cloud VM 採集手 `<->` Archon Gemini 單向閉環 (PRP)

> **狀態**: 已完成
> **原則**: Edge Sensor（Grok Cloud VM 無狀態採集）與 Core Brain（Archon + Gemini SSOT 評分）正交分離；零硬編碼、嚴守 SSOT / DRY、單檔 `< 360` 行、零虛假驗證。

---

## 一、實作項目與完成目標（Definition of Done）

### 1. Archon 內部批次入庫端點：`POST /internal/leads/ingest`
- **實作內容**：
  1. 於 [api_common.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/api_common.py) 定義 `LeadsIngestRequest`（直接復用 `JobData` SSOT DTO，支援 `jobs: list[JobData]`，上限 100 筆）與 `LeadsIngestResponse`（`status`, `received`, `saved`）。
  2. 於 [internal_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/internal_api.py) 新增 `POST /internal/leads/ingest`：
     - 強制驗證 [internal_auth.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/auth/internal_auth.py) 的 `X-Archon-Internal-Token`（`internal_header_decision(...) == "accepted"`，SHA-256 + `hmac.compare_digest` Fail-Closed，未帶或錯誤皆回傳 `401` / `403`）。
     - 直接交由 `JobBoardService().identify_leads_and_save(payload.jobs)` 執行既有 HyDE 向量初篩、`gemini-decision-1` A/B/C/X 評分、A:B=60:40 配額與 Supabase 去重入庫（零重複評分邏輯）。
- **完成目標（DoD）**：
  - 未帶 `X-Archon-Internal-Token` 回傳 `401`；帶錯 Token 或未設定環境變數回傳 `403`；
  - 帶正確 Token 傳入 `jobs` 時正確呼叫 `JobBoardService.identify_leads_and_save` 並回傳 `received` 與 `saved` 筆數；
  - `internal_api.py` 維持 `< 360` 行。

### 2. Grok Cloud VM 無狀態採集腳本：`scripts/grok_vm_lead_harvester.py`
- **實作內容**：
  - 提供可部署於 Grok Cloud VM 排程的獨立無狀態腳本，從環境變數讀取 `ARCHON_API_URL`、`ARCHON_INTERNAL_TOKEN` 與搜尋關鍵字（零硬編碼 URL／金鑰），透過 `Job104Crawler` 抓取原始職缺後批次 `POST` 至 `{ARCHON_API_URL}/internal/leads/ingest`（支援 `--dry-run`）。
- **完成目標（DoD）**：
  - 缺乏 `ARCHON_API_URL` 或 `ARCHON_INTERNAL_TOKEN` 時立即 Fail-Fast 拋錯；
  - 單元測試覆蓋 payload 組裝、`X-Archon-Internal-Token` 標頭與批次發送行為。

---

## 二、全域門禁驗證標準

1. `cd python && .venv/bin/ruff check src/ tests/`（`0` errors）
2. `make phase-audit`（`0` monoliths、`0` 空 `__init__.py`、`mypy src --disallow-untyped-defs` `0` errors）
3. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（`0` failed / `0` errors）

---

## 三、驗證結果實錄
- **Ruff**：`All checks passed!`（`0` errors）
- **Phase Audit**：`0` monolith files (`>400 lines`)、`0` 空 `__init__.py`、`mypy src --disallow-untyped-defs` 合計 303 檔 / 50,028 行 `0` errors
- **Pytest**：`1048 passed, 69 skipped, 4 xfailed`（涵蓋新增 [test_phase_5_23_leads_ingest.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/server/test_phase_5_23_leads_ingest.py)）
