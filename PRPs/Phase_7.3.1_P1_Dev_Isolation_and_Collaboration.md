# Phase 7.3.1　P1 開發隔離與雙 Agent 協作

**狀態（2027-01-02）**　**已結案**（P1.1 開發隔離、P1.2 雙 Agent 協作效率均已完成並驗收）。

[返回 Phase 7.3 索引](Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) · [歷史紀錄](archive/Phase_7.3_History_20261224.md)

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [x] P1.1 開發隔離 | 先配置正式環境，再改 lifespan、Compose、Makefile | dev-core 僅 API、MCP，重載兩次無背景消費 | 隔離環境模擬正式模式啟動一次排程及 Worker；停用時 trigger-downstream 保留既有 503 |
| [x] P1.2 協作效率 | 沿用 Git、專案 Skills、agy 對話及既有測試 | 減少重複讀取與重開對話，Gemini 實作、Codex 獨立驗收 | 保留變更影響面與反例，不能靠少測、漏報或新增協作框架降低用量 |

## 2026-12-24 實作基準

2026-12-17 12:00 至 12-24 12:00（台北時間），dev/twins 的 114 筆提交包含隔離測試環境、採集日誌與 PR 門禁。其中 14 筆涉及原 Phase 7.3 PRP。以 662b5f24 的工作樹核對後，P1 仍有下列缺口。

| 已有行為 | 尚待驗收 |
|---|---|
| ce3f26de 保留外部環境變數優先權，bd3774ef 納入 Supabase 本機設定 | 啟動前核對隔離 DB、Auth、通知與佇列目的地，禁止測試消費正式工作 |
| lifespan.py 仍啟動 Scheduler 與 Worker，internal_leads_api.py 已有停用時 503 | 讓同一設定控制兩者，覆蓋關閉、開啟、重載、部分初始化失敗與清理 |
| make dev 會起 Agents 與前端，Compose 已有 backend profile | 增加最小入口，檢查非預設 MCP 埠與僅本機綁定 |
| 已有 Git、專案 Skills、agy 對話及回歸門禁 | 用實際 PRP 工作比較交接開銷、返工及驗收品質 |

**先後順序**　先在隔離環境驗證開關兩種模式。確認 HF 已明設開啟，再發布會改變預設行為的版本。正式部署後確認只有一份排程與 Worker。

## P1.1　隔離本機與正式排程

- python/src/server/config/config.py 加入嚴格布林 ARCHON_BACKGROUND_ENABLED。先在 HF 明設 true，Compose 開發預設 false。python/src/server/core/lifespan.py 同時控制 SchedulerService 和 worker_service 啟停，只清理成功初始化的元件。排程停用時 internal_leads_api.py 的 trigger-downstream 明確回 503。正式 HF 維持單副本、單 Uvicorn worker。python/start_all.sh 的 START_MCP、START_AGENTS 需依實際呼叫者核對後決定。
- docker-compose.yml 將 MCP 健康檢查的固定 8051 改讀容器 ARCHON_MCP_PORT，三個後端主機連接埠預設綁 127.0.0.1。Makefile 加 dev-core 只起 backend。原 make dev 同時啟動 agents 和前端。先確認開發 .env 全部指向隔離的 Supabase 和測試通知目的地，server 直接載入 .env，單改 ARCHON_ENV 無法隔離 DB。固定 container_name 與埠號限制同機同時啟動多份 checkout。
- 驗收要求本機熱載入兩次無排程補跑、無正式佇列消費。整合測試才用隔離 DB 開啟背景工作。正式切換失敗就停本機堆疊並回退該 PR。

以下為規劃中的驗收步驟。隔離開關尚未完成前，不可假設 backend profile 會關閉背景消費。在 repo 根目錄執行，已有舊容器先看 ps，啟動 backend 不會自動停掉先前啟動的其他 profile。

```bash
git switch -c feat/dev-core-isolation
docker compose --profile backend config --services
docker compose ps
docker compose --profile backend up -d --build archon-server
docker stats --no-stream archon-server archon-mcp
curl -fsS http://127.0.0.1:8181/health
```

以上 curl 使用預設埠。server 依賴 healthy MCP，兩者都掛載 python/src。API 由 uvicorn --reload 處理，MCP 變更後執行 docker compose restart archon-mcp。改依賴或 Dockerfile 才重新 build，改環境變數用 up -d 重建容器。需要 Agents 時將開發 .env 設 AGENTS_ENABLED=true 並執行 docker compose --profile backend --profile agents up -d --build。結束後停 archon-agents，恢復 false 並重新套用 backend。需要管理 UI 時另開終端執行 pnpm --dir archon-ui-main run dev。

## P1.2　用實際 PRP 工作驗證協作效率

沿用 [主索引第 2 節](Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) 的驗收規則。選下一個確有需求的工作項與 P1.1 比較，不為收集數字重做已完成的工作。

| 驗收項 | 執行方式 | 驗收證據 |
|---|---|---|
| 減少重複載入 | 首輪核對 Git 狀態、相關路徑的提交紀錄、既有實作、測試與適用 Skills。後續只補讀有變動或新發現的依賴。 | 按對話記錄重讀同一版本、同一範圍的 PRP 與 Skill 次數，說明必要的重讀。 |
| 小修沿用對話 | 同一工作項的修補用 agy 的 `--conversation` 延續。需要隔離、不相容的上下文或對話失效時再新開並記原因。 | 比對對話 ID、回合及用量。每次重開均有明確理由，舊對話的累計值只取末值或差額。 |
| 分工與獨立驗收 | Gemini 改程式並自測，Codex 核對實際差異、呼叫端與反例。權限受限時註明由誰代跑。 | 對照候選 SHA、命令、退出碼、測試數及未驗範圍。工具被拒、空輸出或無預期差異時，即使 CLI 回報成功也不得結案。 |
| 只傳必要差異 | 首輪傳工作項、版本、受影響路徑及驗收條件。返工只傳失敗命令、預期、實際與必要差異。 | 核對返工訊息是否重貼整份 PRP、Skills 或完整日誌，記錄返工次數與漏改的消費端。 |
| 沿用既有工具 | 依變更範圍選現有 Git、Skills、Makefile、測試及 CI。 | 審查 diff，確認未引入平行派工框架、重複規則或第二份進度表。 |

**判定方式**　比較相近任務的重複讀取、可避免的新對話、返工與每輪用量。記錄快取與缺失資料，分開列出兩個 Agent 的統計。核對必要測項、變異結果及跳過原因。若案例範圍或用量口徑不同，只列觀察結果，不宣稱節省比例。

## 驗收紀錄

### P1.1　2026-12-24 隔離候選版

基準 `662b5f24`。Gemini Hydrogen Low 修改，Codex 驗收。六檔提交於 `feat/dev-core-isolation` 的 `e2710b09`。本紀錄對應 `git diff 662b5f24 e2710b09 | shasum -a 256` 的 `cfa035dc045190c899c8b4a961f654901e78b2744104534b85767f88080b5d55`。

| 檢查 | 結果與邊界 |
|---|---|
| Compose 與 Make | 基準指定 9051 仍探測 8051。候選版兩個埠各以臨時 TCP 監聽驗證健康檢查確實接通。展開 backend 僅有 API 和 MCP，三服務對外埠均綁 loopback。僅執行 make dry-run，未替換運行中容器。 |
| 生命週期 | 臨時 Uvicorn 使用真實 config、lifespan 及替身外部服務。分開重跑後，關閉模式初始啟動加兩次熱重載共三個 PID，Scheduler 與 Worker 啟動均為零。開啟模式各啟停一次。未連真實佇列。 |
| 反例與復原 | 隔離撤回動態埠，9051 測試失敗。撤回背景開關，關閉測試抓到兩次 start。恢復後停用 dotenv，測試自行提供 Compose 必要的假匿名鍵。 |
| 本機回歸 | 在 python 目錄執行 `PYTHON_DOTENV_DISABLED=1 python -m pytest -q tests/test_port_configuration.py tests/server/core/test_health_and_lifespan.py tests/server/test_phase_5_23_leads_ingest.py tests/server/test_harvest_journal.py tests/server/test_pi_runner_storage.py`，89 passed、3 warnings。Ruff、Mypy 317 檔、跨容器預檢和 diff --check 通過。 |
| 離線稽核 | 工作樹的 .git 為檔案，phase_audit.py 根目錄檢查退出 1。同一六檔差異在完整 clone 執行 `python scripts/phase_audit.py --offline` 退出 0，仍報 14 日修復比例 57/151。 |

### P1.1　2026-12-25 容器整合與 PR #689

- 本機舊版 archon-server 已確認連到雲端 Supabase，且啟動了 Scheduler、Worker。依使用者指示停止這個容器，原有 MCP 與 Agents 保留。不得用舊版直接重啟。
- 使用 `e2710b09` 的 Compose 與唯讀原始碼、已快取的 API/MCP 映像、本機 Supabase Auth、DB 和隔離 Docker 網路。替換容器名稱、連接埠與掛載，移除 Docker socket，禁止外網。未使用正式 .env。這次沒有重建映像或直接執行 make dev-core。
- 關閉模式下 MCP 9051 健康。API 18181 首次啟動與兩次 WatchFiles 重載（PID 8、91、131）共三次 ready、schema_valid 均為 true。Scheduler、Worker 啟動各 0 次，帶測試授權的 POST /internal/leads/trigger-downstream 三次均回 503。每次比對 archon_tasks 的列數與全表內容摘要均相同。
- 開啟前確認無 dispatched、doing 任務。只重建測試 API 容器，設 `ARCHON_BACKGROUND_ENABLED=true`，就緒後及一次 Worker 輪詢後，Scheduler、Worker 啟動各 1 次，任務表未變。已清理本次測試容器與隔離網路，停止本機 Supabase 並保留資料卷。外網封鎖期間模型下載失敗，未驗證外部模型服務。
- [首輪 CI](https://github.com/info-vin/Archon/actions/runs/51699855029) 兩個前端通過。Backend 1430 通過、2 失敗、11 跳過、4 xfailed。兩個 Compose 案例均退出 1，舊測試未顯示 stderr，不能確定原始原因。修正 `c1d33c47` 僅改測試，隔離 Compose 專案與環境，保留輸出診斷。Ruff、89 項本機回歸通過。

- [修正後的 CI](https://github.com/info-vin/Archon/actions/runs/51701168886) 三個工作均成功。兩個埠案例均為 PASSED，Backend 共 1,432 passed、11 skipped、4 xfailed、85 warnings。未因修復新增跳過。前端工作有 Node.js 20 棄用警告。
- **正式驗收通過**　12/25 09:29 本機唯讀 HF Token 寫入回 403。使用者設定後已由 API 回讀確認 ARCHON_BACKGROUND_ENABLED=true。[PR #689](https://github.com/info-vin/Archon/pull/689) 合併為 9687d9c0，[部署成功](https://github.com/info-vin/Archon/actions/runs/51707812798)，Restart HTTP 200。待 /health 從 a03aa038 切換至 9687d9c0，確認 ready 與 schema_valid 均為 true。HF 執行日誌中 Scheduler 啟動與 Worker Service started 各一次，略過背景服務訊息零次。本機舊 archon-server 為 exited。
- **獨立監控缺口**　#687 仍有衝突，且其 ui_health_check 在 HF 跳過，本機預設停用 Scheduler。12/25 10:12 查 GitHub Web UI Health Check 最近七日成功排程 28 次，最長間隔 10 小時 2 分 58 秒。不得為此重啟連正式資料庫的本機 Worker。

### P1.2　協作驗收

**2026-12-24 基準**　P1.1 的 Gemini CLI 五次呼叫分屬兩個對話。對話 `0430bc17` 四輪末值為 130,143 tokens，對話 `668fab46` 為單行測試修正另開一輪，用量 42,558 tokens。兩個末值合計 172,701，未加總中間快照。首輪命令權限被拒，後續 Gemini 編輯，Codex 代跑測試並獨立複查。驗收結果見上方 P1.1。

### P1.2　2026-12-25 修復 PR #689 的 Compose 測試

| 項目 | 實測 |
|---|---|
| 背景載入 | Codex 先核對路徑歷史、既有規則及測試。Gemini 工具紀錄只讀取一次 test_port_configuration.py，沒有主動重讀 PRP 或 Skills。無法從此推斷 CLI 自動載入量。 |
| 沿用對話 | Gemini Hydrogen Low 沿用 `668fab46` 第 2、3 輪，新增 0 個對話。累計 total_tokens 42,558 → 68,623 → 78,858，兩輪增量 26,065 與 10,235，合計 36,300。cache_read_tokens 增量 72,561，分列不加總。 |
| 分工 | Gemini 只編輯一個測試檔，Codex 執行驗收。隔離撤回 MCP 動態埠、Agents loopback、背景預設關閉，三次均觸發預期斷言。復原後 15 個埠配置測試全過。 |
| 交接 | 只傳失敗摘要、範圍與必要條件。首輪沿用了昨日失效的暫存路徑，工具拒絕且沒有修改，CLI SUCCESS 未採計。補上新工作區的絕對路徑後成功。返工一次。以後更換工作區時首輪就附新根目錄。 |
| 工具 | 沿用 Git、agy、pytest、Compose 和 PR CI。比對 e2710b09 至 c1d33c47，只有既有測試檔變更。 |

五項流程驗收通過。本次與前一日的單行修改範圍不同，且缺 Codex 同期用量。只報 Gemini 觀測值，不據此宣稱整體節省比例。
