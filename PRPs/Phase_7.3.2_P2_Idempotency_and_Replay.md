# Phase 7.3.2　P2 防重與補送

[返回 Phase 7.3 索引](Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) · [P0](Phase_7.3.0_P0_Regression_and_Harvest.md) · [P1](Phase_7.3.1_P1_Dev_Isolation_and_Collaboration.md)

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [ ] P2.1 防重與補送 | 先部署服務端回執，再啟用 mini 補送 | 同 ID 同內容重送只出現一份業務結果，重回原回執；同 ID 異內容拒絕 | 模擬落庫後丟回應、併發與部分成功。對帳 DB、下游次數與模型用量；未知外部扣費須列待查 |

## P2.1　跨檔合約與發布

先確認本機隔離與持久化。P0 的 SQLite 日誌保留未知 POST，不能據此自動補送。先完成 HF 回執，再切換唯一採集端。

1. 每次按一個完整功能審查。先列路由、schema、Service、DB 約束、HTTP 呼叫者與 MCP 註冊點，再按同一個驗收案例修改。以現有 leads 為例，internal_api.py 掛載 internal_leads_api.py，後者呼叫 services/job_board_service.py。Mac mini 直接走 HTTP。只有 IDE 需要的操作才在 python/src/mcp_server/features 下加工具並核對 mcp_server.py 的 enabled/disabled 清單。
2. 查 migration 與實庫的唯一約束及既有重複資料。JobBoardService 目前先查再 insert，無法單靠預查保證併發去重。確認業務唯一鍵與租戶範圍後才補缺少的唯一索引。對同批重送以穩定 run_id + batch_id 記錄處理狀態及結果，成功重播回原結果，執行中不可再次呼叫 LLM。downstream 依 run_id 去重，保留部分批次成功也會觸發的語意。
3. 每個 PR 檢視 git diff --stat 與 git diff --check，按 .github/workflows/dev-twins-pr-checks.yml 執行相關檢查，重點為 python/tests/server/test_phase_5_23_leads_ingest.py、重送、逾時與停用排程。先確認 mini 固定版本，再合併 dev/twins。deploy-hf.yml 對僅改 migration、PRPs 或 Markdown 的 push 會略過，SQL 需獨立套用並記錄。確認 HF build SHA 對應來源提交、健康及新端點契約後才切 mini。回退順序為暫停 mini LaunchAgent、確認程序退出並切回上一版採集程式、必要時回退 HF，保留已寫入資料並對帳後才恢復。

## P2.1-A　現況與上線前置門檻（已部署）

- **已實作範圍**：服務端回執（`lead_receipts` + `execute_with_receipt`）已覆蓋帶 ID 的 `/internal/leads/ingest` 與 `/internal/leads/trigger-downstream`（無 ID 舊請求不防重），並完成 G13（技術失敗拋 `LeadTriageError` 回 503、不寫成功回執）與 G14（部分成功觸發一次下游、全零不觸發、下游失敗不掩蓋原 503）。
- **上線啟用前置門檻（不阻止 P2.1-B 隔離開發）**：先完成隔離實庫驗證與 CI，再依序套用正式 SQL、部署 HF（核對 build SHA）與切換 Mini（沿用上方發布/回退順序）。

## P2.1-B（G15）Mini 自動恢復與安全補送（已部署，待實機觀察）

**分工**：Gemini 實作與自驗；Codex 唯讀審查。

1. **SQLite 相容遷移與穩定識別碼**：
   - `scripts/harvest_journal.py` `runs` 表保存穩定 `run_id`，`batches` 表相容新增 `run_id`、`batch_id` 關聯（舊表 `ALTER TABLE` 補齊）。
   - 發送 `POST` 前於 SQLite **同一交易**原子保存 `run_id`、`batch_id` 關聯與原始請求 `payload`（不於本機另算雜湊，不 import 後端）；`ingest` 傳 `run_id` 與 `batch_id`，`trigger-downstream` 只傳 `run_id`（`batch` 標記由服務端決定）。
   - 跨日重啟沿用未完成 `day` 與既有 `run_id`/`batch_id`；舊無 ID 未知 `POST` 不可補造 ID，維持不自動重送。
   - `HarvestJournal.begin()` 改為先對帳未明 `POST`，再決定是否阻擋。
2. **單一查詢方案（已實作離線與隔離實庫版）**：
   - 新增受 `_require_internal_token` 驗證的只讀查詢端點 `POST /internal/leads/receipt-status`（同時適用 `ingest` 與 `trigger-downstream`，沿用現有 schema，由服務端單一計算並驗證原 `payload` 一致性）。
3. **狀態分支與安全補送規則（嚴禁盲重試）**：
   - **僅當**確認新版 HF、查詢明確回傳 `not_found`、原請求有 ID 且內容一致、且無未知扣費時，才允許有界原鍵補送。
   - HTTP 404/503/timeout/無法辨識**絕不**當作 `not_found`，僅有界重查；`pending` 只查不送；重查耗盡轉人工對帳。
   - `completed`：核對內容一致後只記一次結果，**重播新增模型呼叫為零**；`not_found` 首次執行可能有模型費用；`ingest` 累計已知 `saved`，`trigger-downstream` 採原 `triggered`。
   - **僅從未送出的下游**能依累計 `saved > 0` 首次觸發 `trigger-downstream`；**已送未明的下游**僅查詢並按上述規則處理；`mark-closed` 排除於自動補送之外。
   - `異內容`（`payload_hash` 不符）或未知扣費：立即中止轉人工，禁止重送。
4. **未驗清單與 ROI 實測**：
   - [ ] 隔離重現：落庫後丟回應、`not_found` 補送、`pending` 只查不送、併發 `409`、部分成功、跨日重啟、異內容 `409`、舊無 ID 不得補送、舊版 HF（404/503）阻斷補送、`completed` 重播新增模型呼叫為零。
   - [ ] 對帳指標：DB 唯一項、下游次數、Token 用量；同一觀察期下，`總投入 = 開發測試部署工時成本 + 維護工時成本 + 增量基礎設施與 Token 成本`，`效益 = 相同批次量基準節省人工工時 × 時薪 + 有證據避免的重複費用（不重複計）`，`ROI = (效益 - 總投入) / 總投入`（缺數據或分母為零時不計，不可宣稱回本）。

## 驗收紀錄

- **P2.1-A 離線回歸（2026-12-25）**：
  - **G13 修復**：`lead_evaluator.py` `parse_judge_response` 僅接受 JSON 物件或完整合法 code fence（不從陣列截取），`confidence` 必須為有限非 `bool` 且在 `0..1`，非法格式、缺 `category`、未知 `category` 與缺少 `AGENTS.md` core text 皆標記 `is_technical_failure=True`；`job_board_service.py` 先執行硬篩再請求 baseline，技術失敗拋 `LeadTriageError`（HTTP 503，不洩漏模型輸出原文，不寫成功回執）；合法 `"X"` 維持業務淘汰（HTTP 200、`saved=0`、`completed`）。
  - **G14 修復**：`test_harvest_journal.py` 使用真實 SQLite `HarvestJournal` 與 `httpx.ASGITransport` 連接 `internal_router` 執行真實 `run_harvester`，驗證第一批 `saved>0`、第二批 `503` 時仍觸發一次下游且重啟阻擋；全零不觸發下游；下游失敗（503）不掩蓋原 `ingest` 503 並於 journal 分別保留 `ingest` 與 `trigger-downstream` 各一筆 `response IS NULL`。
  - **實測數據與範圍**：`env HOME=/private/tmp python/.venv/bin/python -m pytest -q` 執行 12 檔回歸測試（`test_lead_receipts.py`、`test_harvest_journal.py`、`test_job_board_service.py`、`test_phase_5_23_leads_ingest.py`、`test_phase_5_14_lead_scoring.py`、`test_commercial_pipeline.py`、`test_telegram_lead_closed_loop.py`、`test_decisions_api_fallback.py`、`test_leads_patrol_and_triggers_batch4.py`、`test_health_and_lifespan.py`、`test_pi_runner_storage.py`、`test_marketing_service_delegation.py`），結果 **`182 passed, 3 warnings in 2.49s`（exit code 0）**；`python/.venv/bin/ruff check python/src python/tests` 結果 **`All checks passed!`（exit code 0）**。
  - **限制與待辦**：本輪為離線測試，使用 SQLite、`httpx.ASGITransport` 及 mock（`crawler`、`JobBoardService`、`scheduler_service`、`_FakeSupabase`）；前版隔離 Supabase 驗證不等於本輪實庫驗證。
- **P2.1-B（G15）離線與本機隔離實庫驗證（2026-12-25）**：
  - **實作範圍**：新增只讀查詢端點 `POST /internal/leads/receipt-status`（共用 `RECEIPT_PROTOCOL_VERSION`、`DOWNSTREAM_BATCH_ID`、`build_downstream_receipt_payload` 與 `compute_payload_hash`）；`harvest_journal.py` 相容遷移 `runs.run_id`、`batches.run_id`、`batches.batch_id`、`batches.retry_count`、`batches.replay_blocked`；`grok_vm_lead_harvester.py` 支援 `HARVESTER_AUTO_REPLAY`（預設關閉）、首次發送前協議探針、有界原鍵補送一次及 `409`/`5xx`/`pending` 阻擋重送。
  - **實測數據**：含 `test_lead_replay.py` 共 **`141 passed, 3 warnings in 1.27s`（exit code 0）**；`ruff check` 通過（exit code 0）；`mypy` 通過（`319` 檔 0 錯誤）；`phase_audit.py --offline` 通過（exit code 0）；本機隔離 Supabase 實庫腳本 `python -m scripts.verify_lead_receipts` 通過（驗證併發 `409`、同 ID 重播、異內容 `409`、`receipt-status` 兩 action / `pending` / `not_found` 與資料清理）。
  - **待辦**：`12/26` 自動採集與 DB/下游/用量對帳、ROI 實測待驗，故 `P2.1` 維持未勾選。
- **P2.1 正式部署紀錄（2026-12-25）**：
  - **PR #690（`62408ea4`）**：三項 CI（`51746223397`）通過並合併至 `dev/twins`。
  - **正式 SQL**：`lead_receipts` PK（`['action', 'run_id', 'batch_id']`）、RLS 與權限（`anon`/`authenticated` 無權、`service_role` 可讀寫）已驗。
  - **HF 部署**：run `51747110176`（`62408ea4`）`/health` 回傳 `ready=true`、`schema_valid=true`。
  - **Mac mini 部署**：`trial-62408ea4` 四檔 SHA256 一致、真實 `verify_receipt_protocol`（`not_found`）通過；備份於 `~/archon-harvester/backups/20261225T072945Z`；LaunchAgent 為 `waiting`（`07:21`、`HARVESTER_MAX_TOTAL_JOBS=50`、`HARVESTER_AUTO_REPLAY=true`），未手跑採集。
