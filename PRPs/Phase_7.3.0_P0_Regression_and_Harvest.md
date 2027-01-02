# Phase 7.3.0　P0 回歸驗收與採集保全

**狀態（2027-01-02）**　P0.1（免費範圍）、P0.2、P0.4 **已結案**（付費多代理模型仍未授權）；**僅 P0.3 未結**。50 筆三日觀察（12/30–01/01）已通過並放量至 384 上限；01/02 首日 273 筆於第 12 批遇 503（`judge_invalid_json`），尚餘 153 筆未分批，待部署後恢復對帳；12/26 舊 `pending` 批次仍隔離。Codex 本機獨立回歸 `279 passed, 5 warnings`，未部署、未補送。

[返回 Phase 7.3 索引](Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) · [歷史紀錄](archive/Phase_7.3_History_20261224.md)

**歷史快照**　2026-12-28：P0.1（免費範圍）、P0.2、P0.4 已結案，HF `4d7ca31a`、mini `ec7a9941`（12/23 手動補採不計入三日）；2026-12-29：mini 切至 `2398c857`（詳見下方紀錄）。

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [x] P0.1 驗收判定 | scripts/twin_scout.py 的角色結果、彙總、診斷與 CLI 出口；Makefile 對應入口 | 必要角色齊全且全部明確成功才回 0。缺資料、錯誤和未執行須可區分並阻擋通過 | 分別跑 audit、scenario、smoke；單角色逾時、空報告、預期 3 卻顯示 13 均不得誤放。合法 0、空態及預期拒絕仍能通過 |
| [x] P0.2 跨層契約 | 擴充 test_phase_7_1_route_parity.py、test_phase_6_11_contracts.py 和 dev-twins-pr-checks.yml。沿用 OpenAPI 與既有 RBAC 來源 | 同一記錄從 UI 動作到 HTTP method、schema、權限、Service、隔離 DB 回讀，再刷新 UI | 兩個前端各列實際呼叫者。錯 method、缺欄位、無權限、標題存在但內容失敗必須被抓到；拒絕寫入的 DB 差異為零 |
| [ ] P0.3 採集保全 | mini 主機與 Pi 回切見下方交接規則。先固定版本、分辨空頁及失敗、持久化，再啟用後續補送 | 斷網重啟後能列出所有已提交項、未完成頁及錯誤 | 狀態卷缺席不得退寫其他位置；不得重複執行採集或跳過未知頁。此階段不自動重送結果不明的 POST |
| [x] P0.4 mini 唯讀 | 見下方盤點；另存私人清單 | 可重現逐位元組相同比對和失敗清單 | 重疊共享、硬連結、未讀取項不得算成已確認節省；不刪檔 |

### 2026-12-24 `a03aa038` 最終部署回歸與 P0.3 隔離故障恢復證據

- **PR #688 CI（`8c9099eb`）**：[Run `51498554488`](https://github.com/info-vin/Archon/actions/runs/51498554488) 三大 job 全數 `success`（Backend `pytest, ruff, mypy` 含 `ffmpeg`、Playwright Chromium、`backend_type_health`、`preflight_cross_container`、`phase_audit --offline`；`enduser-ui-fe` `tsc, vitest, test:e2e`；`archon-ui-main` `tsc, vitest, build`）。
- **Merge & HF 部署（`a03aa038`）**：[Deploy to Hugging Face Spaces `51499912204`](https://github.com/info-vin/Archon/actions/runs/51499912204) `success`；`/health` 回報 `git_sha: "a03aa038"`、`ready: true`、`schema_valid: true`。
- **公開 Smoke（`a03aa038`）**：`uv run --project python python scripts/twin_scout.py --mode smoke --public-only` → Exit 0（`4 routes + 2 APIs, 0 broken images`）。
- **正式五角色 Audit 連續三輪（`EXPECTED_FRONTEND_SHA=a03aa038 EXPECTED_API_SHA=a03aa038`，`status=VERIFIED`）**：
  - 完整三輪原始輸出已在本機封存於 `.twin/diagnostics/archive_a03aa038/three_round_audit_a03aa038.log`（`12,085 bytes`），並同步保留 R3 獨立報告 `.twin/diagnostics/archive_a03aa038/report_20261224_113041_469103.md`（因 `twin_scout.py` 預設 Metabolism 自動清除舊報告，故前兩輪單檔未留於根目錄，改以 `three_round_audit_a03aa038.log` 完整保存）。
  - R1：`report_20261224_112925_400099.md` — `WORKFLOW_SUCCESS`（5/5：`MANAGER=6`, `ADMIN=6`, `SALES=19`, `MARKETING=5`, `AGENT=188`）
  - R2：`report_20261224_113002_129186.md` — `WORKFLOW_SUCCESS`（5/5）
  - R3：`report_20261224_113041_469103.md` — `WORKFLOW_SUCCESS`（5/5）
- **P0.2 Playwright + 隔離 Supabase + 真實 Backend (`18181`) 實機驗證（`a03aa038`，Exit 0，測資已清理）**：
  - `G12`：`/api/knowledge-items/knowledge-items/{id}` → `404`；`/api/knowledge-items/sources` → `200`。
  - `G10`（Knowledge）：`GET {item}` (`source_id=iso-p02-src-93aa9cb8`) → `PUT` 更新標題 → `page.reload()` → `GET` 與 DB `archon_sources` 回讀一致（`ISO Source Updated 93aa9cb8`）。
  - `G11`（Project Documents）：`POST` 建立 (`doc_id=7af4f03d-83e6-4c06-8003-c382032cdabe`) → 空物件 `PUT {}` 回 `422` → `PUT` 更新回 `200` (`success=true`, `document.id` 一致) → `page.reload()` → DB 回讀一致 → `DELETE` `200` → 再 `GET` `404`。
  - `Task Envelope`：`POST /api/tasks` `200` (`{message, task}`，`task_id=2b20e461-4972-4e5f-8f4f-0d5691928735`) → `PATCH /api/tasks/{id}` `200` → `page.reload()` → DB `archon_tasks.status='doing'`。
  - `RBAC`：`sales` (`alice@archon.com`) `DELETE /api/knowledge-items/{source_id}` → `403`，DB `archon_sources` 寫入前後 **零差異 (`db_diff=0`)**。
  - 隔離 Backend 與本機 Supabase 已停止清理。
- **P0.3 隔離故障恢復回歸（Pi/journal 單元測試，`a03aa038`）**：
  - 命令：`uv run --project python pytest -v python/tests/server/test_harvest_journal.py python/tests/server/test_pi_runner_storage.py`
  - 結果：**`26 passed, 2 warnings in 2.08s`**（Exit 0），涵蓋中斷續跑、合法空頁/異常頁區分、POST 遺失不重送、`os._exit` 未提交回滾、查重故障阻擋、403/429/503 停抓、狀態目錄缺失與執行鎖衝突。（註：`test_pi_runner_storage.py` 為 Linux/Pi runner 單元測試，Mac mini 實機排程驗收獨立記錄。）
- **明確保留的未結案項目**：
  1. **付費多代理模型**（`marketing_chat`）：未授權，獨立保留待驗。
  2. **Mac mini 自動觀察**　待 12/26 台北時間 07:21 第三次排程及對帳，另核對重啟續跑。維持單機排程，不手動補跑。

### 2026-12-25　第二日自動採集

mini 的 LaunchAgent 退出 0，07:21 啟動，07:25:12 完成。兩批各收到 10 筆，寫入 0，未觸發下游。存活檢查 25 筆，關閉 0 筆。

唯讀比對 SQLite `items` 當日已分批的 URL 與 `archon_logs` 來源 `job_board_service_triage`（UTC 12/24 23:21 至 23:26，不含終點）。兩邊各 20 筆，逐 URL 含出現次數完全吻合，20 個唯一 URL，unknown=0。按 stage 分為 layer1_5_hard_filter 13 筆、layer2_llm_judge 4 筆、layer2_dual_track_filter 3 筆。此為階段統計，與下方細項分類分列。

### 2026-12-25　第三日升量設定

依使用者決定，12/26 07:21 起以 mini 私有設定 HARVESTER_MAX_TOTAL_JOBS=50 限制本輪採集量，維持單工、每批 10、逾時 180 秒。升量持續至另行調整。原 trial-a0b23cc0 目錄內僅更新 mac_run_harvester.py，SHA-256 為 ecf180cab23ac8c6510184e01a71f5033c13842592f64772ee31709d3fecd29b，原檔備份在 ~/archon-harvester/runner-before-50-20261225.py。沿用 02a99fdd 的共用載入器，未指定上限時依關鍵字數 × 每頁上限 × 頁數推算（目前 4 × 32 × 3 = 384），故升量期間須保留明確上限。已攔截實機 exec 並驗證載入器讀得 50，未啟動採集。第三日自動結果與重啟續跑仍待驗。

### 2026-12-28　P0.3 自然排程與採集（台北時間）

- mini 07:21:03 開始等待。[Actions 52212668304](https://github.com/info-vin/Archon/actions/runs/52212668304) 排定 07:21，10:52:35 建立，10:52:44 job 開始，10:52:45 Restart 步驟完成。排定到建立相隔 3 小時 31 分 35 秒，建立至 job 開始 9 秒，前段延遲原因仍未知。
- HF 回報啟動於 10:53:14，mini 10:57:31 首次驗證就緒，11:12:35 首次搜尋，間隔 904 秒。11:20:56 結束，SQLite 顯示 3 頁全部完成、無頁錯誤，50 筆全部分批、無隔離，5 批均有回應，零重試、零封鎖。存活檢查 26 筆，關閉 0 筆。
- 下午查詢時主機已重新啟動，當次登入的 LaunchAgent 顯示 runs=0。上午依 launchd.err、SQLite 與 HF 交叉確認。未實測超時截止、斷網中斷恢復，單日不計為三日通過。回執及成本見 [P2.1](Phase_7.3.2_P2_Idempotency_and_Replay.md)。

### 2026-12-27　正式部署與採集保全驗證（P0.3 待驗）

- **前版基準與排程調查**
  - PR `#695` 合併至 `dev/twins`（`58d925c0`），CI run `52042876236` 通過；HF 部署 run `52043509312` 與 Mac mini 24 檔已部署；正式端 `/internal/leads/receipt-status` 與 `/internal/leads/run-audit` 皆回傳 HTTP `200`；12/26 舊 `pending` 批次仍未結案。
  - `2026-12-27` `hf-restart.yml` schedule run `52045553999` 排定台北時間 `07:21`，實測於 `10:38:42` 建立、`10:38:50` 開跑、`10:38:51` restart API（`Perform Action`）成功、`10:38:52` 完成。建立前延遲 3 小時 17 分 42 秒，建立至 job 啟動 8 秒。該 workflow 未驗證 `/health` ready，且現有證據不能宣稱約 3 小時延遲全為 runner 排隊。
  - `hf-pause.yml` 為手動停用狀態，HF 舊實例在當日重啟前可能持續回 `200`。
- **正式版與驗證紀錄**
  - PR #696、#697 已合併，CI `52071614714`、`52072867302` 通過。HF 部署 `52073564542` 後實測 `RUNNING`、`git_sha=ec7a9941`、`ready=true`、`schema_valid=true`。mini 同版 26 檔 SHA-256 一致，15:15 台北時間重新載入 LaunchAgent，狀態為 `waiting`、`runs=0`。
  - HF 切版時舊實例仍可回 200。排程每次探測均要求 `/health.started_at` 含時區且不早於當日 `Perform Action` 完成時間。失去就緒或退回舊實例時重計。mini 實連 GitHub 與 HF，使用模擬時鐘驗證 900 秒，未觸發採集。
  - 15:25 以 `pmset -g sched` 核對每日 17:50 開機或喚醒、12:50 關機。當時仍可 SSH 連線，僅確認設定，實際關機與自動登入續跑待驗。
  - 依使用者明訂規格「mini 等當日 HF 實際就緒後 15 分鐘才採集」，保留單一 `07:21` LaunchAgent（啟動等待，非固定 `07:36`）、`harvester.lock` 互斥、SQLite journal 與人工對帳模式，不改 HF cron 亦不啟用 Pause。
  - 新增 `scripts/harvester_schedule_ssot.py`（純標準庫共用 `hf-restart.yml` cron 解析與 `900s`／`1200s`／`12:50` SSOT，維持 `python -IB` 可執行）與 `scripts/harvester_hf_wait.py`，並接線 `scripts/mac_run_harvester.py`、`scripts/grok_vm_lead_harvester.py` 與 `scripts/harvester_config.py`：僅於排程 `--run` 強制啟用（禁止 `.env` 或排程參數繞過 `900s`、拒收 `NaN`/`inf`），先免憑證查詢公開 repo `info-vin/Archon` 當日 `hf-restart.yml` `schedule` run 之 `Perform Action` 步驟成功（含限速退避、跨 UTC／台北日比對、排除舊／手動／重複 run），再以實際 `/health`（`ready=True` 且 `schema_valid=True`）與 `receipt-status` 協議成功起計滿 `900s`、探測前後與返回前皆以最新 wall clock 嚴格截止、過長未檢查或休眠跳時重計 `900s`、401/403／協議錯立即停止，並嚴守 mini `12:50` 關機前安全界線（絕不睡過關機、超時不發送）；手動對帳模式不受影響。
- **待驗**　12/26 舊批次結案、新版跨日自然採集、12:30 安全截止與三日觀察。

### 2026-12-29　P0.3 採集保全與跨層回歸（台北時間）

**正式觀察**　12/28 既有版本完成 50 筆、5 批，依 `7a734cc9` 原始對帳紀錄。12/29 mini 07:21:07 首次查詢，12:15:00 停止等待，當日 SQLite 0 批。[Actions 52450399209](https://github.com/info-vin/Archon/actions/runs/52450399209) 12:39:49 建立，12:39:57 完成 Restart，HF `4d7ca31a` 12:40:27 啟動。建立前延遲原因未明。12/29 無成功採集，連續三日條件尚未達成。排程若遲於安全窗口仍須停止。mini 電源設定為 12:50 關機、17:50 喚醒，12/26–29 系統紀錄在 13:00 重啟，原因待查。

**範圍與基準**　`git diff --name-status 71776cda 2398c857` 與 `git grep -l -E 'Job104Crawler|wait_for_hf_ready_and_settle|HARVESTER_REQUIRE_HF_RESTART|increment_retry'` 核對 Python、scripts、兩站 UI 與 workflows。採集端共用 Job104Crawler 的新參數為選填，只有具日誌的採集傳入，另驗 enrichment、JobBoard、Marketing API、Telegram。兩站 UI、MCP、Agent 與資料庫契約沒有直接變更。GitHub cron 和 HF 未部署變更。暫時部署的 `4b84de9a` 接受舊實例，隔離比對於 900 秒誤放行，已撤換，該版自然執行 0 次。

| P0.3 案例 | 基準與修正 | 隔離副本撤掉保護後的結果 |
|---|---|---|
| 新實例 | 保留 #696、#697 要求的當日成功 Restart 和 started_at 下限。相同 SHA 換程序也重計 900 秒 | 移除下限，old 失敗。移除程序比對，switch、switch_at_end、revert、late_switch 失敗 |
| 權限與截止 | health 401、403 立即停止。12:30 整不再放行 | 移除拒絕判斷，401 和 403 失敗。截止改回小於，exact 失敗 |
| 持久化與恢復 | 沿用同一截止時間，已送請求照實記錄，停止開新批次、重試、查詳情與存活檢查 | 分別撤除批次守門、詳情回呼、入口傳遞，對應三項恢復或禁止啟動測試均失敗 |

**測試紀錄**　隔離工作樹 `fix/p03-harvest-guard`，使用既有 Python 3.12 環境。首批 11 案在 `71776cda` 失敗 8、通過 3。增加詳情與入口測試後，7 次獨立變異均退出 1 且命中預期案例，復原後 13/13 通過。以下候選版各命令均退出 0。251 項含新增 13 項，另 6 項 enrichment，無跳過。未推送，無遠端 CI 結論。

```bash
git diff --check 71776cda 2398c857
ruff check $(git diff --name-only 71776cda 2398c857)
cd python
uv run --offline --no-sync mypy src/server/services/crawling/clients/job104_client.py
uv run --offline --no-sync pytest -q --tb=short tests/server/test_{harvest*,pi_runner*,lead_receipt*,lead_replay*,phase_7_2*,phase_7_3_2*,p2_*,phase_5_23_leads_ingest}.py tests/server/services/test_job_board_service.py tests/server/api_routes/test_marketing_jobs_api.py tests/services/test_telegram_lead_closed_loop.py
uv run --offline --no-sync pytest -q tests/server/services/test_enrichment_service.py --tb=short
```

**mini 實機隔離演練**　以 `env/bin/python -IB` 在臨時 SQLite 分三程序執行。首程序持久化一筆並記錄未完成頁 ConnectError 後退出 23。第二程序只續取餘下兩筆，MockTransport 第一批成功、第二批丟失回應，退出 24。第三程序以 inspect_journal 核對 3 個唯一項，已回應、未知、未送各 1，未完成頁 0，兩批僅一個回應，重啟拒絕重送，退出 0。此為程序中斷演練，未對正式主機斷電或中斷正式網路。

**部署與邊界**　15:44 備份 `pre-2398c857-20261229-154452.plist` 後換版。用 `shasum -a 256 -c`、`plutil -lint`、`launchctl print`、`PRAGMA quick_check` 驗證 26 檔一致、07:21 唯一排程 waiting、runs=0、SQLite ok。實連 GitHub 和 HF 健康、Schema、協議，使用模擬時鐘通過 900 秒。未手動採集或寫入業務資料。12/30 至 1/1 安排唯讀觀察，實際結果待記錄。

**12/26 舊批次**　用 SQLite mode=ro、HF run-audit 與 Supabase 唯讀查詢比對 `254a8a3f-26ca-489f-bcca-0b82536546ef`。10 個不同 URL，逐一查 leads 均 0 筆，07:21–07:30 triage 日誌 9 筆，按原 payload 順序第 2 筆無對應日誌。該批 lead_receipt_items 與按 run_id、batch_id 可關聯的 token_usage 各 0 筆，無法據此認定零成本。回執 pending、response NULL、replay_blocked=1，整輪有 1 筆保存、1 次下游。禁止補造終態或重送，待取得原始逐筆與用量證據後依 P2.1 核對。

### 2026-12-31 實測觀察與 384 放量時間窗口核對

- **Mac mini 第 2 日觀察（`trial-c100b8bf`，`HARVESTER_MAX_TOTAL_JOBS=50`）**：`local.archon.harvester` 上次退出碼 `0`；`07:21:05` `workflow_dispatch`（`mini-2026-12-31-f79d586f`）成功。`07:37–07:42:24` 採集 `50` 筆、`07:43:16–07:46:07` 完成 5 批 ingest（`48` 筆 triage、`received=50`、`saved=2`）、`07:46:16` `downstream_triggered=True`、`07:47:29` liveness（`checked=27, closed=1, archived=1`）完成，狀態 `success`。
- **排程延遲對照**：同日 `hf-restart.yml` `schedule` run `52895932356` 排定 `07:21`，實際 `11:43:32` 才建立（延遲 4 小時 22 分）；確認 `07:21` 主動 `workflow_dispatch` 是準點起跑關鍵。
- **時間窗口對帳（Supabase `archon_logs` 唯讀全量分頁）**：
  - Docker 時代 `12/01–12/17` 共 `6,336` 筆（`job_board_service` / `crawl` 來源 `WAF/403/429` = `0`）；單段 `296–420` 筆耗時 `42.4–77.0` 分（均速 `8.6–12.0` 秒/筆；`12/04` 404 筆 `72.9m`、`12/09` 360 筆 `52.9m`、`12/14` 385 筆 `77.0m` / 420 筆 `65.4m`、`12/17` 363 筆 `53.5m`）。
  - 近期大批量：`12/23` 291 筆 `56.0` 分（另 `11:13:38` 出現 1 次 `HTTP 403`）；`12/24` 524 筆 `75.3` 分。
  - mini 可用淨空檔 `07:36–12:30`（`4 小時 54 分`，嚴守 `12:50` 關機前 `1200s` 緩衝）足以容納 `384` 筆（連同 15 分就緒等待預估約 `1h10m–1h40m`），時間非瓶頸。
- **放量提醒（待 `2026-01-01` 完成第 3 日觀察後）**：移除 mini `/Users/vin/archon-harvester/.env` 的 `HARVESTER_MAX_TOTAL_JOBS=50` 才會退回動態上限 `4 × 32 × 3 = 384`（不會自動升量）；放量後首 1–2 日重點檢查 `launchd.err` 是否觸發 `403 / 429` 與實際完工時間。

### 2026-12-31 `weekly-tech-debt-audit.yml` 修復、Mac mini 觸發與 `scripts/` 治理規劃（僅記錄，暫不搬檔）

- **每週門禁修復與 Mac mini 主觸發**：
  - `6dc468b0`：`Makefile` 補登 `make seed-reigns`（`scripts/seed_reigns_cards.py` 為 `game_reigns_cards` 唯一 15 張牌 SSOT seed，不可刪除），並將無程式碼／YAML 引用的 `scripts/cookie_injector.py` 歸檔至 `scripts/archive/`。`workflow_dispatch` Run `52941865825` 已實測 `success`（`1m19s`）。
  - 既有 `schedule`（週日 `09:00 UTC+8`）實測延遲 `4h46m–7h37m` 且 `12/13` 漏跑，保留作備援；新增 Mac mini 獨立 LaunchAgent `local.archon.weekly-audit-dispatch`（每週日 `09:00`，執行 `scripts/mac_dispatch_weekly_audit.py`，複用 `.env` 既有 `GITHUB_DISPATCH_TOKEN`）。實測 `HTTP 204`（`17:49:39 CST`）並確認建立 Run `52942702419`（`09:49:40Z`）。下次自然觸發窗口：`2027-01-03 09:00`。
- **`scripts/` 現況盤點（43 檔，不含 `archive/`／`baselines/`／`twin_scenarios/`／`__init__.py`）**：
  - **104 Harvester / Journal / Receipt 群組佔 22 檔（>50%）**，主因是 `50dc4b6b` 依 400 行單檔門禁拆責所致，而非無用垃圾檔。
  - **僅 4 檔目前零 `Makefile`/CI/src/scripts 引用**（皆未滿 14 天，再過 6–9 天會觸發門禁）：`extract_git_evidence.py`（唯一待確認能否封存，`tests=0`）、`rpi_run_harvester.sh`（Pi 回切備援）、`reconcile_lead_run.py`（人工對帳 CLI）、`verify_lead_receipts.py`（回執驗證 CLI）。後三者需補登 `Makefile` 或文件。
- **後續管理規劃（依 Python monorepo 最佳實務按領域分目錄，暫不動代碼）**：
  1. **零風險先做**：新增 `scripts/README.md` 索引表，列明每個腳本所屬領域、入口與觸發方式，不改任何路徑。
  2. **待 P0.3 三日觀察結案後再評估搬移**（目標子目錄）：
     - `scripts/harvester/`（22 檔：104 採集、journal、receipts、reconcile、Mac mini/Pi 入口）
     - `scripts/audit/`（`phase_audit.py`、`audit_static_rules.py`、`backend_type_health.py`、`backend_coverage_report.py`、`tia_tests.py`、`preflight_*.py`、`web_health_check.py`、`mac_dispatch_weekly_audit.py`、`extract_git_evidence.py`）
     - `scripts/twin/`（`twin_scout.py`、`simulator_runner.py`、`vision_judge.py`、`isolation_guard.py`）
     - `scripts/db/`（`init_db.py`、`seed_knowledge.py`、`seed_reigns_cards.py`）
     - `scripts/ops/`（`deploy_to_hf.sh`、`probe_daily_pipeline.py`、`generate_gemini_intro.py`、`process_marketing_video.py`）
  3. **搬移前必解相依**：同步更新 `script_audit_helper.py`（現行僅 `iterdir()` 掃根目錄，未遞迴）、`Makefile`、`.github/workflows/*.yml`、`Dockerfile.server`、`python/tests/` 與 Mac mini release 部署路徑。

### 2027-01-01 第 3 日觀察通過與放量至 `384` 紀錄

- **連續三日觀察達成（`12/30`、`12/31`、`01/01` 均 `finished=1`、`failed_count=0`、`isolated_count=0`）**：
  - `local.archon.harvester`：`state=waiting`、`runs=2`、`last exit code=0`。
  - `07:21:08`：Mac mini `workflow_dispatch`（`mini-2027-01-01-3f1f302e` / Run `53054676957`）準點觸發 `success`；`07:21:50` HF Space（`git_sha=af2f8c4b`）重啟就緒。
  - `07:37:36` 滿 15 分就緒後開抓（pre-skip `5+7+2=14` 筆既有 URL）→ `07:42:23` 採集 `50` 筆 → `07:43:13–07:45:21` 完成 5 批 ingest（`HTTP 200`、`received=50`、`saved=2`）→ `07:45:27` `downstream_triggered=True` → `07:46:38` liveness（`checked=28, closed=0, archived=0`）完成，`status=success`。
  - SQLite `batches`：`ingest` ×5（`completed`, `replay_blocked=0`）、`trigger-downstream` ×1（`completed`, `replay_blocked=1`）；歷史 `2026-12-26` `isolated_pending` ×1 維持不動。
  - Supabase `archon_logs`（`58` 筆、`ERROR/ALERT/CRITICAL=0`）：`job_board_service_triage` `48` 筆；`clockwork-scheduler` 確認 **Alice** `processed 2 leads`（`07:47:10`）、**Bob** `Task 147f4530-bb5b-43f8-a36c-4dbcc0f5affb created`（`07:45:38`）；`agent_action` `6` 筆。
- **已執行放量（`50` → 動態上限 `384`，未手跑採集）**：
  - 備份 Mac mini `/Users/vin/archon-harvester/.env` 至 `/Users/vin/archon-harvester/backups/env-before-384-20270101`（`0600`、`450B`）。
  - 移除 `HARVESTER_MAX_TOTAL_JOBS=50`（保留 `0600`、`422B`；`CRAWLER_104_AREA_CODES` 與 `HARVESTER_AUTO_REPLAY=true` 不變）。
  - 實機載入器驗證（`trial-c100b8bf`，未觸發採集）：`keywords_count=4 limit=32 max_pages=3 max_total=384`。
- **下一步自然觀察（未驗邊界）**：
  1. **`2027-01-02 07:21`**：首次以 `384` 上限自然觸發，重點核對 `launchd.err` 實際完工時間、是否觸發 `403 / 429`、ingest/downstream 與 Supabase `archon_logs`。
  2. **`2027-01-03 09:00`（週日）**：`local.archon.weekly-audit-dispatch` 首次自然觸發。

### Mac mini 邊緣哨兵與應用實作計畫（已規劃、未開發、未驗證）

- **啟動前置門檻（未達標前不動手）**：須先完成 `2027-01-02`（首次 `384` 自然採集）與 `2027-01-03`（週日審計首次自然觸發）兩項自然觀察。
- **硬體與系統基準（2027-01-01 實測）**：`Intel Core i7-3615QM`（4C/8T、無 AVX2）、`macOS 10.15.8 (Catalina)`、`16 GiB RAM`（空閒 `~8.5 GiB`）、剩餘磁碟 `113 GiB`；排除不支援 Catalina 之框架（Ollama / OpenClaw / OpenCode / Node 20+）與本機大模型推論（Archon 近 7 天雲端總費僅 `$0.1539`，本機推論 ROI 為負）。
- **階段 1（優先實作）：獨立外部健康哨兵（每日 `09:30`，平時 `0 Token`）**
  1. **不造輪子（既有模組複用）**：直接複用 `scripts/harvest_journal_inspect.py::inspect_journal()`（SQLite `mode=ro` 狀態檢查）、`scripts/mac_dispatch_weekly_audit.py` 的 `0o077` 私有 `.env` 載入規範與 HF `/health` 契約；僅於異常成立時才呼叫雲端模型做根因摘要並推 Telegram（未安裝前不假設 `pydantic-ai-slim` 在 Catalina 無相依問題，須先於獨立 venv 實測）。
  2. **不硬編碼**：HF URL（`ARCHON_API_URL`）、Telegram 憑證、SQLite/log 路徑、異常摘要模型（走環境變數或 `model_ssot.py`）全數外部化至獨立 `0600` `.env`，嚴禁寫死模型字串或 Token。
  3. **不改 A 漏 B（隔離與門禁對齊）**：
     - 部署於獨立目錄 `/Users/vin/archon-mini-agents/`（獨立 conda `env/` 與 `logs/`），**嚴禁寫入或共用 `/Users/vin/archon-harvester/env`**。
     - 獨立 LaunchAgent `local.archon.mini-sentinel`（每日 `09:30` 觸發退出、閒置 `0 MiB` RAM），避開 `07:21–09:00` 採集與 `12:50` 電源關機線。
     - 新增腳本時**同步登記**至 `Makefile` 或 `.github/workflows/*.yml`（避免 14 天後觸發 `weekly-tech-debt-audit.yml` 紅燈）。
  4. **驗收條件（零虛假驗證）**：
     - 隔離測試：正常日（`failed=0, isolated=0`, HF `ready=true`, 無 `403/429`）→ 退出碼 `0`、**0 LLM 呼叫、0 Telegram 訊息**。
     - 反例測試：注入假 `failed_count=1`、假 `403` log 與假 HF `503`（於暫存副本，不動正式 SQLite）→ 精準觸發告警且不洩漏密鑰。
     - 實機驗證：獨立 venv 實跑 `import` 與單次真 API 呼叫；`plutil -lint`、`launchctl print`（`state=waiting`）；確認 `local.archon.harvester` 檔案與 env 零變動。
- **階段 2（數據達標才評估，現不啟動）**：
  - **住宅 IP 台灣企業官網核對**：須先統計 `384` 放量一週後，HF 端 `qualified` 名單查官網之實際失敗率；**失敗率 `< 10%` 則停做**，不預先造管線。
  - **第二個台灣本土資料源採集**：須待 104 `384` 放量連續穩定後另案立項，複用現有 `harvest_journal` 與回執防重協議。

## 104 交接與回切

以下是初次交接及回切程序。現有 mini 已接手，日常觀察不重做切換。

2026-12-23 使用者同意建置獨立爬蟲環境。原有的唯讀盤點限制仍適用於原有私人資料。以下僅涵蓋 104 名單採集及職缺存活檢查。切換後以 mini 取代原先的 Pi 執行端，HF 繼續負責查重、寫入、下游排程與模型。Pi 停跑，保留人工回切能力。先按同一批量比較採集、HF ingest 和下游耗時，換機無法消除 HF 延遲或模型限流。

1. 在 Late 2012 Intel mini 上先確認可用磁碟、備份、網路、睡眠及斷電重啟行為。先用無正式憑證的環境驗證 Python 3.12、curl_cffi、TLS 和 SQLite。若 Catalina 上依賴或系統維護有問題，優先評估獨立外接 SSD 開機的受維護 x86_64 Linux，保留原系統與私人資料。需確認能接受切換開機系統。若必須維持 macOS，另做 launchd 入口，驗證掛載卷識別、可寫性及 Python fcntl 排他鎖。現有 runner 依賴 Linux 的 findmnt、flock 和獨立 ext4，不能直接照搬。
2. 沿用 scripts/grok_vm_lead_harvester.py 和 scripts/harvest_journal.py。以專用帳戶執行固定 SHA 的乾淨版本，憑證放在 repo 外。正式入口強制驗證 HARVESTER_STATE_DIR，缺卷、錯卷、無法寫入或鎖被占用時禁止啟動第二份採集。SQLite 放本機持久卷。先用錄製的測試資料驗證重啟、查重故障及 POST 遺失回應，再錯開 Pi 做小量 --dry-run。此旗標跳過遠端查重及日誌資料庫，不能證明寫入安全。
3. 先部署查重失敗回 503 的 API，確認 /health 就緒。停 Pi cron，等舊程序退出，核對最後一批 URL、回執和下游執行結果。有未結案狀態就先對帳，禁止以空白 SQLite 重跑同一天。若已有同版日誌，停寫後用 SQLite 備份並驗證完整性，只交給一台機器。兩台的本機鎖無法互斥。
4. 下一個台北日才啟用 mini 唯一排程。由 .github/workflows/hf-restart.yml 換算時間（目前台北 07:21），依上方 12/27 排程條件檢查新實例與回執，連續就緒滿 15 分鐘才放行。單工、每批 10、前兩日每日上限 20、第三日起上限 50、寫入逾時 180 秒。連續三日依下列規則對帳，另驗證重啟後能續跑。遇到 429、查重失敗、未明 POST 或重複下游就停止升量。P2.1 回執完成前禁止自動重送未明寫入。
5. 回切時先停 mini 並確認程序退出，核對或移交最新日誌及未明批次，再恢復 Pi 的已驗證版本及唯一排程。無法確認 mini 是否仍在執行時先告警，保持停跑。

每輪核對 run_id、版本、頁進度、抓取、收到、寫入、拒絕、失敗原因、HTTP 狀態、耗時與下游處理。查重失敗不得當成空集合。確認沒有重複 URL、漏報或新增 SalesBot 429，已儲存批次有對應下游結果。未明寫入保留待查。重啟後比對待處理、在途、已完成、明確失敗與唯一項總數。

2026-12-24 中午唯讀檢查顯示 mini 的 GUI LaunchAgent 需 vin 登入。電源排程為每天 17:50 開機或喚醒、07:50 關機。當日 07:50 後仍在線，尚未證明自動關機或冷開機後能續跑。切換電源時段前須避免中斷採集。

### 2026-12-24 `saved=0` 40 筆逐筆對帳（Supabase `archon_logs` `job_board_service_triage`）

| 日期 / 來源 | `received` | `saved` | `logged` | `unknown` | `company_too_small` | `dual_track_filter` | `ic_executor` | `excluded_industry` | `salary_below_cap` | `layer1_similarity` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-12-23 手動（`02:38–02:45Z`） | 20 | 0 | 20 | 0 | 10 | 4 | 2 | 2 | 1 | 1 |
| 2026-12-24 自動（`23:21–23:26Z`） | 20 | 0 | 20 | 0 | 8 | 5 | 4 | 1 | 1 | 1 |
| **合計** | **40** | **0** | **40** | **0** | **18** | **9** | **6** | **3** | **2** | **2** |

兩輪皆 0 `ERROR` / 0 `WARNING`，無未明遺失；`saved=0` 全數為既定 Layer 1 / 1.5 / 2 業務規則正常淘汰。

## 4. Mac mini 大量重複檔盤點（唯讀）

2026-12-22 第一階段完成。M5 私人目錄 ~/Archon-private/scan-20261222/ 保存 combined.py、combined.json 及首輪 Downloads.json。掛載為可寫 SMB，操作只讀，不走 AppleSSD 別名。以 Python 3.12 執行 combined.py，三目錄共 549 個一般檔、1,823,298,834 bytes，排除 57 項、0 錯誤。Desktop、Documents 各只有兩個隱藏項，無新增跨目錄群組。26 組 52 份，邏輯重複 49,702,816 bytes，8 組擴充屬性不同。Top 20 由群組摘要連回檔案清單，全部待審。第二輪重查 52 個不同卷內 ID、單連結、大小及時間，26 組 cmp 均相同；同大小異內容及缺檔反例分別退出 1、2。只確認資料內容，不推算可回收容量，不刪檔。

2026-12-21 Finder 已掛載三個 SMB 共享。AppleSSD、vin 均回報 180 GiB、已用 138 GiB、可用 42 GiB，兩入口的 Desktop、Documents、Downloads 目錄 ID 及修改時間吻合；只走 vin 一份。a 回報 53 GiB、已用 153 MiB，頂層只見隱藏系統項目。此為卷容量，並非個人檔案總量。第一階段只盤點選定使用者資料夾，排除系統、隱藏項、套件、VM 及同步中雲端根目錄。私人清單在 M5 專案外，不放入版本庫。

2026-12-21 17:21 使用者提供的 DualMac 截圖顯示 Mac mini (Late 2012)、macOS Catalina、2.3 GHz 四核心 Intel Core i7、16 GB 1600 MHz DDR3。啟動卷名為 AppleSSD，名稱不足以確認實體磁碟類型、數量或容量。截圖證實當時能看到桌面，未提供 SSH 或檔案共享位置。先從現有桌面讀取主機名稱、帳號短名、網路位址及掛載卷，再選定要比較的資料夾。

2026-12-21 約 17:16 台北時間，M5 的 /Volumes 未見 mini 共享卷，現有 SSH 設定未找到可辨識的 mini 別名。Bonjour 短時觀察未見 SMB、SSH、AFP 或螢幕共享公告，Mac-mini.local 與 Macmini.local 均無解析結果。無法據此判定關機。尚無 mini 磁碟、檔案量或可回收容量讀數。需要實際本機主機名稱或 IP、既有連線方式和指定根目錄。保持現行 macOS，不啟用分享、不裝套件、不寫索引到 mini、不更動或刪除來源。

1. 取得連線後先列機型、OS、RAM、磁碟格式、卷容量、已用與可用量。先選一個使用者資料夾。跳過系統、資源庫、Time Machine、照片圖庫、套件、Git 物件庫、雲端未下載項及符號連結，不跨卷。所有錯誤和排除數要入報告。
2. 以既有 SSH 在原機串流讀取或經現有唯讀掛載由 M5 處理。清單和續跑索引只放 M5 專案外。按卷、檔案 ID 合併硬連結；共享協定不提供可靠 ID 時列為待查。先依邏輯大小分組，只有同大小多檔才讀首尾樣本，再對候選逐檔串流 SHA-256，最後逐位元組比較。單一讀取工作起步，避免旋轉碟大量隨機尋道。檔名相同不代表內容一樣。
3. 比對前後重查大小、ID 與修改時間，過程變動、權限不足、讀取失敗列待查。分開標記資源分支、擴充屬性與標籤差異。相似照片、轉檔與不同版本不列完全相同。APFS clone、稀疏檔與快照可能共享區塊，報告只列邏輯重複量，不保證實際釋放空間。
4. 交付欄位為群組 ID、每份路徑、大小、校驗狀態、日期、保留理由、差異、例外。先列最大 20 組供選擇保留根目錄。原件、唯一備份和關聯檔優先保留；無明確保留規則一律待審。清理是獨立階段，待使用者確認清單後才可動檔。
