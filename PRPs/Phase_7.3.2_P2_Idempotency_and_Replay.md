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

## P2.1-C　12/26 事件復盤、逐筆持久化、失敗結案與跨日續跑（離線已驗，待套用 SQL 與部署）

- **12/26 第 3 批問題定位**：第 3 批 10 筆中有 9 筆業務淘汰、1 筆 Judge 技術失敗，服務端依 G13 回傳 HTTP `503`，但 `lead_receipts` 停留在 `status='pending'`，且無逐筆狀態表與失敗結案機制，導致後續 20 筆未送且跨日/重啟持續遭 `pending` 與 `replay_blocked=1` 阻擋。
- **本輪實作範圍（HEAD `8ec68fe2` 工作樹）**：
  1. **SQL Migration（待人工於 Supabase 執行）**：[20261226_lead_receipt_items_and_usage_correlation.sql](../migration/20261226_lead_receipt_items_and_usage_correlation.sql) 新增 `public.lead_receipt_items`（主鍵 `(action, run_id, batch_id, item_index)`、FK 關聯 `lead_receipts`、RLS 限 `service_role`），為 `lead_receipts` 補 `updated_at`，並為 `public.token_usage` 新增可空 `run_id`、`batch_id`、`item_index` 與局部索引。
  2. **安全 Judge 錯誤分類與用量關聯**：`lead_evaluator.py` `LeadJudgeResult` 保留安全 `error_code`（`judge_empty_response`、`judge_non_object_json`、`judge_invalid_json`、`judge_missing_category`、`judge_unknown_category`、`judge_invalid_confidence`、`judge_missing_core_text`、`judge_missing_api_key`、`llm_transport_*`）與 `has_unknown_side_effect`（不洩漏模型輸出原文）；`token_usage_service.py` 新增 `receipt_usage_scope` 自動將 `run_id`/`batch_id`/`item_index` 關聯至 `token_usage`，並對缺 `usage_metadata`、缺定價或 `token_usage` 寫入失敗標記 `usage_confirmed=False`、`cost_usd=None` 與 `has_unknown_side_effect=True`（絕不將未確認費用當作已知零）。
  3. **逐筆持久化與失敗結案**：`lead_batch_triage.py`（`persist_items_or_raise`）與 `job_board_service.py` 逐筆寫入 `lead_receipt_items`（`saved`/`rejected`/`skipped_existing`/`failed`），絕不吞掉 `lead_receipt_items` 寫入失敗（寫入失敗改拋出錯並以 `503` + `status='failed'` + `has_unknown_side_effect=True` 阻擋重送，不重做 `leads` 副作用）；部分有效 leads 於 `LeadTriageError` 前即完成 `leads` 入庫；`internal_leads_api.py` + `lead_receipts.py` + `lead_receipt_repository.py` 於技術失敗時維持回傳 HTTP `503`（G13），同時將 `lead_receipts` 結案為 `status='failed'`（含結構化 `saved`/`rejected`/`skipped_existing`/`failed`/`failed_items`/`has_unknown_side_effect`/`model_usage`）。`lead_receipt_repository.py` `_fetch_paginated` 直接使用 `.range()` 依實際回傳筆數遞增（不依賴 `hasattr(type(query), "range")`，亦不假設服務端每次必回 `1,000` 列），直到空頁或精確 `count`，並以穩定排序（`list_receipt_items` 按 `batch_id,item_index`、`list_run_receipts` 按 `created_at,action,batch_id`、`list_run_token_usage` 按 `created_at,id`）讀取且對非預期 DB 回傳結構顯式報錯（不吞錯）；`query_receipt_status` 讀取 `lead_receipt_items` 失敗必回 `503`（不吞為 `None`）。同鍵重送 `/ingest` 回 `409`；舊 `pending` 維持 `409` 與 `status='pending'` 禁盲送。
  4. **跨日續跑與可查證 ROI／對帳稽核**：`harvest_journal.py` 新增 `batches.terminal_status`、`runs.failed_count`、`received_failed()` 與 `failure_summary()`；`grok_vm_lead_harvester.py` 修正既有 E402 並嚴格驗證四類總數守恆（`saved+rejected+skipped_existing+failed==received`、`failed>=1`）、`failed_items` 數量/唯一 `item_index`/URL 與原 `payload` 一致、明確布林 `model_usage.usage_confirmed is True` 與 `has_unknown_side_effect is False`（缺 `model_usage`/欄位/`null`/字串皆阻擋）、外層 `items` 若提供必逐筆確認終態（禁止 `pending`）、明確布林 `has_unknown_side_effect is False`、四類統計與失敗索引一致；僅人工核准之舊批次（`reconciled_manually=True`、`manual_audit=True`、`usage_confirmed=True`）允許無 `items` 通過。外層 `completed` 禁收內層 `failed`，且 `main()` 於 `completed_with_failures` 回傳明確非零退出碼 `4`（保留成功項與跨日進度）；`lead_receipt_audit.py` + `GET /internal/leads/run-audit/{run_id}` 採成功／失敗一致契約，對不存在 `run_id`、`pending` 批次／明細、缺追蹤、明細數不完整或 `NULL` 費用絕不回報已確認零成本（強制 `roi_status='insufficient_data'`、`roi=None`、`usage_confirmed=False`）；`scripts/verify_lead_receipts.py` 改用 `get_model_path("DEFAULT_TEXT")`（無寫死模型），同步 `_slow_identify` 簽名（`run_id`/`batch_id`），擴充真實 `JobBoardService`、`lead_receipt_items`、`token_usage` 關聯、`run-audit` 與五表清零驗證（`_cleanup_run`），並明確以服務替身隔離非目標 `agent_registry.get_agent_config`（免查 `archon_agents`）與外部 LLM／embedding／排程呼叫。
- **12/26 舊 `pending` 批次人工對帳流程（嚴禁盲送或自動跳過）**：
  1. 於 mini 以唯讀模式執行 `python scripts/reconcile_lead_run.py --journal <state>/harvest.sqlite3`（已補 `_REPO_ROOT` 至 `sys.path`，直接執行與 `-m scripts.reconcile_lead_run` 皆可；僅篩選 `action='ingest'`，多 `pending` 批次無 `--batch-id` 則失敗退出，且顯式 `--payload-hash` 若與選中批次計算之 `payload_hash` 衝突必拒絕不覆寫）取得卡住批次的 `run_id`、`batch_id`、精確 `payload_hash` 與 10 筆 URL，以及剩餘 20 筆 `pending` 狀態。
  2. 依輸出之唯讀 SQL 查詢 Supabase `lead_receipts`、`leads`（確認實際入庫筆數）、`archon_logs`（`job_board_service_triage` 核對 9 筆淘汰階段與原因）與 `token_usage`（拆分為該 `run_id`/`batch_id` 精確關聯查詢與有時窗限定之 `run_id IS NULL` 舊資料查詢，不設全域 `LIMIT 100`，無 `run_id` 舊扣費一律視為未歸因未知）。
  3. **僅在確認無未知副作用／未知扣費後**，由人工顯式指定 `--batch-id`、`--failed-stage`、`--failed-error-code`、`--confirm-manual-audit` 與 `--confirm-usage`（預設 `token_cost_usd` 為 `None` 不假定 `$0`），核對四類總數、`--failed-url` 對應原批次精確 `item_index`、`reconciled_manually=true`、`manual_audit=true` 與 `model_usage.usage_confirmed=true` 後，方產生帶 `AND payload_hash = ...` 條件之 `UPDATE public.lead_receipts SET status = 'failed', response = ... WHERE action = 'ingest' AND run_id = ... AND batch_id = ... AND payload_hash = ... AND status = 'pending'` 供人工於 Supabase SQL Editor 執行；若發現未知副作用或異常扣費則維持阻擋並人工處理。
- **P2.1-C 驗證紀錄（2026-12-26 第四輪收尾 `4b` 修正後）**：
  - **本輪離線門禁與實測（日誌留存 `/private/tmp/archon-p2.8Mte3w/*4b.{log,exit}`）**：
    - `pytest`（14 檔含 `test_phase_7_3_2_p2_reconciliation.py` 反例，所有模型名稱改走 `model_ssot.get_model_path("DEFAULT_TEXT")`；含 `_fetch_paginated` 短頁 `server_page_limit=2` 跨頁翻取／穩定排序／精確 `count` 早停、`reconcile_lead_run` `--journal` 與衝突 `--payload-hash` 拒絕、`verify_lead_receipts` 禁查非目標 `archon_agents`）：**`210 passed, 3 warnings in 26.73s`（`PYTEST4B_EXIT=0`）**。
    - `reconcile_lead_run.py --help` 直接執行與 `-m scripts.reconcile_lead_run --help`：**兩者皆 exit `0`（`CLI4B_EXIT=0`）**。
    - `ruff check python/src python/tests scripts/grok_vm_lead_harvester.py scripts/harvest_journal.py scripts/reconcile_lead_run.py scripts/verify_lead_receipts.py`：**`All checks passed!`（`RUFF4B_EXIT=0`）**。
    - `mypy src --ignore-missing-imports`：**`Success: no issues found in 321 source files`（`MYPY4B_EXIT=0`）**。
    - `phase_audit.py --offline`：**通過（`PHASE_AUDIT4B_EXIT=0`）**。
  - **Codex 隔離實庫驗證紀錄（本機 `127.0.0.1:54321`，非正式環境）**：於 4b 前由 Codex 對本機隔離 Supabase 實測重跑 `20261226_lead_receipt_items_and_usage_correlation.sql` migration 兩次（冪等無誤）並執行 `PYTHONPATH=python python/.venv/bin/python -m scripts.verify_lead_receipts` `PASS`、五表（`lead_receipts`、`lead_receipt_items`、`token_usage`、`leads`、`archon_logs`）資料清零；該隔離庫僅建置該 5 張表（無 `archon_agents`），且腳本內針對 `agent_registry.get_agent_config`、`JobBoardService._fetch_excluded_companies`/`_get_crawler_config`、`decisions_client.classify_choice`、`LeadEvaluator.generate_llm_response`、`embedding_service.create_embedding`、`StatsService.add_agent_action_log` 及 `scheduler_service` 皆使用離線／記憶體服務替身，**不等同於正式環境驗收**。
- **未驗缺口（正式未驗故維持未勾選）**：尚未執行正式 Supabase SQL migration、尚未執行正式環境 HF 部署與 Mac mini 實機續跑／對帳觀察，且離線測試主要使用 `_InMemorySupabase`、`_FakeSupabase`、SQLite、`httpx.ASGITransport` 及上述服務替身。
