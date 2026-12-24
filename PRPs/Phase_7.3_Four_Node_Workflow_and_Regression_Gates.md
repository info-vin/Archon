# Phase 7.3　Archon 四機工作流與跨層回歸驗收 PRP

**狀態**　2026-12-24 結案狀態（`dev/twins @ a03aa038`）。**P0.1（免費範圍）、P0.2、P0.4 已結案勾選**；真實付費多代理模型維持未授權待驗。P0.3 已完成 `12/23`–`12/24` 40 筆 `saved=0` 對帳（`unknown=0`）與 26 項隔離故障恢復測試，僅待 `2026-12-25`、`2026-12-26` Mac mini `07:21 CST` 自動排程觀察通過後勾選（Pi 4 維持停用）。
**日期**　2026-12-21　**基準**　dev/twins @ 02a99fdd
**前置**　[Phase 7.2](Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md) 的三日觀察仍獨立待驗。下列代碼為工作項目，並非已建立的 GitHub PR。

## 1. 實作順序與結案條件

按表列順序拆成可單獨審查的變更。P0.4 只做資料盤點，可並行。每項勾選前要有第 2 節的證據。優先級和執行順序分開，P2 必須先有 P1 的隔離環境及 P0.3 的本地持久資料。

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [x] P0.1 驗收判定 | scripts/twin_scout.py 的角色結果、彙總、診斷與 CLI 出口；Makefile 對應入口 | 必要角色齊全且全部明確成功才回 0。缺資料、錯誤和未執行須可區分並阻擋通過 | 分別跑 audit、scenario、smoke；單角色逾時、空報告、預期 3 卻顯示 13 均不得誤放。合法 0、空態及預期拒絕仍能通過 |
| [x] P0.2 跨層契約 | 擴充 test_phase_7_1_route_parity.py、test_phase_6_11_contracts.py 和 dev-twins-pr-checks.yml。沿用 OpenAPI 與既有 RBAC 來源 | 同一記錄從 UI 動作到 HTTP method、schema、權限、Service、隔離 DB 回讀，再刷新 UI | 兩個前端各列實際呼叫者。錯 method、缺欄位、無權限、標題存在但內容失敗必須被抓到；拒絕寫入的 DB 差異為零 |
| [ ] P0.3 採集保全 | mini 主機見第 11 節，Pi 回切見第 7 節。先固定版本、分辨空頁及失敗、持久化，再啟用後續補送 | 斷網重啟後能列出所有已提交項、未完成頁及錯誤 | 狀態卷缺席不得退寫其他位置；不得重複執行採集或跳過未知頁。此階段不自動重送結果不明的 POST |
| [x] P0.4 mini 唯讀 | 見第 4 節；另存私人清單 | 可重現逐位元組相同比對和失敗清單 | 重疊共享、硬連結、未讀取項不得算成已確認節省；不刪檔 |
| [ ] P1.1 開發隔離 | 見第 6 節；先配置正式環境，再改 lifespan、Compose、Makefile | dev-core 僅 API、MCP，重載兩次無背景消費 | 隔離環境模擬正式模式啟動一次排程及 Worker；停用時 trigger-downstream 保留既有 503 |
| [ ] P1.2 成本 | 沿用 token_usage_service.py、下方查詢及分表實測 | 同一期間分開核對 Codex、業務模型與電費 | 缺費率、缺事件或未知單價標待查；快取及訂閱內用量不可重複收費 |
| [ ] P2.1 防重與補送 | 見第 8 節；先部署服務端回執，再啟用 Pi 補送 | 同 ID 同內容重送只出現一份業務結果，重回原回執；同 ID 異內容拒絕 | 模擬落庫後丟回應、併發與部分成功。對帳 DB、下游次數與模型用量；未知外部扣費須列待查 |
| [ ] P3.1 OCR 去留 | 第 5 節的圖片試行，僅 01:00–06:30 | 先舉出 DOM 漏掉的實際 PNG 問題，才比較辨識與人工成本 | 無成對資料或無增益即記錄停做，不以模擬圖宣告線上有效 |

## 2. 如何證明改 A 有覆蓋 B

沒有一組測試可以保證所有未知行為。每個提交只對已列出的呼叫者、環境及案例作結論。Gemini、Codex 和人工修改共用本表，證據回填同一工作項，勿另建第二套規則。

1. **先定範圍**。從 PR 的 merge-base 到候選 SHA 用 git diff --name-status 找變更，再以 git grep 反查舊名、新名、路由字串、欄位、註冊點及間接事件。逐一登錄兩站 UI、API、DB、MCP、Agent、排程與 Telegram。未受影響要附查找範圍及理由；無法解析的動態呼叫是待查項。未提交變更、未追蹤檔另外看 git status --short。
2. **先證明檢查會失敗**。在隔離基準套用同一反例，記錄為何失敗；依賴缺失或無法啟動不能算重現。保留 B 的既有正例。候選版再跑相同案例，A 由失敗變成功、B 前後都通過。新增能力沒有舊版正例時，改用已知錯誤輸入驗證守門機制。
3. **故意漏一次 B**。在拋棄式副本只撤回 B 的必要變更或注入等價錯誤，例如保留前端舊欄位或讓一個角色逾時。同一門禁必須因預期原因失敗，恢復後才通過。對「正確拒絕」的測試，受測 CLI 應非零、驗證該退出碼的測試本身應通過。禁止在正式環境注入。
4. **獨立取證**。對同一筆測試資料核對請求、實際回應、持久狀態、畫面和副作用，不以 mock、截圖、成功文字或覆蓋率單獨結案。對比前後測項、skip、xfail、弱化斷言及實際 CI 工作目錄；無法執行的必要項標阻塞。版本換了必須重取受影響的證據。
5. **發布另驗**。只有隔離驗收完成才能提請發布；部署後記錄來源 SHA 與實際部署版本，線上只做授權範圍內的觀察。失敗停止放量，保留證據與已寫入資料，回復上個可用版本。線上未觀察不得標已驗。

| 工作項／案例 | 受影響 B | 基準結果 | 候選結果 | 故意漏 B 的結果 | 歸檔證據 | 結論 |
|---|---|---|---|---|---|---|
| P0.1 單角色逾時 | 報告、log_twin_diagnosis、程序退出碼 | 基準判定式錯誤放行 | 隔離測試退出 1 | 移除全員成功條件後測試失敗 | 下方重跑指令 | 角色實機待驗 |
| P0.1 `marketing_chat` 任務綁定與多代理契約 | `TaskAgentGroupChat.tsx`、`twin_scout.py`、`marketing_chat.yaml` | 原 YAML 用不存在的全域 `.chat-bubble-agent` / `.chat-bubble-supervisor`，未綁定 `task_id` 且契約僅存在測試檔 | 基準 `15dc8fbd` 補齊 `data-testid`/`data-task-id`/`data-role`、`reconcile_multi_agent_chat` 與 `assert_multi_agent_chat`：`pytest 167 passed, 6 warnings`、`vitest 3/3`、`tsc` 0 錯、`ruff` 0 錯、`smoke --public-only` Exit 0（4 routes + 2 APIs） | 隔離副本將 `if msg_tid != expected_task_id:` 改為 `if False:`，`OLD_TASK` 舊氣泡誤過（`MUTATED_PASSED= True`，斷言 Exit 1） | 第 10 節 | 離線契約與 DOM 屬性已驗；實機隔離寫入劇本（Docker 未啟動且付費模型未授權）待驗 |
| P0.2 欄位缺漏 | 兩站實際消費者、DB 回讀與刷新 | `test_phase_7_1_route_parity.py` 原僅掃描 `enduser-ui-fe`，漏檢 `archon-ui-main`（41 處 `callAPIWithETag` 中 5 處 404/405） | 已修畢全部 5 處不一致：`projectService.ts` `PUT→PATCH`；`projects/core.py` 補 `PUT`/`DELETE /projects/{id}/docs/{doc_id}`（含部門 RBAC）；`knowledge/items.py` 補 `GET`/`PUT /knowledge-items/{source_id}`；`_KNOWN_ARCHON_UI_MAIN_MISMATCHES` 清零為 `frozenset()`；P0 pytest **`176 passed, 6 warnings in 5.28s`**、`ruff` 0 錯、`archon-ui-main` `tsc --noEmit` Exit 0 | 先前 `assignee_id`/`project_id` 缺漏皆觸發 422 阻擋寫入；`enduser-ui-fe` 移除 POST 即失敗 | `test_phase_7_1_route_parity.py`、`test_phase_6_11_contracts.py`、`.github/workflows/dev-twins-pr-checks.yml` | 雙前端 0 不一致已驗證；遠端 PR CI 實跑待推送觸發 |
| G9 多代理三項假通過 | `twin_scout.py`、`test_workflow_multi_agent_contract.py` | 基準 `40788bd1` 三例全誤回 `passed=True`（舊雙角色 fallback、`None` 轉字串 `"None"`、同角色數未比內容） | 修正 `extract_latest_agent_output_from_attachments`、`validate_multi_agent_output` 嚴格型別檢查、`reconcile_multi_agent_chat` 逐則角色與正規化文字比對：`25 passed in 0.37s` | 隔離暫存副本分別撤回 3 條防線：`G9_1` 回 `PASSED=True`、`G9_2` 拋錯、`G9_3` 回 `PASSED=True` | `test_workflow_multi_agent_contract.py` | 離線契約 4 階段完成 |
| G10–G12 跨層契約 | `knowledgeService.ts`、`documentService.ts`、`schemas/projects.py`、`projects/core.py`、`document_service.py`、`knowledge/__init__.py` | `GET`/`PUT` 回應型別不符且缺 `source_id` 一致性檢查；`PUT` 文件接收任意 dict 且忽略回讀旗標；`items_router` 重複註冊產生 `/api/knowledge-items/knowledge-items/*` | G10：`knowledgeService.ts` 解包 `{item}` / `{source_id}` 並嚴格核對 `=== sourceId` 後重拉詳情；G11：`UpdateDocumentRequest` 加 `extra="forbid"`、`core.py` 用 `exclude_unset=True` 拒空物件並驗 `fetch_ok`、`document_service.py` 加 `_ALLOWED_UPDATE_FIELDS`；G12：移除重複 `include_router` 並驗證唯一性與 `/sources` 優先於 `/{source_id}`。P0 pytest **`183 passed, 6 warnings in 5.06s`**、`ruff` 0 錯、`archon-ui-main` `tsc --noEmit` Exit 0 | 新增 `test_g11_update_document_rejects_unknown_and_empty_fields`、`test_g11_update_document_never_returns_success_with_null_document`、`test_g12_no_double_prefixed_knowledge_item_routes` | `test_phase_7_1_route_parity.py` | 契約與自檢修復完成；待 commit/push、PR CI 與 Codex 獨立複查 |

每個工作項沿用上表加列。證據含基準及候選 SHA、環境、角色、去識別資料 ID、命令、預期與實際、退出碼、通過／失敗／跳過數、CI run 或產物位置、未驗範圍。第一個可交付變更限定 P0.1，不混入產品功能。

### 2026-12-22 本機候選版與正式站對帳

本輪工作區以 400bcea0 開始，期間另有 Phase 7.4 提交 91a7c60a。下列本機結果涵蓋未提交變更，不代表正式版。Python 88 passed、16 warnings、0 skipped，前端 21 passed。Ruff、bash -n 與跨容器預檢通過。從 python/ 重跑如下。

```bash
.venv/bin/python -m pytest -q tests/server/auth/test_{rbac_and_auth_batch3,followup_route_auth,internal_token,x3_no_unverified_jwt_fallback}.py tests/server/middleware/test_budget_guard_auth_failure.py tests/server/test_{twin_scout_verdict,phase_6_11_contracts,phase_7_1_route_parity,pi_runner_storage}.py
.venv/bin/python ../scripts/preflight_cross_container.py
```

- P0.1。公開 smoke（--mode smoke --public-only）退出 0，4 頁、2 API、0 壞圖。正式 --mode audit --local-report 退出 1，只留本機報告，未測正式 DB 診斷或通知。見 .twin/diagnostics/report_20261222_145955_096261.md，Scout 400bcea0 dirty，digest 0b0cbe5aa18f。前端 400bcea0、API b22457dd，git diff --name-only b22457dd 400bcea0 僅兩份文件。版本欄 VERIFIED 不代表業務通過。AGENT 非互動通過。MANAGER/ADMIN overview、SALES leads、MARKETING blogs 在原判定時間仍 PENDING，沒有可驗證讀數。情境模式、完整角色身分與資料對帳仍待驗。
- SALES 獨立重跑，以 Chromium CDP 計時。三筆 OPTIONS 200 約 4–5ms；GET leads、projects、tasks 分別於 10.160、10.374、10.628 秒收到 200。原斷言失敗後另觀察 15 秒，scout-qualified 元素數為 1，數值未驗。不能外推其他角色。隔離反例證明同步 auth.get_user 原本在事件迴圈執行緒執行，候選改用 asyncio.to_thread；尚無部署後耗時證據，未認定為唯一根因。
- P0.2。enduser-ui-fe 的 npm run test:unit -- RolePipelineBar useAuth DashboardPage apiServices 為 21/21。受檢 callAPI 字面路徑加入 method 比對。隔離移除 leads POST 同時保留 GET，斷言能攔截，還原後通過。動態呼叫、另一站、schema、拒絕寫入與隔離 DB 回讀刷新尚未驗收。本機 Docker socket 不存在，.env.test 兩個 Supabase URL 非 loopback，未確認隔離前不寫入。
- P0.3。pi4 實測 7bd1102，/mnt/ssd exFAT，ext4 僅 /，get_throttled=0x50000。未改遠端。隔離 runner 測試以替身模擬 mountpoint、flock、git、採集程序，基準 2 敗 1 過，候選 3 過。缺碟退出 1，重疊不啟動，版本不符拒跑。未驗實機拔碟、網路中斷、重啟或 SQLite 持久化。
- Pi 發布前置條件。舊 runner 會自動更新，禁止在準備完成前推送至其追蹤分支。需先在相同鎖下備妥乾淨工作樹與依賴，HARVESTER_REPO_DIR 指向預先部署的版本，HARVESTER_RELEASE_SHA 由部署端填入對應完整提交，HARVESTER_LOG_FILE 必須位於 HARVESTER_SSD_MOUNT 下。先隔離驗證再切換，回退須成對恢復目錄和 SHA。持久化候選版另需下列配置。

### 2026-12-22 下午追加驗收（本機未提交）

- P0.1。report_20261222_152620_230434.md 退出 1。探測時 API beaccd52，實跑已為 40dfb4ca，與指定版本不符，阻擋簽核。重跑 report_20261222_152911_211119.md，雙端 40dfb4ca VERIFIED，Scout 5961e18c dirty digest 4a806f46e766，仍退出 1。僅 AGENT 非互動通過，四個 UI 角色在 metric_check 找不到指標。未部署本機候選修改。
- P0.2。移除 MSW 套件啟動時的 localhost 資料庫重設，修正 Node fetch 與 jsdom AbortSignal 的執行環境衝突。任務案例接入 dev-twins-pr-checks.yml，檢查 POST body、回應、重掛後 GET 同一 ID 及畫面。拋棄式副本拿掉 assignee_id，因欄位缺失退出 1，還原退出 0。npm run test:e2e 基準副本（停用 reset）3 過 12 敗，候選 6 過 9 敗，公開導覽 2、解決方案 2、提示管理 1、團隊權限 2、管理流程 2 仍失敗。不可當作實體 DB 或遠端 CI 通過。
- P0.3。lsblk 顯示外接 sda2 HFS+、sda3 exFAT，唯一 ext4 是 SD 根卷。未變更 Pi。部署前要有獨立 ext4 的 HARVESTER_STATE_DIR、完整版本及 scripts/harvest_journal.py。未滿足會拒跑，不可直接讓舊 cron 拉取。先部署驗證查重失敗回 503 的 API，再切 Pi。現有 runner 若自動拉取會影響下一次採集。
- SQLite FULL 同步寫入清單、頁進度及每筆詳情。查重失聯不標空頁。ingest、trigger-downstream、mark-closed 在 POST 前記錄，回應不明就停止並等待核對。用 python scripts/harvest_journal.py "$HARVESTER_STATE_DIR/harvest.sqlite3" 唯讀查詢，輸出僅留私有環境。batch_response 只代表收到批次回應，不能推論逐筆已落庫。P2.1 前不自動補送。
- 查重 API 反例先重現 2 敗 1 過，故障與格式錯誤原本回 200，修正為 503，合法空結果仍 200。合併前述後端測試及下列測試共 162 過、16 警告。追加查詢檢查後重跑下列子集 77 過、3 警告，不重複加總。使用真 SQLite 及子程序 os._exit，HTTP/104、掛載和鎖使用替身，仍缺 Pi 真實重啟、斷網、拔碟與服務端逐筆對帳。

```bash
cd python
.venv/bin/python -m pytest -q tests/server/test_{harvest_journal,pi_runner_storage,phase_5_23_leads_ingest}.py tests/server/services/test_{job_board_service,phase_5_14_lead_scoring}.py
```

### 2026-12-22 15:34 前端補驗

前述 9 項失敗已在本機 MSW 套件修復。比對 App.tsx、PublicLayout、LandingPage、MainLayout，核對目前控制中心連結、首頁文案、/team 轉址、管理者唯讀和無權限者轉回 dashboard。新增使用者必須出現在名單，修改 Alice 角色須送出 PATCH 並在原列讀回 manager。加深斷言後重現 IdentityEditUserModal 在 allPermissions.map 崩潰，核對 auth_api.py PermissionsResponse 後將模擬回應改為 permissions 物件。CI 改跑完整 test:e2e。

enduser-ui-fe 執行 npm run test:e2e 為 15/15，npm run test:unit 為 88/88，tsc --noEmit 退出 0。尚未驗證遠端 CI、隔離 DB 及正式角色。此結果不取代正式站 1/5。

### 2026-12-22 15:47 認證修正部署後

只發布 495ae79b（auth/utils.py 與對應測試），GitHub Actions 51003325106 成功，未發布 Pi runner。e5d884b2 為本機驗收工具提交。report_20261222_154752_941943.md 顯示 scout=e5d884b2 dirty=true digest=4a806f46e766，兩端均符合指定 495ae79b。Exit 1，AGENT 非互動通過，MANAGER、ADMIN 的 overview、SALES leads、MARKETING blogs 均 PENDING，未達簽核標準。

追加 SALES 正常與瀏覽器攔截 SSE 對照均失敗，另觀察 12 秒 DOM 仍缺失。07:45 UTC 起 HF 日誌樣本未見四個目標 REST 路徑，無法據此認定請求未到。另一次 /health 200 耗時 10.192 秒，不能把延遲歸因於認證或 SSE。仍需對應瀏覽器、入口與處理完成時間。未變動正式逾時。

2026-12-22 15:56 追測。HF 495ae79b 的 /health 連續三次 200 healthy（0.673、0.220、0.217 秒）。隨後 report_20261222_155650_121207.md 雙端 495ae79b、Scout e5d884b2 dirty，仍 1/5、退出 1，四個 UI 角色均於 metric_check 缺少指標。健康檢查恢復未帶來角色驗收通過。

### 2026-12-22 16:07 查詢阻塞反例與部署對照

495ae79b 的 SALES CDP 觀測，預檢 213–214 ms，GET leads、visit-logs 等待標頭 11806 ms，projects、tasks 13427 ms，Scout 心跳最長間隔約 316 ms。另觀察 15 秒未見指標。不能僅憑標頭時間推定 FastAPI 內部原因。

295695bc 將 LeadHandler 的同步查詢改用既有 execute_query_async，設定讀取交給工作執行緒。test_list_leads_allows_loop_progress_during_query 用替身查詢等待事件迴圈回呼。基準失敗，候選通過，隔離子程序只撤回查詢改動即因事件迴圈阻塞失敗，還原通過。相關 13 項通過。report_20261222_160700_069544.md 雙端 295695bc，Scout 同版 dirty，退出 1，仍僅 AGENT 通過。只能證明局部阻塞已修，正式缺陷未解。

### 2026-12-22 21:54 SALES 精簡查詢實驗

fed218ac 已部署。Dashboard 明確傳 pipeline=true，只查 id、company_name、job_title、status、created_at，沿用權限、排序及停滯天數計算，未加快取。預設完整列表不變。Python 20 passed（6 warnings）、前端 unit 92 passed、MSW 15 passed、tsc 通過。

正式 --mode audit --local-report 指定兩端 fed218ac，三輪皆 VERIFIED，Scout 同版 dirty digest 4a806f46e766。報告位於 .twin/diagnostics/，三輪退出 1，均 3/5。ADMIN、MARKETING、AGENT 通過。以下僅為截止時仍 PENDING 的觀測時間。

| 報告 | MANAGER overview | SALES leads |
|---|---:|---:|
| report_20261222_215300_911752.md | 5027 ms | 5005 ms |
| report_20261222_215342_174444.md | 5022 ms | 5002 ms |
| report_20261222_215424_359578.md | 5025 ms | 5003 ms |

無法用不同時段的成功率判定回歸因果。精簡欄位不足以達成驗收。下一次應同時段、相同身分交錯對照完整與精簡 GET，分開記錄伺服器時間、傳輸量與 DOM。P0.1 未勾選。

### 2026-12-22 22:45 P0.1-G1～G4 修復與正式連續三輪驗收（`aa984fda`）

- **P0.1-G1（修復 `description` 回歸，`c281243c`）**：
  - 發現 `de4e9ff1` 於 `query_logic.py` 移除 `description` SELECT，且 `TaskModal.tsx` 未將 `api.getTask` 回傳的 `full.description` 同步進表單，存檔時會送出 `description: ""` 覆寫資料庫。
  - 修改前失敗（RED）：`test_task_description_regression.py` `1 failed, 1 passed`（`SELECT` 缺 `description`）；`TaskModal.test.tsx` `2 failed, 6 passed`（① `getTask` 後欄位仍空；② 未載入描述仍送出 `description` key）。
  - 最小修復：`query_logic.py` 恢復 `description` SELECT 並保留 `task.get("description")` 區分 `""` 與 `None`；`TaskModal.tsx` 以 `descriptionLoadedRef`/`descriptionDirtyRef` 追蹤載入與編輯狀態，未載入時存檔省略 `description`。
  - 修改後通過（GREEN）：`ruff`/`mypy` 0 錯、後端 `17 passed in 0.74s`、前端 `tsc --noEmit` 0 錯、`TaskModal.test.tsx` + `DashboardPage.test.tsx` `11 passed in 1.05s`。
- **P0.1-G2（逐段量測，本機對實庫 Supabase）**：
  - `auth+profile (parallel)`：`511.4 ms`；`rbac.get_role_perms`（冷）：`343.2 ms`；`system-overview`（冷）：`2,005.3 ms`（`json_serialize`: `0.0 ms`）。
  - `tasks (exclude_large_fields=true，含 description)`：DB `1,005.2 ms`、Pydantic `0.2 ms`、JSON `0.8 ms`（50 筆 / `316,413 B`）；`projects (include_content=false)`：`289.2 ms`（4 筆）；`leads?pipeline=true`：DB `504.8 ms`、JSON `0.1 ms`（111 筆 / `42,176 B`）。
  - `cgroup cpu.stat`：`UNKNOWN`（macOS 本機無 Linux cgroup）。序列化佔比 < 0.1%，已排除 CPU 序列化瓶頸假說。
- **P0.1-G3（A–E × 3 輪對照，`c281243c`）**：
  - `MANAGER`：`12/12`（100%）；`MARKETING`：`9/9`（100%）；`ADMIN`：`8/9`（89%）。
  - `SALES`：`4/12`（33%），含單獨執行 `B_SALES_SOLO` 僅 `1/3`（`4,319–5,002 ms`）。證明瓶頸為 `/dashboard` 同時併發 `tasks`（`316 KB`）+ `projects` + `leads?pipeline=true`。
- **單一根因修復（`aa984fda`）**：
  - `RolePipelineBar.tsx` + `useDashboardLogic.ts` + `DashboardPage.tsx`：對 `sales`/`marketing` 角色，等 `RolePipelineBar` 主請求（`leads?pipeline=true` / `blogs`）完成（含錯誤 `.finally()`）後再啟動 `tasks` + `projects`，無固定 sleep、不掉 `description`、不改 `5,000 ms` 門檻。
  - 前端全套回歸通過：`tsc --noEmit` 0 錯、Unit `27/27` 檔、MSW E2E `8/8` 檔（`15 passed`）。
- **P0.1-G4（正式五角色連續三輪驗收，`aa984fda` / `VERIFIED`）**：
  - 三輪報告已完整備份至 `.twin/diagnostics/archive_aa984fda/`（未觸碰 Pi4 未提交檔案，故 Scout 標示 `dirty=true digest=4a806f46e766`）：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_aa984fda/report_20261222_224151_799971.md` | `3,051 ms` | `1,462 ms` | `1,647 ms` | `1,094 ms` | PASS (`188`) | **5/5 / Exit 0** |
| R2 | `.twin/diagnostics/archive_aa984fda/report_20261222_224321_530475.md` | `3,146 ms` | `2,500 ms` | `2,982 ms` | `1,521 ms` | PASS (`188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_aa984fda/report_20261222_224441_331297.md` | `4,345 ms` | `2,238 ms` | `1,936 ms` | `1,644 ms` | PASS (`188`) | **5/5 / Exit 0** |

- **未驗證項目與剩餘風險**：本次未重跑 `scenario` 與 `smoke`（且 HF `cgroup cpu.stat` 為 `UNKNOWN`）；依 PRP 規則暫保留 `[ ] P0.1` 未勾選，待確認是否補跑 `scenario`/`smoke` 後正式勾選結案。

### 2026-12-22 22:58 P0.1-G5～G8 延後載入完整性、切換競爭修復與原訂驗收（`7b2dcc46`）

- **G5（延後載入完整性驗證，live `aa984fda`，`Exit 0`）**：
  - `SALES`：`primary_ready_ms=2,314.8 ms`（`<=5,000 ms`）、`dashboard_ready_ms=6,143.8 ms`、`/api/tasks` `200`（`50` 筆 / **`50/50` 含 `description`** / `id=8v864Q`）、`/api/projects` `200`（`4` 筆 / `id=DkxvC6`）、DOM `21` 任務 / `5` 選項、`ListView` `21/21` 顯示描述、`TaskModal` 開啟且描述 `2,292` 字元完整。
  - `MARKETING`：`primary_ready_ms=2,794.4 ms`（`<=5,000 ms`）、`dashboard_ready_ms=7,097.8 ms`、`/api/tasks` `200`（`50` 筆 / **`50/50` 含 `description`** / `id=bBt5ic`）、`/api/projects` `200`（`4` 筆 / `id=fUiv1-`）、DOM `11` 任務 / `5` 選項、`ListView` `11/11` 顯示描述、`TaskModal` 開啟且描述 `2,578` 字元完整。
- **G6（防止改 A 壞 B + RED/GREEN 證據，`7b2dcc46`）**：
  - 新增 `enduser-ui-fe/src/pages/DashboardPageDeferredLoading.test.tsx`（5 測項：延後載入順序與無重複、HTTP 500 不卡住、行銷備援、使用者/角色切換重置、卸載不更新失效狀態）。
  - RED：`vitest run src/pages/DashboardPageDeferredLoading.test.tsx` → `Exit 1`（`1 failed, 4 passed`，第 4 項抓出 `useEffect` 重置 `pipelineSettled` 晚一個 render，多發 1 次 `/api/tasks`：`expected 1, got 2`）。
  - 最小修復：`DashboardPage.tsx` 改用 `settledPipelineKey === "${user?.id}:${normalizedRole}"`；`useDashboardLogic.ts` 在 `deferInitialFetch=true` 時清空舊任務/專案/成員並保持 loading 狀態。
  - GREEN：`tsc --noEmit` `0` 錯、Unit `28/28` 檔通過、MSW E2E `8/8` 檔（`15 passed`）。
- **G7（PRP 原訂驗收與 CI 門禁核對）**：
  - `python/.venv/bin/python scripts/twin_scout.py --mode smoke --public-only --headless true` → **`Exit 0`**（4 routes + 2 APIs, 0 broken images）。
  - `pytest tests/server/test_twin_scout_verdict.py -q` → **`Exit 0`**（`27 passed in 0.39s`）。
  - 後端相關 `ruff`、`mypy`、`pytest`（含 `test_twin_scout_verdict.py`、`test_task_description_regression.py`、`test_p01_perf_guards.py`、`test_token_optimization.py`、`test_phase_6_11_contracts.py`、`test_nexus_oracle.py`）→ **`Exit 0`**（`52 passed in 24.33s`）。
  - CI 門禁：`.github/workflows/dev-twins-pr-checks.yml` 已設定阻擋 `ruff`、`mypy`、`pytest`（含分支覆蓋率報告）、`backend_type_health`、`preflight_cross_container`、`phase_audit --offline`、`tsc --noEmit`、`test:e2e`、`test:coverage`。
  - `scenario`（`scripts/twin_scenarios/` 共 5 支 YAML）：因目前無獨立隔離寫入目標 DB，**禁止污染正式資料，標記未執行（BLOCKED）**。
- **G7 正式五角色三輪驗收（`7b2dcc46` / `VERIFIED`，報告均已備份至 `.twin/diagnostics/archive_7b2dcc46/`）**：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_7b2dcc46/report_20261222_225606_760810.md` | `4,999 ms` (`DOM_NOT_RENDERED`) | `2,097 ms` | `4,187 ms` | `982 ms` | PASS (`188`) | 4/5 / **Exit 1** |
| R2 | `.twin/diagnostics/archive_7b2dcc46/report_20261222_225701_534740.md` | `4,566 ms` | `2,143 ms` | `2,294 ms` | `1,622 ms` | PASS (`188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_7b2dcc46/report_20261222_225749_977242.md` | `4,968 ms` (`download_ms=1101`, `DOM_NOT_RENDERED`) | `1,326 ms` | `2,586 ms` | `1,281 ms` | PASS (`188`) | 4/5 / **Exit 1** |

- **G8 結案判定**：`SALES`（`6/6`）、`MARKETING`（`6/6`）、`ADMIN`（`6/6`）、`AGENT`（`6/6`）跨 `aa984fda` + `7b2dcc46` 全數通過；但 `7b2dcc46` 僅 `4/5, 5/5, 4/5`（`MANAGER` 冷啟動 `/api/stats/system-overview` 在 `4,968–4,999 ms` 來不及完成 DOM 渲染）且 `scenario` 缺少隔離寫入 DB。**依 PRP 規則保持 `[ ] P0.1` 未勾選，不得降低標準或修改驗收條件。**

### 2026-12-22 23:12 P0.1-G9～G12 最終修復、唯讀劇本與連續三輪 5/5 驗收（`99f0608a`）

- **G9（`MANAGER` 呼叫鏈審計、查詢瘦身與 503 錯誤語義，`99f0608a`）**：
  - 逐支實測 `get_system_health_overview()` 內 9 支查詢（首支冷連線 `939.5 ms`，其餘 `114.3–170.5 ms`）。
  - `health_service.py` 移除 2 支冗餘查詢（`check_db_health()` 與 `probe_q`），改由 `archon_sources` 與 `archon_crawled_pages` 推導 `db_ok` 與 `search_ok`（併發查詢 **9 → 7**）。
  - `stats_api.py` 遇例外、`status in ("error", "unknown")` 或非空 `error` 時改回 HTTP **`503`**，禁止靜默回 HTTP `200`。
  - 測試：`test_stats_overview_guards.py` + `test_system_overview_nonblocking.py` + `test_twin_scout_verdict.py` → `ruff` / `mypy` 0 錯、**`40 passed in 1.20s`（`Exit 0`）**。
- **G10（5 支 `twin_scenarios` 逐一盤點與唯讀劇本實跑）**：
  - `card_battler_verify.yaml`（唯讀、無 `before_auth`、無 `api.`/`fetch(`）：實跑 → **`WORKFLOW_SUCCESS`（`Exit 0`）**，報告 `.twin/diagnostics/report_scenario_20261222_230255_279455.md`。
  - 其餘 4 支皆含 `before_auth` 或寫入步驟，禁止對正式 DB 執行（需獨立隔離寫入測試 DB）：`marketing_chat.yaml`、`fanout_executive_summary.yaml`、`charlie_approval_guard.yaml`、`david_rbac_matrix.yaml`。
- **G11（`99f0608a` 完整延後載入 Dashboard 回歸，`Exit 0`）**：
  - `SALES`：`primary_ready_ms=3,297.6 ms`、`dashboard_ready_ms=8,104.8 ms`、`/api/tasks=200`（`50/50` 含描述 / `id=9qhRFv`）、`/api/projects=200`（`4` / `id=r_EX89`）、DOM `21` 任務 / `5` 選項、`ListView` `21/21` 可見、`TaskModal` `2,292` 字。
  - `MARKETING`：`primary_ready_ms=2,794.4 ms`、`dashboard_ready_ms=7,600.6 ms`、`/api/tasks=200`（`50/50` 含描述 / `id=Y0cL3_`）、`/api/projects=200`（`4` / `id=mTe5_I`）、DOM `11` 任務 / `5` 選項、`ListView` `11/11` 可見、`TaskModal` `2,578` 字。
- **G12（`99f0608a` 正式五角色連續三輪驗收，`VERIFIED`，全部報告已備份至 `.twin/diagnostics/archive_99f0608a/`）**：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_99f0608a/report_20261222_230940_785508.md` | `4,113 ms` | `1,759 ms` | `2,009 ms` | `742 ms` | PASS (`188`) | **5/5 / Exit 0** |
| R2 | `.twin/diagnostics/archive_99f0608a/report_20261222_231028_589025.md` | `4,140 ms` | `2,615 ms` | `2,410 ms` | `2,059 ms` | PASS (`188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_99f0608a/report_20261222_231200_156072.md` | `4,457 ms` | `1,841 ms` | `2,955 ms` | `2,073 ms` | PASS (`188`) | **5/5 / Exit 0** |

- **結案邊界**：正式五角色連續三輪 `5/5`（`Exit 0`，15/15）、`G11` 完整 Dashboard 回歸、`smoke --public-only`、唯讀 `card_battler_verify.yaml`、`test_twin_scout_verdict.py`、前後端回歸與 CI 門禁均已全數通過；僅剩 4 支寫入型 YAML 劇本缺少獨立隔離寫入測試 DB，於備齊隔離環境前保留 `[ ] P0.1` 供最終核定。

### 2026-12-22 23:20 原始 `P0.1-A`～`P0.1-F` 追溯矩陣與最終驗證（`a18c3e5f`）

| 編號 | 原始需求 | 實作位置 | 正/反向測試證據 | 正式環境證據（`a18c3e5f`） | 狀態 / 未完成項 |
|---|---|---|---|---|---|
| `P0.1-A` | 雙端部署 SHA 契約與錯版阻擋 | `scripts/twin_scout.py` (`probe_versions`)、`vite.config.ts`、`/health` | `test_twin_scout_verdict.py`（`mismatch`/`invalid`/`non-dict`/`release_number`） | 三輪 `VERIFIED`（R3 三端皆 `a18c3e5f`） | **已驗證** |
| `P0.1-B` | `PageObserver` 分類、Timing、SSE 獨立觀測 | `scripts/twin_scout.py` (`PageObserver`) | `test_twin_scout_verdict.py`（併發同路徑 identity match） | 三輪報告完整區分 Supabase/Archon/SSE | **已驗證** |
| `P0.1-C` | `AGENT` 排除 Auth 依據、角色與範圍核對 | `scripts/twin_scout.py:121-175`、commit `b9cd6aaf`（實庫 `role='system_admin'`） | RED：`role='sales'` 誤回 `True` → GREEN：`stage=role_check` FAIL（`34 passed`） | 三輪皆 `profile_exists=True profile_role=system_admin auth_excluded=True tasks=188` | **已驗證** |
| `P0.1-D` | 管理頁 `/api/stats/system-overview` 與 SSOT/DOM 對帳 | `scripts/twin_scout.py` (`reconcile_system_overview_response`, `inspect_and_analyze`)、`FALLBACK_AGENT_CONFIG` | RED：6 項正反例缺函式 → GREEN：全過（同數異 ID、200+unknown、503、缺欄、3 vs 13、合法零 active） | 三輪真實擷取瀏覽器回應並對帳通過（`MANAGER` `3,417–3,865 ms`、`ADMIN` `2,188–2,555 ms`） | **已驗證** |
| `P0.1-E` | 業務管線（`SALES`/`MARKETING`）延後載入完整性與防吞錯 | `DashboardPage.tsx`、`RolePipelineBar.tsx`、`useDashboardLogic.ts`、`TaskModal.tsx`、`query_logic.py` | RED→GREEN：`test_task_description_regression.py`、`TaskModal.test.tsx`、`DashboardPageDeferredLoading.test.tsx`（含 500、切換重置、卸載、無重複） | `99f0608a` 完整驗證 `tasks=200 (50/50 含描述)`、`projects=200 (4)`、`ListView`/`TaskModal` 正常；`a18c3e5f` 三輪 `SALES` `1,263–2,917 ms`、`MARKETING` `1,440–2,072 ms` | **已驗證** |
| `P0.1-F` | 完整回歸與隔離環境驗收 | `scripts/init_db.py`、`migration/`、`.github/workflows/dev-twins-pr-checks.yml` | `smoke --public-only`（Exit 0）、`card_battler_verify.yaml`（Exit 0）、`test_twin_scout_verdict.py`（34 passed）、`ruff`/`mypy`/`tsc`/Unit（28 檔）/MSW E2E（15 passed） | 三輪正式 `5/5 (Exit 0)` 已封存於 `.twin/diagnostics/archive_a18c3e5f/` | **部分待驗**：4 支寫入型 YAML 缺獨立隔離 DB（需 local Supabase/Docker PostgreSQL + `scripts/init_db.py` 非 `supabase.co` URL） |

**`a18c3e5f` 三輪正式報告（全數 `5/5 / Exit 0`）**：
- R1：`.twin/diagnostics/archive_a18c3e5f/report_20261222_231713_479500.md`（`MANAGER` `3,865 ms`、`ADMIN` `2,555 ms`、`SALES` `2,083 ms`、`MARKETING` `1,440 ms`、`AGENT` PASS）
- R2：`.twin/diagnostics/archive_a18c3e5f/report_20261222_231818_295551.md`（`MANAGER` `3,417 ms`、`ADMIN` `2,188 ms`、`SALES` `2,917 ms`、`MARKETING` `1,645 ms`、`AGENT` PASS）
- R3：`.twin/diagnostics/archive_a18c3e5f/report_20261222_231906_591375.md`（`MANAGER` `3,775 ms`、`ADMIN` `2,328 ms`、`SALES` `1,263 ms`、`MARKETING` `2,072 ms`、`AGENT` PASS）

### 2026-12-22 23:32 原始 `P0.1-A`～`P0.1-F` 補完與三端鎖定 SHA 驗收（`8d8e90de`）

- **`P0.1-A`**：`probe_versions(..., require_expected=True)`；正式 audit 強制要求 `EXPECTED_FRONTEND_SHA` 與 `EXPECTED_API_SHA`（未指定、格式錯誤或任一端錯版均回 `UNVERIFIED` / `Exit 1`）。
- **`P0.1-D`**：`reconcile_system_overview_response` 補齊 `duplicate_agent_ids` 檢查與 `dom_active_count` 對帳，並通過合法零 `active=0`。
- **`P0.1-E`**：新增 `reconcile_pipeline_response` 涵蓋 HTTP 500、API 空但 DB 非空、角色範圍錯誤、分頁計數不符與合法空態。
- **`P0.1-F`**：`scripts/init_db.py` 新增 `check_isolation_targets()`，阻擋 `FORCE_PROD_INIT`、缺必要目標或任一 URL（`SUPABASE_DB_SESSION_URL`、`SUPABASE_DB_URL`、`SUPABASE_URL`、`ENDUSER_UI_URL`、`ARCHON_API_URL`）指向正式主機。
- **測試證據**：`ruff` 0 錯、`test_twin_scout_verdict.py` RED `8 failed, 34 passed` → GREEN **`42 passed in 0.46s`（`Exit 0`）**。
- **`8d8e90de` 三端完全對齊（`EXPECTED_FRONTEND_SHA=8d8e90de EXPECTED_API_SHA=8d8e90de`）連續三輪 `5/5 / Exit 0`**：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_8d8e90de/report_20261222_232905_360054.md` | `3,669 ms` | `1,686 ms` | `1,676 ms` | `2,104 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R2 | `.twin/diagnostics/archive_8d8e90de/report_20261222_233033_518358.md` | `4,451 ms` | `2,677 ms` | `2,612 ms` | `3,761 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_8d8e90de/report_20261222_233120_846448.md` | `4,740 ms` | `1,699 ms` | `3,163 ms` | `1,491 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |

- **仍待備齊之外部環境（不影響既有 `A`～`E`）**：4 支寫入型 YAML 劇本需完整本機隔離環境（local Supabase 含 Auth + 非 `supabase.co` DB Session/URL + 隔離 Frontend/API）。備齊前依契約保持 `[ ] P0.1` 未勾選。

### 2026-12-22 23:51 `P0.1-D / E / F` 正式執行路徑接線與嚴格防護（`07cf9d77`）

- **`P0.1-E` 正式接線**：`reconcile_pipeline_response()` 已直接接入 `inspect_and_analyze()`（`scripts/twin_scout.py:1083`）；`SALES` 以實庫 `assigned_sales_id.eq.{uid},assigned_sales_id.is.null` 範圍驗證 API row IDs 子集推導 `role_scope_ok`；缺回應、HTTP 500、scope 不符均回 `Verdict(False)` 並觸發 `CLI Exit 1`。
  - 實證 `test_inspect_and_analyze_fails_when_leads_api_500_even_if_dom_matches`：即使 DOM 仍顯示 `"2"`，HTTP 500 仍判定 FAIL（含 `stage=pipeline_reconcile`、`http_500`、`req-500`）。
- **`P0.1-D` 移除可跳過邏輯與脆弱 XPath**：`StatusCard.tsx` + `SystemHealthDashboard.tsx` 新增 `data-testid="scout-active-agents"`；`reconcile_system_overview_response()` 禁止 `dom_active_count=None` 跳過驗證（缺失/非整數一律 FAIL）。
- **`P0.1-F` 嚴格白名單隔離檢查**：`scripts/init_db.py` 改採 `urllib.parse.urlsplit` + 嚴格允許清單 `{"localhost", "127.0.0.1", "::1"}`、scheme 驗證與 DB Session/URL host+port 一致性檢查；未知外網（如 `staging.example.com`）與 `FORCE_PROD_INIT=true` 一律阻擋。
- **測試**：`ruff` 0 錯、`test_twin_scout_verdict.py` **`44 passed in 0.53s`（`Exit 0`）**、前端 `tsc` 0 錯、`SystemHealthDashboard.test.tsx` `3 passed`。
- **`07cf9d77` 三端完全對齊（`EXPECTED_FRONTEND_SHA=07cf9d77 EXPECTED_API_SHA=07cf9d77`）四輪完整記錄（含失敗 R1，全部封存於 `.twin/diagnostics/archive_07cf9d77/`）**：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_07cf9d77/report_20261222_234601_761714.md` | `PENDING 5,025 ms` | `2,589 ms` | `3,264 ms` | `2,055 ms` | PASS (`system_admin`, `188`) | 4/5 / **Exit 1** |
| R2 | `.twin/diagnostics/archive_07cf9d77/report_20261222_234712_602361.md` | `4,487 ms` | `2,216 ms` | `2,586 ms` | `4,204 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_07cf9d77/report_20261222_235002_222679.md` | `3,819 ms` | `2,510 ms` | `2,899 ms` | `3,092 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R4 | `.twin/diagnostics/archive_07cf9d77/report_20261222_235048_901468.md` | `3,604 ms` | `2,075 ms` | `2,748 ms` | `1,847 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |

- **狀態**：`P0.1-A`～`P0.1-E` 正式路徑均已接線並驗證通過（R2–R4 連續三輪 `5/5 / Exit 0`）；`P0.1-F` 防護已轉為嚴格白名單，4 支寫入型 YAML 劇本待本機隔離環境備齊後執行，故保留 `[ ] P0.1` 未勾選。

### 2026-12-22 23:58 `P0.1-E` ID 完整性與 `P0.1-F` `isolation_guard.py` SSOT

- **`P0.1-E`**：`reconcile_pipeline_response()` 移除 `role_scope_ok` 預設 `True`，逐筆驗證 `id` 為非空字串（`missing_or_invalid_id`）、禁止重複 ID（`duplicate_ids`）、並以 `expected_ids` 比對完整 ID 集合（`id_set_mismatch`）。`inspect_and_analyze()` 已同步傳入 `expected_ids=scoped_ids` 與嚴格推導的 `role_scope_ok`。
- **`P0.1-F`**：抽離無副作用共用模組 `scripts/isolation_guard.py`（單一 allowlist SSOT），由 `scripts/init_db.py` 與 `YAMLScenarioRunner.run()` 共用；寫入型 Scenario 在 `before_auth` hooks 執行前即驗證隔離，失敗直接回 `Verdict(False)` 且 hook 呼叫次數為 0。
- **測試**：`ruff` 0 錯、`test_twin_scout_verdict.py` **`51 passed in 0.54s`（`Exit 0`）**（含 `A,B` PASS、`A,A` FAIL、`A,None` FAIL、`A,C` FAIL、合法空態 PASS、同數錯狀態 FAIL、`YAMLScenarioRunner` hook 阻擋）。
- **未執行項**：本機尚未啟動 Docker daemon 與 Supabase CLI，4 支寫入型 YAML 劇本維持未執行，保留 `[ ] P0.1` 未勾選。

### 2026-12-23 00:05 `P0.1-E` 逐筆狀態一致性與 `P0.1-F` CLI Import 修復

- **`P0.1-E`**：`reconcile_pipeline_response()` 新增 `expected_statuses: dict[str, str] | None`，逐筆核對 `id → status`（缺/空 status 回 `missing_or_invalid_status`、ID 相同但狀態互換回 `status_map_mismatch`、順序不同則合法 PASS）；`inspect_and_analyze()` 直接由既有 `scoped_rows` 建立 `scoped_status_map`，**零新增 DB 查詢**。
- **`P0.1-F`**：`scripts/init_db.py` 與 `scripts/twin_scout.py` 支援直接以 `python scripts/init_db.py`（無 `PYTHONPATH`、清空環境變數）執行而不觸發 `ModuleNotFoundError`。
- **測試證據**：`ruff` 0 錯、`test_twin_scout_verdict.py` **`56 passed in 0.73s`（`Exit 0`）**，含真實 `env -i PATH=/usr/bin:/bin HOME=/tmp python scripts/init_db.py` subprocess 回歸測試（`returncode=1`、無 `ModuleNotFoundError`、由 `missing_target:SUPABASE_DB_SESSION_URL` 阻擋）。
- **未執行項**：本機 Docker daemon 與 Supabase CLI 尚未備妥，4 支寫入型 YAML 劇本維持未執行；正式三輪五角色需在最終部署版本對齊後執行並封存，故維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:18 `58ea2900` 兩條工作線最終驗收

- **工作線一（正式唯讀驗收，`scout=frontend=api=58ea2900 VERIFIED`，`EXPECTED_FRONTEND_SHA=58ea2900 EXPECTED_API_SHA=58ea2900`）**：
  - 公開 `smoke --public-only`：**`Exit 0`**（4 routes + 2 APIs, 0 broken images）。
  - 連續三輪正式五角色（全部封存於 `.twin/diagnostics/archive_58ea2900/`）：

| 輪次 | 報告路徑 | `MANAGER` | `ADMIN` | `SALES` | `MARKETING` | `AGENT` | 結果 / Exit |
|---|---|---:|---:|---:|---:|---|---|
| R1 | `.twin/diagnostics/archive_58ea2900/report_20261223_001539_071715.md` | `4,529 ms` | `2,790 ms` | PASS | `4,434 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R2 | `.twin/diagnostics/archive_58ea2900/report_20261223_001646_687612.md` | `4,772 ms` | `1,782 ms` | `2,278 ms` | `3,860 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |
| R3 | `.twin/diagnostics/archive_58ea2900/report_20261223_001748_264782.md` | `3,810 ms` | `2,627 ms` | `2,074 ms` | `3,033 ms` | PASS (`system_admin`, `188`) | **5/5 / Exit 0** |

- **工作線二（Docker / 本機隔離環境盤點）**：
  - Docker Client/Server `29.10.2`、Compose `v5.8.1`、目前 `0` 個運行中容器。
  - 既有映像檔：`archon-archon-server:latest` (5.58GB)、`archon-archon-agents:latest` (1.97GB)、`archon-archon-mcp:latest` (1.99GB)、`archon-enduser-frontend:latest` (1.56GB)、`archon-archon-frontend:latest` (1.38GB)、`pgvector/pgvector:pg16` (621MB)、`ollama/ollama:latest` (10.6GB)、`alpine:latest` (13MB)。
  - **缺口**：`supabase CLI` 未安裝、`supabase/config.toml` 不存在、缺乏 `GoTrue`（Auth）與 `PostgREST` 映像檔，故 4 支寫入型 YAML 劇本（`marketing_chat.yaml`、`fanout_executive_summary.yaml`、`charlie_approval_guard.yaml`、`david_rbac_matrix.yaml`）維持 **`BLOCKED`**（禁止動用正式 DB）。
- **結案邊界**：原始 `P0.1-A`～`P0.1-E` 已全部接線並以 **`58ea2900` 連續三輪 `5/5 / Exit 0`（15/15）** 驗收通過；`P0.1-F` 防護已完成 SSOT 抽離與 CLI 回歸，僅剩 4 支寫入型劇本因缺少本機 Supabase Auth / PostgREST 標記 **`BLOCKED`**，維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:24 `P0.1-F` YAML Hook 契約與隔離順序修復

- **Git 實證**：`e9ac5629` 封存並由 `87ad04e5` 刪除 `scripts/setup_personas.py`；`91a71f89` 重構 `scheduler/jobs/business.py` 為 `sentinel_patrol.py` 與 `report_service.generate_daily_executive_summary()`。
- **修復**：移除 3 支 YAML 中指向已刪除模組的失效 `before_auth` hook（不復活舊版 `setup_personas.py`）；`scripts/twin_scout.py` 將 `check_isolation_targets()` 移至 `initialize_services()` **之前**，隔離失敗時僅寫本機診斷（`local_report=True`）、不初始化 Credential/Prompt Service、不寫 `archon_logs`、不發 Telegram、回傳 `Exit 1`。
- **測試證據**：新增自動探索 `python/tests/server/test_twin_scenarios_contracts.py`；RED **`4 failed, 2 passed`** → GREEN **`62 passed in 0.70s`（`Exit 0`）**（含 `test_twin_scout_verdict.py` 與 `ruff` 0 錯）。
- **剩餘阻塞**：需額外安裝 Supabase CLI 與下載 GoTrue (Auth) / PostgREST 映像檔以建置本機隔離環境，再執行 4 支寫入型 YAML 劇本。維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:36 `P0.1-F` 本機隔離 Supabase 建置、Migrations/Seed 與資源紀錄

- **已恢復真實 Hook**：`fanout_executive_summary.yaml` 恢復指向 `src.server.services.report_service` / `report_service.generate_daily_executive_summary`（`twin_scout.py` 與 `test_twin_scenarios_contracts.py` 支援 dotted attribute 解析，`ruff` 0 錯、`6 passed in 0.40s`）。
- **本機隔離 Supabase CLI `3.7.0` 已建置並實測通過**：
  - `supabase init --force && supabase start -x studio,imgproxy,inbucket,mailpit,logflare,vector,supavisor,edge-runtime` → **`Exit 0`**（`127.0.0.1:54321` API / `127.0.0.1:54322` Postgres + GoTrue Auth + PostgREST + Kong + Storage）。
  - 啟用 `vector`、`pg_trgm`、`uuid-ossp` 後執行 `scripts/init_db.py`（通過 `isolation_guard`，使用 local demo key，零正式金鑰/DB）→ **`Exit 0`**。
  - 實測隔離 DB 資料筆數：`profiles=10`、`archon_tasks=2`、`archon_projects=2`、`blog_posts=9`、`archon_roles_permissions=6`、`auth.users=1`（需 `PYTHONPATH=python` 以啟用 `sync_auth_users` 同步其餘測試帳號）。
- **資源紀錄（M5 24GB）**：
  - 磁碟可用空間：安裝前 `599 GiB` → 啟動後 `594 GiB`（約 +`5 GiB`）。
  - 7 個 Supabase 容器總記憶體：約 **`~622 MiB`**（`pg_meta 109.1M`, `storage 84.3M`, `rest 4.5M`, `realtime 223.9M`, `auth 9.7M`, `kong 99.9M`, `db 100.5M`）。
  - 測試後已執行 `supabase stop` 釋放全部專用容器記憶體（未刪除既有 volume、未啟動 Ollama）。
- **尚未執行項目**：4 支寫入型 YAML Scenario 端對端瀏覽器實跑（需以隔離 Auth 帳號同步 + 隔離 API/FE 啟動後依序執行），故維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:48 `P0.1-F` Selector / 明文密碼清理與本機 Auth 同步

- **YAML 修正**：
  - `fanout_executive_summary.yaml`：恢復真實 `report_service.generate_daily_executive_summary` hook，並將過時 `div.task-card:has-text("Daily Report")` 改為真實 `ListView` 選擇器 `li[role="button"]:has-text("[Daily] Executive Summary")`。
  - 4 支寫入型 YAML 全面移除明文密碼，改用 `password_env: "TWIN_SCOUT_PASSWORD"`。
- **本機隔離 GoTrue Auth 同步實證**：
  - 重啟既有本機 Supabase（無 `--force`、保留 volume）並以 `PYTHONPATH=python` + local demo keys 執行 `scripts/init_db.py` → **`Exit 0`**。
  - 實測 4 位人類測試帳號（`admin=system_admin`、`alice=sales`、`bob=marketing`、`charlie=manager`）皆已寫入 `auth.users`（`in_auth=t`）；`archondevbot@archon.ai` 維持排除於 Auth（`in_auth=f`）。
  - **新發現待修**：`init_db.py` 的 ID 對齊步驟回報 `Auth ID not found`，導致 4 位人類帳號 `profiles.id != auth.users.id`（`ids_match=f`）；需在啟動隔離 API/FE 實跑 4 支 Scenario 前先修正該對齊邏輯。
- **資源清理**：已執行 `supabase stop` 停止專用容器釋放記憶體。
- **狀態**：`P0.1-A`～`P0.1-E` 維持 `58ea2900` 三輪 `5/5 / Exit 0`；`P0.1-F` 4 支寫入型 Scenario 端對端實跑尚未完成，維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:59 `init_db.py` 回傳契約修復與實庫外鍵盤點

- **修復**：`create_user_by_admin()` 實際回傳 `dict`（`UserProfileDictDTO`），已移除錯誤的 `isinstance(created, tuple)` 檢查（無雙格式相容層）；缺 `id` 或缺 `HAS_SERVER_DEPS` 均立即拋出 `RuntimeError`（不得假成功）。
- **獨立測試**：新增 `python/tests/server/test_init_db_auth_sync.py`；RED **`3 failed, 2 passed`** → GREEN **`5 passed in 0.06s`（`Exit 0`）**（`ruff` 0 錯）。
- **本機隔離 DB 外鍵實證**：查詢 `pg_constraint` 確認引用 `public.profiles(id)` 的外鍵僅有 **1 筆**：`fk_archon_tasks_assignee`（`archon_tasks.assignee_id`，`ON UPDATE NO ACTION`、`ON DELETE SET NULL`）。
- **清理**：已執行 `supabase stop` 停止專用容器釋放記憶體。
- **尚未完成**：`profiles.id` 與 `auth.users.id` 實庫對齊、隔離 API/FE 啟動及 4 支寫入型 Scenario 端對端實跑，維持 `[ ] P0.1` 未勾選。

### 2026-12-23 00:54 `init_db.py` Auth 同步硬化（無吞錯、無固定密碼、無 Token 輸出）

- `_find_auth_id()` 移除 `except Exception: return None`，改為區分 SDK 回傳格式錯誤、空清單、重複帳號與例外直拋。
- `sync_auth_users()` 使用環境變數（讀取 `TWIN_SCOUT_PASSWORD`），重用 `create_user_by_admin()` 回傳 ID，任一帳號同步或 ID 對齊失敗時拋錯回滾並回傳非零 Exit Code。
- `_fix_id_mismatch()` 移除靜默吞錯；`print_dev_token()` 移除含 Access Token 的 stdout 輸出。
- 驗證：`ruff` 0 錯、`test_twin_scout_verdict.py` + `test_twin_scenarios_contracts.py` → **`62 passed in 0.70s`（`Exit 0`）**。
- **尚未完成**：本機隔離 DB 外鍵盤點、`profiles.id = auth.users.id` 實際重跑對齊、隔離 API/FE 啟動及 4 支寫入型 Scenario 端對端實跑；維持 `[ ] P0.1` 未勾選。

### P0.1 驗收紀錄（02a99fdd → 8f7bd66e）

- 基準僅抽取實際判定式執行，Critical Failure 在兩條分支被歸成功，3 匹配 13。候選版由 Verdict 傳遞至報告、診斷參數、CLI 與 simulator。診斷寫入在測試使用 AsyncMock，不能證明正式 DB 已寫入。
- 獨立程序以記憶體副本將 aggregate 的全員成功條件替換成只查名單完整，timeout 測項因未拋 SystemExit 失敗（退出 1）。原檔重跑 19 passed、6 warnings、0 skipped。首次測得 6.11 Sentinel 失敗，修正兩個 lifecycle 讀取設定的 patch 位置並增加回傳值斷言，未修改正式評分。
- enduser-ui-fe 共 26 檔 84 passed，tsc、指定 Python 檔 Ruff、diff --check 通過。未跑全後端或 archon-ui-main。隔離 Chromium 對本機測試 DOM 接受 0 和 3、拒絕 13；YAML 等待 h1 成功，等待不存在的 h2 失敗。未執行會寫資料的角色劇本。
- 公開 smoke 獨立執行退出 0，四頁兩 API，未見破圖。合併測試曾沿用暫存 file URL 失敗，該次不列為正式結果。只確認當時公開環境可用，未部署或確認線上 SHA。正式 audit（補齊本機 `.env` 後）實跑仍退出 1（報告 `.twin/diagnostics/report_20261221_181748_830187.md`，已寫入 `archon_logs` ALERT）：
  - Charlie / David 已進入 System Health 檢查，5 秒內未見預期文字 `6 registered system entities`。報告未記錄實際顯示值或 API 回應，不能判定實際數量。
  - Alice / Bob 在指標檢查階段未找到 `scout-qualified` / `scout-published`。尚未取得 Vercel 部署 SHA；版本差異、角色可見性和資料請求失敗都需排查。離開登入頁不等同已核對角色。
  - `archondevbot@archon.ai`：`window.location.hash !== "#/auth"` 等待逾時（30000ms，未能確認是否為密碼不符或前端登入阻塞）。
  - 不得把密碼寫入 PRP。驗收前保持 P0.1 未勾選。
- audit 與 action 使用獨立瀏覽器環境。scenario 移除固定業務回應，必須確認隔離目標後再執行有寫入的流程。需要視覺判讀的劇本在缺判讀服務時會失敗。smoke 的 --public-only 不查 DB 或發送通知。

### P0.1 修正順序與防回歸條件（歷史分解，最新驗收見第 10 節）

先做 A、B，保存原始失敗證據後再修 C–E，最後由 F 分環境驗收。沿用現有 Verdict、PageObserver（單一監聽器，已移除舊 `observe_errors`）、finish 和測試入口。

#### P0.1-A/B 證據完整性實跑結果（`report_20261221_184929_087852.md`，`Exit 1`）
- **版本證據**：`scout=56395e0b dirty=true digest=dc029aaf81e1 frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED (frontend_sha_unknown, api_sha_unknown)`。
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **17 passed**（涵蓋 `API 500`、`API 200 DOM_NOT_RENDERED`、`PENDING`、`NOT_SENT`、`ABORTED`、`auth 400`、合法 `0` 與去敏防洩漏）。
- **五角色實際生命週期**：
  - `MANAGER`（`/admin`）：`supabase_auth:POST 200 (790ms)`、`supabase_rest:GET 200 /rest/v1/profiles (151ms, 224ms)`；`/api/sse/tasks` 曾 `ABORTED (60ms)` 後 `200 (220ms)`；**`/api/stats/system-overview` 為 `PENDING`**（同批 `/api/tasks`、`/api/projects`、`/api/admin/users`、`/api/admin/rbac/matrix`、`/api/auth/permissions`、`/api/stats/ai-usage` 皆仍在 `PENDING`）。
  - `ADMIN`（`/admin`）：`supabase_auth:POST 200 (229ms)`、`supabase_rest:GET 200 /rest/v1/profiles (144ms, 226ms)`；`/api/sse/tasks` 曾 `ABORTED (49ms)`；**`/api/stats/system-overview` 為 `PENDING`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects`、`/api/admin/users`、`/api/system/prompts`、`/api/stats/ai-usage`、`/api/system/logs/connectivity` 皆仍在 `PENDING`）。
  - `SALES`（`/dashboard`）：`supabase_auth:POST 200 (225ms)`、`supabase_rest:GET 200 /rest/v1/profiles (187ms, 458ms)`；**`/api/marketing/leads` 為 `NOT_SENT`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects` 仍在 `PENDING`）。
  - `MARKETING`（`/dashboard`）：`supabase_auth:POST 200 (238ms)`、`supabase_rest:GET 200 /rest/v1/profiles (94ms, 175ms)`；**`/api/blogs` 為 `NOT_SENT`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects` 仍在 `PENDING`）。
  - `AGENT`（`/auth`）：`stage=login_submit`；**`supabase_auth:POST 400 /auth/v1/token (201ms)`**，確認為 Supabase Auth 回傳 HTTP 400（而非前端導頁逾時）。
- **結論**：前次報告 `api_seen=[]` 的根因是請求仍在 `PENDING` 尚未回應。所有密碼、Token、Cookie 與 query string 均已去敏，未延長任何 Timeout 或降低斷言。

#### P0.1-B 根因分流結果（`2026-12-21 18:53–18:57 CST`，`report_20261221_185709_207440.md`，`Exit 1`）
- **版本證據**：`scout=a980706a dirty=true digest=c349a80877bb frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED`。
- **HF 運行狀態與排程落差（未自動喚醒、未硬編碼時段）**：
  - `2026-12-21 18:53:28 CST`（`10:53:28 UTC`）實查 HF API：`chiawei6/myrmidon` 為 **`RUNNING`**（`domains: READY`，`sha: 4f1e7db8bc1875efabd48992ac315c4bf5932c6a`），`/health` 回 `200`（`0.671s`）。
  - GitHub Actions（`info-vin/Archon`）：`hf-restart.yml` 今日於 `2026-12-21T02:12:51Z`（`10:12:51 CST`）執行成功；**`hf-pause.yml` 最近一次排程停在 `2026-11-19T18:18:21Z`**。
  - **排程設定不一致**：`hf-pause.yml` 為 `17:19 CST`、`hf-restart.yml` 為 `07:21 CST`；`python/src/server/services/scheduler/jobs/patrol.py` 的 `is_hf_awake()` 預設為 `17:58 ~ 07:20 CST`。
  - 結論：**連續失敗並非 HF 休眠造成**，而是 HF `RUNNING` 狀態下受測 `/api/*` REST 端點於 5s 內均未回應。
- **前端載入依賴確認（未修改業務邏輯）**：
  - `DashboardPage.tsx`（L64–L73）在 `isLoading && sortedTasks.length === 0` 時提前回傳 Loading，`<RolePipelineBar />`（L205）要等 `useDashboardLogic.ts`（L59）的 `Promise.all([getTasks, getProjects, getEmployees])` 全部完成才會掛載，因此 `SALES` / `MARKETING` 的 `/api/marketing/leads` 與 `/api/blogs` 維持 `NOT_SENT`。
  - `RolePipelineBar.tsx`（L69）內部使用 `Promise.allSettled(tasks)`（但 `.catch(() => undefined)` 靜默吞錯，留待 P0.1-E）。
  - `SystemHealthDashboard.tsx`（L42–L48）使用 `Promise.all` 包覆 5 個 `safeFetch`（`overview`, `ai`, `logs`, `xp`, `recent`），全部完成後才關閉 Loading 顯示 `registered system entities`。
- **`elapsed_ms` 實測耗時（沿用 `PageObserver.pending_summary()` `started_at`）**：
  - `MANAGER`（`/admin`）：`/api/tasks (5035ms)`、`/api/projects (5034ms)`、`/api/admin/users (5034ms, 5027ms)`、`/api/admin/rbac/matrix (5027ms)`、`/api/auth/permissions (5027ms)`、`/api/stats/system-overview (5003ms)`、`/api/stats/ai-usage (5003ms)` 均 `PENDING`。
  - `ADMIN`（`/admin`）：`/api/sse/tasks (5170ms)`、`/api/tasks (5033ms)`、`/api/projects (5033ms)`、`/api/admin/users (5033ms)`、`/api/system/prompts (5033ms)`、`/api/stats/system-overview (5004ms)`、`/api/stats/ai-usage (5004ms)`、`/api/system/logs/connectivity (5004ms)` 均 `PENDING`。
  - `SALES` / `MARKETING`（`/dashboard`）：各自發出重複的 `/api/tasks (5001ms, 5000ms)` 與 `/api/projects (5001ms, 5000ms)` 及 `/api/sse/tasks (5299ms / 5264ms)` 均 `PENDING`；`/api/marketing/leads` 與 `/api/blogs` 因此為 `NOT_SENT`。
  - `AGENT`（`/auth`）：`supabase_auth:POST 400 /auth/v1/token (171ms)` 且 `/api/sse/tasks` 在登入頁仍 `PENDING (29827ms)`。**已獨立列入 P0.1-C，不猜測密碼錯誤。**
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **17 passed**（含 `pending_summary()` `elapsed_ms` 斷言）。

| 待辦 | 修改位置與做法 | 必須攔截的反例和相鄰功能 |
|---|---|---|
| [ ] A 先辨識受測版本 | 已補 `probe_versions`（含 `git_dirty`、`scout_digest`），未知阻擋簽核。尚待前端/API 端點提供實際建置 SHA。 | 故意使用缺新版指標的舊前端，應報版本不符。版本未知可做診斷，但不得簽核。不可從本機 ahead 數推論線上版本。 |
| [x] B 保存第一個失敗 | 已統一為單一 `PageObserver`（覆蓋 `request`/`response`/`requestfailed`/`pending`/`aborted` 及 Supabase Auth/REST + Archon API），區分 `NOT_SENT`/`PENDING`/`FAILED`/`SUCCEEDED`/`DOM_NOT_RENDERED`。 | 注入 API 500、API 200 缺 DOM、PENDING、NOT_SENT、ABORTED、Auth 400、合法 0 及去敏防洩漏皆已通過 17 項回歸測試。 |
| [ ] C 核對登入身分 | audit 和 YAML auth 共用登入完成判定，以既有登入回應及目前使用者資料核對帳號與角色。每個測試身分從執行環境取設定，先確定 DevBot 是否允許互動登入。 | 導向成功但身分錯誤、登入被拒、仍停留登入頁須分別報錯。不能自動略過 DevBot 或推定密碼錯誤。 |
| [ ] D 核對管理頁 | Charlie、David 取該頁實際 GET /api/stats/system-overview 回應。先驗 HTTP、schema、業務狀態，再比 active_agents 全部筆數與註冊數、active 子集與活動數。另以受測後端同版本註冊來源核對 ID 集合，避免 UI 與 API 同錯。 | stats_api.py 例外可能回 200、unknown、空陣列，應判失敗。合法零值、同數量但不同 ID、3 對 13 分開驗。不可硬填 6 或只核對字串。 |
| [ ] E 核對兩條業務管線 | RolePipelineBar.tsx 的 leads、visit logs、blogs 分別呈現載入、合法空態、錯誤及重試；沿用現有 API。Scout 依角色、篩選與分頁比對同一次 UI 請求及指標；資料庫對帳使用相同範圍。 | Alice 拜訪紀錄失敗不應隱藏有效商機；Bob 文章讀取失敗不得顯示為零。必要 API 失敗、無權限隱藏及預期空陣列各自驗證。 |
| [ ] F 分環境結案 | 擴充 python/tests/server/test_twin_scout_verdict.py 與現有前端合約測試，接入 dev-twins-pr-checks.yml。隔離環境重現、修正、刻意撤回 B、還原後重跑。再以版本可追溯的正式環境執行五角色唯讀稽核。 | CI 需留反例失敗與恢復成功證據。正式 5/5、無必要項跳過、報告與診斷一致、退出 0 才勾選。公開 smoke 或本機通過不能替代正式驗收。 |

#### P0.1-B1～B4 細項優先順序（基準 `7bccfaba`）

| 編號 | 工作 | 優先級 | 狀態 |
|---|---|---|---|
| P0.1-B1 | 確認前端實際 API 目的地（記錄去識別化 destination hostname、method、path、resource_type） | P0 | 已驗證：Vercel 正式建置直連 `chiawei6-myrmidon.hf.space` 與 `wnfvkubtvjiggovrymwz.supabase.co` |
| P0.1-B2 | 區分瀏覽器排隊、連線、等待回應及下載（`request` / `response` headers / `requestfinished` / `requestfailed` + `timing`） | P0 | 已驗證：Supabase Auth/REST 均完成 `requestfinished`（`wait_ms=71–802`, `download_ms=29–71`）；所有 Archon REST API 於 5000–5038ms 均未收到回應標頭 |
| P0.1-B3 | SSE 與一般 REST 分開觀測（獨立記錄 `/api/sse/*` 連線建立、HTTP 回應與 welcome event） | P0 | 已驗證：`MANAGER` SSE 收到 `200 (225ms)` 與 `welcome=True`；其餘 4 角色 SSE `welcome=False`；登入頁 `/#/auth` 即開 SSE 且 `AGENT` 停留 `29833ms` |
| P0.1-B4 | 查明 `tasks`、`projects` 重複請求來源（重複掛載、`user` dependency 或 Scout 二次導航） | P0 | 已觀察到重複，觸發來源待驗證。四角色各有兩次 profiles，耗時差不能證明觸發順序。MANAGER 的 admin/users 須獨立追蹤。 |
| P0.1-C | AGENT Auth 400 與角色驗證（禁止猜測密碼） | P0 | `AGENT` 已確認依 `b9cd6aaf` 刻意排除出 `auth.users`（`scripts/init_db.py`），已改為非互動驗證（`verify_agent_account_non_interactive`） |
| P0.1-D | API、DOM、註冊資料對帳 | P0 | 已接線，見第 2 節 |
| P0.1-E | 解決前端載入耦合及靜默吞錯 | P0 | 已接線，見第 2 節 |
| P0.1-F | 完整回歸與正式驗收 | P0 | 隔離劇本 3/4，見第 10 節 |

#### 部署前驗收順序（先解決 SHA 簽核，再處理 payload）

| 編號 | 工作 | 驗收條件 | 狀態 |
|---|---|---|---|
| P0.1-A1 | 部署 SHA 契約 | 兩端來源版本可追溯（後端 `/health` 讀 `ARCHON_BUILD_SHA`、`deploy_to_hf.sh` 注入；前端 `vite.config.ts` 產出 `/version.json`） | 進行中 |
| P0.1-A2 | 防止錯誤簽核 | 未知、錯誤格式（非 7–40 碼 hex）、錯版均被 `probe_versions` 阻擋（`version_ok=False`） | 進行中 |
| P0.1-F1 | 回歸缺陷追蹤 | 每項修復具備修復前失敗及修復後通過證據 | 待辦 |
| P1 | Tasks payload 瘦身 | 同批資料比較 bytes、耗時及完整性 | 待辦 |
| P1 | 跨功能回歸 | 列表、詳細、編輯、MCP 全部驗證 | 待辦 |

#### P0.1-B1～B4 實跑證據（`2026-12-21 19:03:55 CST`，`report_20261221_190355_724535.md`，`Exit 1`）
- **版本證據**：`scout=7bccfaba dirty=true digest=f26fb5d1a090 frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED`。
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **18 passed**（新增 SSE/REST 分離、`welcome` 與 `requestfinished` timing 測試）。
- **目的地與耗時**：
  - `MANAGER`：`GET /api/tasks (5032ms)`, `/api/projects (5032ms)`, `/api/admin/users (5032ms, 5031ms)`, `/api/admin/rbac/matrix (5031ms)`, `/api/auth/permissions (5031ms)`, `/api/stats/system-overview (5003ms)`, `/api/stats/ai-usage (5003ms)`, `/api/system/logs/connectivity (5003ms)`, `/api/stats/agent-xp (5003ms)` 皆為 `archon_api@chiawei6-myrmidon.hf.space` `PENDING`；`sse=(welcome=True, aborted=1, 200 in 225ms)`。
  - `ADMIN`：9 筆 `archon_api@chiawei6-myrmidon.hf.space` 皆 `PENDING (5004–5038ms)`；`sse=(welcome=False, aborted=1, pending 5132ms)`。
  - `SALES` / `MARKETING`：重複 `GET /api/tasks (5001ms, 5000ms)` 與 `/api/projects (5001ms, 5000ms)` 皆 `PENDING`；`/api/marketing/leads` 與 `/api/blogs` 維持 `NOT_SENT`；`sse=(welcome=False, aborted=1)`。
  - `AGENT`：`supabase_auth@wnfvkubtvjiggovrymwz.supabase.co:POST[fetch] 400 /auth/v1/token (165ms) timing={'wait_ms': 107, 'download_ms': 56}`（獨立保留給 P0.1-C）；`sse=(welcome=False, aborted=1, pending 29833ms)`。
- **未修改任何前後端業務邏輯、未放寬任何 Timeout/斷言。**
**HF 日誌對帳（未結案）**

讀取 Space 的 logs/run 串流兩次，均為 HTTP 200，取得 690 行後讀取逾時。第二次以每行首個日期時間比對 2026-12-21 11:02:40–11:03:55 UTC，8 行符合，其中 1 行含 /api/。全部 690 行均未匹配 /api/tasks、/api/projects、/api/stats/system-overview。串流未保證涵蓋所有入口事件，不能判定 FastAPI 未收到請求。Scout 的 welcome 取自 console 字串，不能代表 REST 成功。

**下一輪驗證**

1. 同版同角色比較登入後自然導覽與 Scout 額外 goto。記錄掛載次數、SIGNED_IN 的 syncIdentity 與 login 的 setUser、物件參考是否變動、effect 與請求開始順序。逐一隔離變因，驗證切換帳號、角色或專案仍會刷新。
2. 對照瀏覽器 OPTIONS、GET 與服務端入口、回應開始、完成事件。優先沿用既有 request ID，缺少關聯證據時維持未判定。禁止記錄 token 或請求本文。

**受控 A/B 實驗與 HF 直接探測證據（`2026-12-21 19:17 CST`，未修改業務邏輯）**

- **直接 `curl` 探測 `https://chiawei6-myrmidon.hf.space`（不經瀏覽器）**：
  - `OPTIONS /api/tasks`：`HTTP/2 200`，`access-control-allow-origin: https://archon-enduser.vercel.app`（非 CORS 阻擋）。
  - `GET /api/tasks`（未帶憑證）：`401`，`time_starttransfer=8.426s`。
  - `GET /api/stats/system-overview`（未帶憑證）：`401`，`time_starttransfer=0.648s`。
- **Arm A（自然登入 `extra_goto=False`，`alice@archon.com`，觀察 12s）**：
  - `1963ms`：`GET /rest/v1/profiles` **同時發出 2 次**（`useAuth.tsx` `SIGNED_IN → syncIdentity()` 與 `login()` 雙路徑，且 `login()` 切換 `loading` 會卸載重掛 `children`）。
  - `2126ms`：第 1 筆 `profiles` 200 → `2136ms` `NAV /dashboard` → **`2165ms` `GET /api/tasks` + `GET /api/projects`（第 1 批）**。
  - `2254ms`：第 2 筆 `profiles` 200 → **`2256ms` `GET /api/tasks` + `GET /api/projects`（第 2 批，相隔 2ms）**。
  - `9330ms`：`projects` 200（`7165ms`）；`9546ms`：`tasks` 200（`DONE 9996ms`，`7831ms`）。
  - `10047ms`：`<RolePipelineBar />` 才掛載並發出 `GET /api/marketing/leads` 與 `GET /api/visit-logs`。
  - `11593ms`：第 2 批 `projects` 200（`9337ms`）。
- **Arm B（Scout 額外 `goto /#/dashboard`，`extra_goto=True`，觀察 12s）**：
  - `904ms`：`GET /rest/v1/profiles` 同時發出 2 次，分別於 `1020ms`、`1093ms` 完成（均早於 `1109ms` `/dashboard` 掛載完成），該次僅發出 **1 批** `tasks`/`projects`（`1111ms`）。
  - `7345ms`：SSE 200（`6319ms`）；`7349ms`：`tasks`/`projects` 200（`DONE 7988–8004ms`，`6877–6893ms`）。
  - `8047ms`：發出 `GET /api/marketing/leads` 與 `GET /api/visit-logs` → `12263–12509ms` **均回 `200`（`4461–4462ms`）**。
- **本輪證實的事實（不含推論）**：
  - 重複 `tasks`/`projects` 在 **Arm A（無額外 `goto`）** 已完整重現，直接與第 2 筆 `profiles` 200 相隔 2ms 觸發；並非 Scout 額外導航造成。
  - 受測 `archon_api` 端點**實際可回 `HTTP 200`**，但本輪回應耗時達 `4.5–9.3s`（未認證 `401 /api/tasks` 亦達 `8.426s`），加上 `DashboardPage` 需等 `Promise.all` 完成才發出 `marketing/leads`（`t=8.0–10.0s`），因此 5000ms Playwright 斷言會於回應抵達前截斷。
  - 未修改 `user` dependency、未延長 Timeout、未重構 SSE；`MANAGER` `/api/admin/users` 重複、FastAPI 單一端點高延遲成因（如 `401 /api/tasks` 耗時 8.4s）與 `AGENT` Auth 400（P0.1-C）仍待各自排查。


從專案根目錄重跑本次主要檢查：

```bash
python/.venv/bin/python -m pytest python/tests/server/test_phase_6_11_contracts.py python/tests/server/test_phase_7_1_route_parity.py python/tests/server/test_twin_scout_verdict.py -q -o addopts= --tb=short
pnpm --dir enduser-ui-fe run test:unit
pnpm --dir enduser-ui-fe exec tsc --noEmit
python/.venv/bin/ruff check scripts/twin_scout.py scripts/simulator_runner.py python/tests/server/test_twin_scout_verdict.py python/tests/server/test_phase_6_11_contracts.py
python/.venv/bin/python scripts/twin_scout.py --mode smoke --public-only
```

## 3. 近 30 天補丁追溯與共同驗收（P0）

台北 11/22 00:00 到 12/21 當前 02a99fdd。以下指令列出非合併提交及涉及檔案。215 筆中 54 筆主旨以 fix: 或 fix( 起頭，25.1%。PRPs/ 內 190 個不同 Markdown 路徑含封存移動。以下按風險抽查，未逐份完成驗證。fix 可能是既有缺陷、整合或需求變更，不能據此判定回歸率、造假或是哪個模型造成。

```bash
git log --since='2026-11-22 00:00:00 +0800' --until='2026-12-21 23:59:59 +0800' --no-merges --format='@%h %s' --name-only 02a99fdd
git show 2cd747ea --stat
git show 800f96db --stat
```

| 歷史承諾及後續改動 | 現在能證明的事 | 每次同類改動必須補的證據 |
|---|---|---|
| [5.15](archive/phase_5.13_to_5.43/Phase_5.15_Bot_SSOT_and_A2A_Telegram_Gateway.md) ce66b78f → 441f0bcf → 88bdbdfa | PRP 記錄失效審批曾回 500，後續修復 | 正常、過期、重送各一次，核對回應及副作用次數 |
| [6.10](Phase_6.10_RBAC_Alignment_and_Frontend_Cleanup.md) 38530dcf → [6.11](Phase_6.11_Role_Alignment_Blog_Integrity_and_Report_Truth.md) 59719018 | 歷史上標題存在可能掩蓋內容 403；現有 test_phase_6_11_contracts.py 已有 TestClient 案例 | 四角色逐頁核對導覽、實際 API、資料或合法空態；拒絕案例不得改資料 |
| [7.1](Phase_7.1_Intelligent_SaaS_Architecture_and_Closure.md) 7068c750 → 2cd747ea | 後續修封面、照片卡同步、contacted 時間與 mocks | 同一 ID 從 Web 變更、重新整理、DB 回讀至 Telegram 最終狀態；同時檢查退修與禁止發布 |
| [7.2](Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md) bc906a22 → 800f96db → 02a99fdd | 已定位 PITCH_CONTEXT_FIELDS、leads_patrol 查詢及 enrichment 提早返回；三日無重複及 429 仍未勾 | 已有網站但缺聯絡資料、完整資料、失敗重送，追至 pitch 輸出；單次成功不能代替三日觀察 |

### 優先變更現有驗收入口，不新增平行驗收框架

以下為基準 02a99fdd 的歷史問題與驗收要求，P0.1 進度以上方紀錄為準。原反例在 scripts/twin_scout.py 的 inspect_and_analyze 例外分支。單一角色逾時會回傳 Critical Failure；若整份報告沒有 PARITY_MISMATCH，audit 的 final_type 仍會寫 WORKFLOW_SUCCESS（約第 306–308、614–624 行）。這是靜態可追溯的誤判路徑，尚未以瀏覽器重現。修正時讓每個角色回傳明確狀態和證據，報告文字只用於顯示。驗收需保留「其餘角色正常，僅一個角色逾時」的失敗輸出與非零退出碼。

1. **scripts/twin_scout.py** 的 audit 路徑使用通用 selector，取 body 前 1000 字，再以 all(d in txt for d in digits) 判定。預期 3 可被頁尾 13 滿足。總結未見 PARITY_MISMATCH 字串即寫 WORKFLOW_SUCCESS。改成逐角色、逐指標定位可見元件，等必要 API 完成，比對具名欄位與精確值。禁止用 LLM 自述決定通過。403/500、缺角色、持續載入、空報告或缺快照均不得綠燈。預期拒絕需獨立案例。以「標題存在但 API 失敗」「3 對 13」「缺一角色」作負例，保留合法零值及空態正例。必要項失敗或未執行須非零退出。
2. **python/tests/server/test_phase_7_1_route_parity.py** 目前首個測項掃 enduser-ui-fe/src/services/api/*.ts 內指定 callAPI 路徑。保留路徑比對，從既有 FastAPI route/OpenAPI 增補 method、必填 request/response 與錯誤碼，動態路徑無法解析需列未覆蓋。不要另維護一份手寫路由表。業務欄位沿用 lifecycle service、lead_triage、PITCH_CONTEXT_FIELDS，入庫和畫面結果各自比對。避免只斷言 mock 被呼叫。
3. **.github/workflows/dev-twins-pr-checks.yml** 的 frontend job 工作目錄為 enduser-ui-fe。涉及 archon-ui-main 時必須獨立列出其驗證結果，共用合約變更檢查兩者。Makefile 的 audit-qa 有兩個 UI 和快速後端測試，但跳過整合；phase_audit.py 離線或缺 token 時會跳過雲端。不得將這些綠燈寫成已部署或正式 E2E 已過。沿用既有 phase-audit 和 cross-container-preflight，依變更範圍補證據。

## 4. Mac mini 大量重複檔盤點（唯讀）

2026-12-22 第一階段完成。M5 私人目錄 ~/Archon-private/scan-20261222/ 保存 combined.py、combined.json 及首輪 Downloads.json。掛載為可寫 SMB，操作只讀，不走 AppleSSD 別名。以 Python 3.12 執行 combined.py，三目錄共 549 個一般檔、1,823,298,834 bytes，排除 57 項、0 錯誤。Desktop、Documents 各只有兩個隱藏項，無新增跨目錄群組。26 組 52 份，邏輯重複 49,702,816 bytes，8 組擴充屬性不同。Top 20 由群組摘要連回檔案清單，全部待審。第二輪重查 52 個不同卷內 ID、單連結、大小及時間，26 組 cmp 均相同；同大小異內容及缺檔反例分別退出 1、2。只確認資料內容，不推算可回收容量，不刪檔。

2026-12-21 Finder 已掛載三個 SMB 共享。AppleSSD、vin 均回報 180 GiB、已用 138 GiB、可用 42 GiB，兩入口的 Desktop、Documents、Downloads 目錄 ID 及修改時間吻合；只走 vin 一份。a 回報 53 GiB、已用 153 MiB，頂層只見隱藏系統項目。此為卷容量，並非個人檔案總量。第一階段只盤點選定使用者資料夾，排除系統、隱藏項、套件、VM 及同步中雲端根目錄。私人清單在 M5 專案外，不放入版本庫。

2026-12-21 17:21 使用者提供的 DualMac 截圖顯示 Mac mini (Late 2012)、macOS Catalina、2.3 GHz 四核心 Intel Core i7、16 GB 1600 MHz DDR3。啟動卷名為 AppleSSD，名稱不足以確認實體磁碟類型、數量或容量。截圖證實當時能看到桌面，未提供 SSH 或檔案共享位置。先從現有桌面讀取主機名稱、帳號短名、網路位址及掛載卷，再選定要比較的資料夾。

2026-12-21 約 17:16 台北時間，M5 的 /Volumes 未見 mini 共享卷，現有 SSH 設定未找到可辨識的 mini 別名。Bonjour 短時觀察未見 SMB、SSH、AFP 或螢幕共享公告，Mac-mini.local 與 Macmini.local 均無解析結果。無法據此判定關機。尚無 mini 磁碟、檔案量或可回收容量讀數。需要實際本機主機名稱或 IP、既有連線方式和指定根目錄。保持現行 macOS，不啟用分享、不裝套件、不寫索引到 mini、不更動或刪除來源。

1. 取得連線後先列機型、OS、RAM、磁碟格式、卷容量、已用與可用量。先選一個使用者資料夾。跳過系統、資源庫、Time Machine、照片圖庫、套件、Git 物件庫、雲端未下載項及符號連結，不跨卷。所有錯誤和排除數要入報告。
2. 以既有 SSH 在原機串流讀取或經現有唯讀掛載由 M5 處理。清單和續跑索引只放 M5 專案外。按卷、檔案 ID 合併硬連結；共享協定不提供可靠 ID 時列為待查。先依邏輯大小分組，只有同大小多檔才讀首尾樣本，再對候選逐檔串流 SHA-256，最後逐位元組比較。單一讀取工作起步，避免旋轉碟大量隨機尋道。檔名相同不代表內容一樣。
3. 比對前後重查大小、ID 與修改時間，過程變動、權限不足、讀取失敗列待查。分開標記資源分支、擴充屬性與標籤差異。相似照片、轉檔與不同版本不列完全相同。APFS clone、稀疏檔與快照可能共享區塊，報告只列邏輯重複量，不保證實際釋放空間。
4. 交付欄位為群組 ID、每份路徑、大小、校驗狀態、日期、保留理由、差異、例外。先列最大 20 組供選擇保留根目錄。原件、唯一備份和關聯檔優先保留；無明確保留規則一律待審。清理是獨立階段，待使用者確認清單後才可動檔。

## 5. 版本比對與資源配置

在 repo 根目錄可重現本次範圍。origin/main 與 HEAD 各有 83、3131 個獨有提交，不能把上游差異全部算成本輪工作。

```bash
git rev-list --left-right --count origin/main...02a99fdd
git log --oneline 3fc9fd83..02a99fdd
git diff --shortstat 3fc9fd83 02a99fdd
git diff --stat 3fc9fd83 02a99fdd -- python/src/server/api_routes python/src/mcp_server docker-compose.yml scripts/grok_vm_lead_harvester.py
git log -5 --oneline 02a99fdd -- scripts/rpi_run_harvester.sh scripts/grok_vm_lead_harvester.py
```

10 個提交共 49 檔、+1732/-1230，含非採集功能。第四行限定範圍只有 internal_api.py、internal_leads_api.py、grok_vm_lead_harvester.py，合計 +343/-40。另有服務層改動。基線選在 104 存活檢查實作前。

| 提交 | 對部署的影響 |
|---|---|
| 447571b9、8c1a33c0 | Ollama 已有獨立 profile，MCP 已支援模組篩選，沿用現有機制 |
| e83ce9f3 | 既有 Pi 批次逾時修正，保留 180 秒及 stderr |
| bc906a22 | 拆出 internal_leads_api 與 contact_verifier，Pi 依賴 HTTP 合約 |
| 8d85c5df | 新增下游觸發與閘道重試，須防止重送引起重複處理 |
| 02a99fdd | 分頁輪詢、遠端 existing-urls 與動態總量，Pi 需配合 API 版本 |

### 配置與容量

1. M5 24 GB 用 VS Code、遠端 Codex 做跨檔改動，工具在本機執行。4-bit 權重下限按參數數目 × 0.5 byte 計，8B 約 3.73 GiB、14B 約 6.52 GiB，另計量化資訊、KV cache 與執行緩衝。依使用者實測排除兩者。Docker Desktop 先設 4 CPU、6 GiB VM 上限。這是試行預算，建置和穩態分開量。觀察 15 分鐘編輯、熱載入與一次典型請求，記錄 docker stats、活動監視器記憶體壓力與前後 swap。若容器 OOM 且主機壓力綠色可調至 8 GiB。若持續黃紅或 swap 持續增加，先停 Agents、瀏覽器任務及不用的 UI。Dockerfile.server 內含 Chromium 和 ffmpeg，映像大小不能當作常駐 RAM。
2. Pi 4 8 GB 沿用 Debian arm64、原生 venv、單一 cron 和 flock。09:30 Asia/Taipei 跑 104，僅呼叫 HF internal leads API。既有 Phase 7.2 記錄為 Python 3.13.5，保留採集器最小依賴，勿將整套後端鎖檔裝上 Pi。ext4 保留權限 600 的 .env 與 venv。現有 exFAT SSD 不支援該 venv 建立時需要的符號連結。
3. Mac mini 維持現行系統、磁碟和排程。當前只做重複檔案唯讀盤點，不部署 Archon、Linux、常駐服務或新 cron。
4. iPad M2 僅在 01:00–06:30 評估選用的本機辨識工作，未證實回報前不開發 worker。不安排 Ollama、模型基準測試或本機推理部署。

### 容量與成本決策

### 實際工作負載與 coding 分工

以 committer 時間 Asia/Taipei 12/15 零時至 12/21 當下為準，按提交逐筆計數，同一檔跨提交重算。51 筆非合併提交中 27 筆動到至少五檔，6 筆同時碰 API 路由和 Service，0 筆改 python/src/mcp_server/。含文件，不能當成模型成功率、工時或單一作者產能。e8474704 的 MCP 相關範圍改的是 Compose。

```bash
git log --since='2026-12-15 00:00:00 +0800' --until='2026-12-21 23:59:59 +0800' --no-merges --format='@%h' --name-only 02a99fdd | awk '/^@/{c++} /^python\/src\/server\/api_routes/{a[c]=1} /^python\/src\/server\/services/{s[c]=1} /^python\/src\/mcp_server/{m[c]=1} NF && !/^@/{f[c]++} END{for(i=1;i<=c;i++){if(f[i]>=5)x++;if(a[i]&&s[i])y++;if(m[i])z++} print c,x+0,y+0,z+0}'
```

- [M5](https://support.apple.com/en-ie/125405) 10 CPU、10 GPU、153 GB/s。對每 token 讀一次完整稠密 4-bit 權重的單序列解碼，理想記憶體頻寬上界約 8B 38、14B 22、32B 9.6 token/s。未扣 KV、解量化、其他程式搶頻寬，也不代表理解能力。32B 光權重約 14.9 GiB，與用滿 6 GiB 的 VM 合計約 20.9 GiB，尚未含系統與 IDE。不要讓本機推理占用五小時以上的編輯時段。四機記憶體不能直接相加。
- 跨 API、DB、併發、重試語意的任務交遠端 Astra，預設中等推理，需要追多條錯誤路徑時再調高。固定格式、搜尋、差異統計用 rg、Git、Ruff，無須推理。窄範圍文案或單檔調整才評估較輕模型。沿用既有 CI，不在 mini 複製一套規則。
- Gemini 與 Codex 共用下方交付條件。只統計已發生的開發工作，記每個需求首次驗收結果、漏改的消費端、回修分鐘、實付費用和可取得的 token，不額外重跑模型競賽。

### 三種用量不要混算

本機 Archon 的 12/21 Codex session 在 16:20:51 台北時間的單次累計快照，29 次計量事件只取最後值。輸入 1,484,682，其中已快取 1,363,355（91.83%），未快取 121,327，輸出 11,123（含 reasoning 126），合計 1,495,805。包括討論及規劃，不代表五小時寫碼，也無法證實整段使用單一模型。未複製對話內容。每個功能一條對話，保留穩定前綴，用 git diff 路徑與必要函式取代整份 PRP 重貼。監看未快取輸入與輸出，避免只看總量。

1. [Plus / Codex](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits) 依帳戶實際共享額度、訂閱與加購計費。記錄開工、午間、收工的餘額與重置時間。每日額度消耗除以有效工時才能判斷能否撐五小時，另記同期 ChatGPT 使用。
2. 假設相同組合全部按 [Astra 標準短上下文 API](https://developers.openai.com/api/docs/models/gpt-6.3-astra) 計價，無額外寫入費，則 (121327×8 + 1363355×0.40 + 11123×40)/1e6 = US$1.961。全未快取約 US$12.322。這是單筆樣本的敏感度分析，不能列入 Plus 支出或推估整月。
3. Archon 業務端依 services/token_usage_service.py 和 config.token_pricing。未知模型可能套預設單價，cost_usd 是估值。Phase 7.2 歷史 20 筆產生 15 筆 ALICE_LEAD_DECISION 和 2 筆 ALICE_HYDE_BASELINE 用量紀錄，沒有實際 token 總量。14 天記錄內平日 155–185 次、週一 397 次、3 次 429。保留 1a8910d6、232f6728 的既有 lead_triage、A:B 後才 infer_need，在服務端查重後再取必要的 baseline。先核對 baseline 快取與模型版本，不另設 Pi、iPad 評分。以下為待執行唯讀查詢，正式帳單以供應商為準。

```sql
select (created_at at time zone 'Asia/Taipei')::date as day_tw,
       provider, model, context_type, count(*) as records,
       sum(input_tokens) as input_tokens, sum(output_tokens) as output_tokens,
       sum(cost_usd) as estimated_usd
from token_usage
where created_at >= (date_trunc('day', now() at time zone 'Asia/Taipei')
                     at time zone 'Asia/Taipei') - interval '13 days'
group by 1,2,3,4 order by 1 desc, 5 desc;
```

### iPad OCR 的去留條件（P3，未執行）

要回答的問題只有一個：最終 PNG 有沒有丟失原稿的關鍵字、數字、日期或截斷頁尾，而且這些問題是否逃過現有 HTML 檢查？不讀 mini 私人文件，不用 OCR 比對重複檔，不把 OCR 當成前端 E2E。

1. 先查歷史實際成品與對應輸入是否成對可得。來源為 python/src/server/services/system/briefing_renderer.py 的 BriefingDeckPayload、render_briefing_html 和 render_html_pages_to_pngs。只取對應版型確實顯示的欄位。已有 DOM 能抓到的 overflow、缺字、日期錯誤先在原渲染端解決。缺成對素材或沒有 PNG 特有失敗案例就暫停。
2. 提案取 12 張去識別原圖（Swiss、Editorial、BMC 各 4），涵蓋繁中長標題、中英混排、數字百分比及小字頁尾。另製 12 張已標記錯誤的副本，分別截尾、漏行、改數值或日期，各 4 張。輸入 payload 和人工確認的可見文字為答案，按區域對照，僅正規化空白，數字、正負號、日期須精確。禁止把 OCR 自己的輸出當答案。
3. 僅用已可用的本機文字辨識。逐張記漏報、誤報、每張秒數、人工覆核時間、中斷能否續作。先做前景，另記鎖屏後能否完成，不假定 [iPadOS 背景排程](https://developer.apple.com/documentation/BackgroundTasks/BGProcessingTask) 會準時。台北時間 01:00 前不啟動，06:20 停領，06:30 停止；無法確保截止就只做有人操作的短批次。
4. 進下一階段的提案門檻為 12 個注入缺陷全抓、12 張正常最多誤報 1 張、比既有 DOM 檢查多抓至少 1 個真實成品問題，且傳輸加覆核時間低於原人工時間。小樣本不能推算生產準確率。無增益即結案，雲端 token 節省先記 0。

### Pi 供電及網路

- Pi 使用有線乙太網路、DHCP 保留位址，電源備援涵蓋 Pi、SSD、交換器、路由器與光纖終端。UPS 可用 Wh 除以整組插座 W 才能估算續航。ISP 中斷要持續連線需第二 WAN，換 IP 時重建連線，不假設舊請求成功。優先保住已取得的資料。mini 掛機或 iPad 離線不得阻塞 Pi。

### 每月用電與增量成本

每月新增度數以各時段新增瓦數乘使用小時後加總，再除以 1000。按 [台電住宅非時間電價](https://www.taipower.com.tw/media/dhuhrppu/%E7%B0%A1%E8%A6%81%E9%9B%BB%E5%83%B9%E8%A1%A8.pdf?mediaDL=true#page=3) 與 [115 下半年決議](https://www.moea.gov.tw/Mns/populace/news/News.aspx?kind=1&menu_id=40&news_id=124874)，新增電費為加入設備後的分段費用減原費用。此方案凌晨無離峰優惠。家中電價方案尚未確認。

| 同型參考值 | 30 天情境 | kWh |
|---|---|---|
| [M5 14 測試](https://www.notebookcheck.net/Apple-MacBook-Pro-M5-2025-review-The-fastest-single-core-performance-in-the-world.1144391.0.html) 閒置平均 11.6 W／負載平均 51.1 W | 每天 5 小時 | 1.74／7.665 |
| [Pi 4 板端](https://www.raspberrypi.com/news/thermal-testing-raspberry-pi-4/) 2.62／7.01 W | 全天閒置／壓力測試 | 1.886／5.047 |
| [mini 2012 非 Server 款](https://support.apple.com/en-asia/103253) 11 W 待機、85 W CPU Max | 全天待機／每天 23h 待機加 1h CPU Max | 7.92／10.14 |
| [iPad 12.9 M2 測試](https://www.notebookcheck.net/Apple-iPad-Pro-12-9-2022-review-Apple-s-giant-tablet-now-runs-with-the-M2-SoC.671454.0.html) 負載 12.97／16.6 W | 每晚 5.5 小時 | 2.140／2.739 |

兩組參考點合計 13.69／25.59 度，非預測上下界。mini 每天少開 18 小時待機，若關機耗電忽略，最多省 5.94 度/月。M5 每多一小時/日增加 0.03 × 工作平均瓦數 度/月。連續七天分表記錄工作、閒置、睡眠和週邊，電池起訖電量相近，按實際天數折算。原本就會開機的開發設備只計新增差額。每件合格工作成本以額外雲端實付加額外電費除以成功件數，人工返工另記。

## 6. P1.1　隔離本機與正式排程

- python/src/server/config/config.py 加入嚴格布林 ARCHON_BACKGROUND_ENABLED。先在 HF 明設 true，Compose 開發預設 false。python/src/server/core/lifespan.py 同時控制 SchedulerService 和 worker_service 啟停，只清理成功初始化的元件。排程停用時 internal_leads_api.py 的 trigger-downstream 明確回 503。正式 HF 維持單副本、單 Uvicorn worker。python/start_all.sh 的 START_MCP、START_AGENTS 需依實際呼叫者核對後決定。
- docker-compose.yml 將 MCP 健康檢查的固定 8051 改讀容器 ARCHON_MCP_PORT，三個後端主機連接埠預設綁 127.0.0.1。Makefile 加 dev-core 只起 backend。原 make dev 同時啟動 agents 和前端。先確認開發 .env 全部指向隔離的 Supabase 和測試通知目的地，server 直接載入 .env，單改 ARCHON_ENV 無法隔離 DB。固定 container_name 與埠號限制同機同時啟動多份 checkout。
- 驗收要求本機熱載入兩次無排程補跑、無正式佇列消費。整合測試才用隔離 DB 開啟背景工作。正式切換失敗就停本機堆疊並回退該 PR。

日常命令在 repo 根目錄執行，已有舊容器先看 ps，啟動 backend 不會自動停掉先前啟動的其他 profile。

```bash
git switch -c feat/dev-core-isolation
docker compose --profile backend config --services
docker compose ps
docker compose --profile backend up -d --build archon-server
docker stats --no-stream archon-server archon-mcp
curl -fsS http://127.0.0.1:8181/health
```

以上 curl 使用預設埠。server 依賴 healthy MCP，兩者都掛載 python/src。API 由 uvicorn --reload 處理，MCP 變更後執行 docker compose restart archon-mcp。改依賴或 Dockerfile 才重新 build，改環境變數用 up -d 重建容器。需要 Agents 時將開發 .env 設 AGENTS_ENABLED=true 並執行 docker compose --profile backend --profile agents up -d --build。結束後停 archon-agents，恢復 false 並重新套用 backend。需要管理 UI 時另開終端執行 pnpm --dir archon-ui-main run dev。

## 7. P0.3　固定 Pi 版本和寫入位置

優先順序為先保全採集結果，再接 P2.1 的遠端回執，之後才自動重送。02a99fdd 的 harvest_jobs 用記憶體 collected 收整輪，run_harvester 隨後才送出。job104_client.py 的 search_jobs 部分例外會回 []，不能據此提交空頁。現有 15/30/45 秒退避只涵蓋指定閘道錯誤、ConnectError、RemoteProtocolError，不能跨程序復原。

1. 在既有 Job104Crawler 分離清單與詳情的交接點，傳輸失敗明確拋錯，成功空頁才標完成。先將清單鍵與頁進度一起落盤，每筆詳情取得並驗證 JobData 後即提交。保留 round-robin、CrawlerJobConfig 與既有節流；網路失敗保留未完成頁，403/429 停抓。查重端失聯則暫存清單待查，不把未知視為新職缺。
2. Pi 專用持久佇列選本機 ext4 SSD 上 SQLite 單寫者，交易內存採集項與進度，synchronous=FULL。現有 exFAT 只做輪替日誌。先備妥獨立 ext4 空間，禁止直接格式化現有資料碟。空間不足或掛載不符就停抓告警，tmpfs 僅能存暫時日誌。網路中斷可保住已提交項，回應尚未提交仍可能重抓。
3. 09:30 只新增一次採集任務，另以同一 runner 的補送模式每 15 分鐘處理到期項，沿用 flock。HF 無服務時等下個可用窗口。未實作 P2.1 前遇到 POST 回應不明先保留待對帳，不盲送。每批固定內容與 ID，伺服器持久回執逐項確認成功或業務拒絕才結案，不能靠 received/saved 差額推定。外部模型已扣費但本機未記帳的缺口仍需人工核對。
4. 隔離驗收情境包含抓到一半斷 WAN、HF 已寫入後丟回應、重啟 Pi、拔除資料碟。核對唯一項總數等於待處理、在途、已完成及明確失敗之和，沒有重複寫入或補送造成的重複觸發。以下三日觀察另計，不宣稱已通過。

- scripts/rpi_run_harvester.sh 移除每次 cron 的 fetch/reset，更新移到獨立部署步驟。將已驗證 SHA 的 sparse checkout 放到 ext4 releases/<sha>，以 current 符號連結切換，cron 改指 current/scripts/rpi_run_harvester.sh 並同步設定 HARVESTER_REPO_DIR。更新與 cron 共用鎖。保留上一版。停用 Python bytecode 寫入。SSD 掛載失敗時改用 /run 下預建、專屬且限額的 tmpfs 目錄，發出告警，禁止退回家目錄寫 log。正常 log 每日輪替、保留 7 份。OS 日誌與 swap 另查，不能宣稱零 SD 寫入。
- 先沿用單工、HARVESTER_BATCH_SIZE=10、HARVESTER_INGEST_TIMEOUT_SECS=180、HARVESTER_MAX_TOTAL_JOBS=20 做三日觀察，再升 50，最高 150。這是明確覆寫動態上限。歷史兩批 57.0、58.8 秒，150 筆線性估算光 ingest 約 14.5 分鐘，未含採集、活性檢查、重試。依實測完成時間決定是否升量。
- 在 scripts/grok_vm_lead_harvester.py 記錄 run_id、SHA、查重失敗、抓取、收到、寫入、拒絕、失敗原因、HTTP 狀態、耗時及下游結果。修正 existing-urls 查詢失敗回空集合的行為，無法確認的批次跳過並列入失敗。保留 104 封鎖停抓與 HF 閘道有限重試的區別。若出現 429，停止升量並查來源。連續三日無重複 URL 寫入、無新增 SalesBot 429、無漏報、已儲存批次確有下游處理才升量。

## 8. P2.1　跨檔合約與發布

1. 每次給遠端 Codex 一個垂直功能，要求先列路由、schema、Service、DB 約束、HTTP 呼叫者與 MCP 註冊點，再按同一個驗收案例修改。以現有 leads 為例，internal_api.py 掛載 internal_leads_api.py，後者呼叫 services/job_board_service.py。Pi 直接走 HTTP。只有 IDE 需要的操作才在 python/src/mcp_server/features 下加工具並核對 mcp_server.py 的 enabled/disabled 清單。
2. 查 migration 與實庫的唯一約束及既有重複資料。JobBoardService 目前先查再 insert，無法單靠預查保證併發去重。確認業務唯一鍵與租戶範圍後才補缺少的唯一索引。對同批重送以穩定 run_id + batch_id 記錄處理狀態及結果，成功重播回原結果，執行中不可再次呼叫 LLM。downstream 依 run_id 去重，保留部分批次成功也會觸發的語意。
3. 每個 PR 檢視 git diff --stat 與 git diff --check，按 .github/workflows/dev-twins-pr-checks.yml 執行相關檢查，重點為 python/tests/server/test_phase_5_23_leads_ingest.py、重送、逾時與停用排程。先確認 Pi 固定版本，再合併 dev/twins。deploy-hf.yml 對僅改 migration、PRPs 或 Markdown 的 push 會略過，SQL 需獨立套用並記錄。確認 HF build SHA 對應來源提交、健康及新端點契約後才切 Pi。回退順序為暫停 cron、切回上一版 Pi、必要時回退 HF，保留已寫入資料並對帳後才恢復。

## 9. 依據

2026-12-21 約 17:16 台北時間，透過 SSH 別名 pi4 讀取 uname -m、df -h / /mnt/ssd、free -h。架構 aarch64；根卷 /dev/mmcblk0p2 共 29 GiB，剩 21 GiB；/dev/sda3 已掛載 /mnt/ssd，共 239 GiB，已用 15 MiB；記憶體共 7.6 GiB，可用 7.2 GiB；swap 共 2 GiB，使用 0。僅代表當時可連線及容量，未核對採集結果或長時網路可用率。

Pi 歷史紀錄見 PRPs/Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md 第 2、4、5 節與 GEMINI.md。hf-restart.yml、hf-pause.yml 在 dev/twins 有排程，本機 origin/main 樹未見這兩檔，先查 Actions 最近成功時間再設定監控時段。

[Docker Desktop 支援範圍](https://docs.docker.com/desktop/setup/install/mac-install/) · [Mac mini](https://support.apple.com/en-mt/111926) · [Pi 4](https://pip-assets.raspberrypi.com/categories/545-raspberry-pi-4-model-b/documents/RP-008344-DS-7-raspberry-pi-4-product-brief.pdf) · [iPad Pro](https://support.apple.com/en-us/111841)

## 10. P0.1-F 隔離驗收與正式回歸證據（`2026-12-23`）

### 相關提交
- `671632bf`：`fix(init_db): align profile id safely with FK preservation and match GoTrue 422 message`
- `ce3f26de`：`fix(config): use override=False in load_dotenv so explicit env vars win`
- `2e942564`：`fix(p0.1-f): isolate supabase sub-client base_url, enforce step_timeout, align charlie approval flow`
- `45f5e6ef`：`test(p0.1-f): drop paid vision step in marketing_chat and add supervisor dispatch contract test`

### 分類結果（不混合計算通過率）
- **真實業務 E2E（本機隔離 Supabase `54321`/`54322` + API `18181` + UI `15173`，`3/4` 通過 `Exit 0`）**：
  - `david_rbac_matrix.yaml`：`WORKFLOW_SUCCESS`（`Exit 0`，實庫確認 `sales` 寫入 `task:read:all = t`，已還原）。
  - `fanout_executive_summary.yaml`：`WORKFLOW_SUCCESS`（`Exit 0`，實庫確認去重僅 1 筆 `80fb01eb-6379-4aec-9de0-bf5c12e62c0c` 由 `dispatched` → `done`）。
  - `charlie_approval_guard.yaml`：`WORKFLOW_SUCCESS`（`Exit 0`，`POST /api/marketing/approvals/blog/charlie-e2e-review-001/reject` `200`，DB `changes_requested` + `review_notes`，UI `Inbox Zero!`，測試後已刪除 `charlie-e2e-review-001`）。
  - 備註：前兩份成功報告因 `[Metabolism]` 輪替未留於頂層，已於後續建立 `.twin/diagnostics/archive_2e942564/` 保存正式回歸報告。
- **零 Token 契約 / 回歸測試（`12 passed in 0.58s`）**：
  - `python/tests/server/test_env_precedence.py`（2 passed）
  - `python/tests/server/test_client_manager_isolation.py`（1 passed，實證 `.storage` 不再覆寫 `postgrest.session.base_url`）
  - `python/tests/server/test_twin_scenarios_contracts.py`（6 passed）
  - `python/tests/agents/test_workflow_multi_agent_contract.py`（3 passed，實證 `SUPERVISOR -> SupervisorStrategy`、`MARKET_BOT -> DefaultLLMStrategy`、`SharedState.max_steps == 10`）
- **真實付費模型多代理整合測試（未授權，未執行）**：
  - `marketing_chat.yaml` 已移除付費視覺 AI 判讀（`type: "static"`）；因直接指派 `MarketBot` 只觸發單一策略（`DefaultLLMStrategy`），不將其冒充 Supervisor + Worker 多代理通過。
  - 模型清單：`SUPERVISOR_MODEL=gemini-3.6-flash`、`DEFAULT_TEXT=gemini-3.5-flash-lite`、`DECISION_MODEL=gemini-decision-1`、`max_steps=10`；Token 硬上限與即時單價 `UNKNOWN`。
- **正式環境回歸（`.twin/diagnostics/archive_2e942564/`，保留 `5000ms` 門檻）**：
  - `smoke --public-only`：`0-Token check passed`（4 routes + 2 APIs，0 broken images）。
- **正式環境五角色連續三輪（`.twin/diagnostics/archive_45f5e6ef/`，三端鎖定 `45f5e6ef VERIFIED`，保留 `5000ms` 門檻）**：
  - R1（`report_20261223_023652_313883.md`）：**`5/5 WORKFLOW_SUCCESS`（`Exit 0`）**（`MANAGER 4129ms`, `ADMIN 2102ms`, `SALES 2198ms`, `MARKETING 2547ms`, `AGENT 188 tasks`）
  - R2（`report_20261223_023833_739770.md`）：**`5/5 WORKFLOW_SUCCESS`（`Exit 0`）**（`MANAGER 4245ms`, `ADMIN 2083ms`, `SALES 2834ms`, `MARKETING 2228ms`, `AGENT 188 tasks`）
  - R3（`report_20261223_023926_310122.md`）：**`5/5 WORKFLOW_SUCCESS`（`Exit 0`）**（`MANAGER 3589ms`, `ADMIN 2029ms`, `SALES 2453ms`, `MARKETING 3340ms`, `AGENT 188 tasks`）
  - 前期暖身/對齊報告（Round 1 `4/5`、Round 2 `4/5`、Round 3 `5/5`）亦完整保留於 `.twin/diagnostics/archive_2e942564/`。
- **反例與契約回歸**：`test_workflow_multi_agent_contract.py`（`dbf37d44`，**`9 passed in 0.31s`**，含 5 項反例：`messages` 空白、缺 Supervisor、缺 Worker、`task_id` 不一致、空白 Supervisor 偽裝多代理）。
  - 隔離容器均已執行 `supabase stop` 釋放資源，未刪除既有 volume，未觸碰 Pi4 未提交檔案。
- **P0.1 `marketing_chat` 任務綁定與 DOM/DB 契約接線（`2026-12-23`，基於 `15dc8fbd`，未提交）**：
  - **發現缺陷**：`marketing_chat.yaml` 原先使用的 `div.chat-bubble-agent` 與 `div.chat-bubble-supervisor` 在 `TaskAgentGroupChat.tsx` 不存在；且 `validate_multi_agent_output` 僅存在於測試檔，未接線至 `scripts/twin_scout.py` 的 `YAMLScenarioRunner`。
  - **最小修復**：
    - `enduser-ui-fe/src/components/task-modal/TaskAgentGroupChat.tsx`：新增靜態屬性 `data-testid="task-group-chat"` / `data-task-id`、`data-testid="task-chat-message"` / `data-role`、`data-testid="task-chat-message-content"`、`data-testid="task-legacy-report"`（未改動任何 Tailwind 樣式或動態類別）。
    - `scripts/twin_scout.py`：新增 `validate_multi_agent_output` 與 `reconcile_multi_agent_chat`（共用 SSOT）、於 `YAMLScenarioRunner` 攔截 `POST /api/tasks` 回傳的 `id`，並新增 `assert_multi_agent_chat` 步驟（嚴格綁定新建 `task_id`、驗證 Supervisor + Worker 非空訊息與 DB ↔ DOM 角色對齊；以安全陣列查詢 `.limit(1)`，不用 `.single()`）。
    - `scripts/twin_scenarios/02_stateful_daily/marketing_chat.yaml`：移除全域鬼 selector，改用 `assert_multi_agent_chat`（保留 `analysis.type: "static"` 零付費視覺判讀）。
    - `python/tests/agents/test_workflow_multi_agent_contract.py` 改匯入 `scripts.twin_scout` 並補 7 項 `reconcile_multi_agent_chat` 正反例；`python/tests/server/test_twin_scenarios_contracts.py` 補 1 項防回退斷言。
  - **實跑證據**：
    - `cd python && .venv/bin/python -m pytest -q tests/server/test_twin_scout_verdict.py tests/server/test_twin_scenarios_contracts.py tests/agents/test_workflow_multi_agent_contract.py tests/server/test_phase_7_1_route_parity.py tests/server/test_phase_6_11_contracts.py tests/server/test_harvest_journal.py tests/server/test_pi_runner_storage.py tests/server/test_phase_5_23_leads_ingest.py tests/server/services/test_job_board_service.py` → **`167 passed, 6 warnings in 5.07s`**（`Exit 0`，較交接基準 `159 passed` 增加 8 項）。
    - `cd enduser-ui-fe && npx vitest run src/components/task-modal/TaskAgentGroupChat.test.tsx && npx tsc --noEmit` → **`3 passed`**、`tsc` `Exit 0`。
    - `cd python && .venv/bin/ruff check tests/agents/test_workflow_multi_agent_contract.py tests/server/test_twin_scenarios_contracts.py ../scripts/twin_scout.py` → `All checks passed!`（`Exit 0`）。
    - **故意漏 B（隔離暫存副本）**：將 `scripts/twin_scout.py` 的 `if msg_tid != expected_task_id:` 替換為 `if False:`，注入 `OLD_TASK` 舊氣泡後回傳 `MUTATED_PASSED= True`，斷言失敗（`Exit 1`, `AssertionError: guard failed to catch foreign bubble`）。
    - `python/.venv/bin/python scripts/twin_scout.py --mode smoke --public-only` → `Exit 0`（`4 routes + 2 APIs, 0 broken images`，`14s`）。
  - **未驗範圍（維持未勾選）**：本機 Docker 未啟動（`DOCKER=DOWN`，`54321`/`18181`/`15173` 無監聽）且真實多代理付費模型未授權，因此 `marketing_chat` **實機隔離寫入劇本（目標 4/4）**與 `audit` 五角色重跑仍待後續補齊。
- **P0.1 Code Review 發現 G1–G8 修復與離線契約驗收（`2026-12-23`，基於 `15dc8fbd`，未提交）**：
  - **G1**：`scripts/init_db.py` 為隔離測試 DB 補寫 `archon_role_agents ('system_admin', 'supervisor') ON CONFLICT DO NOTHING`（未放寬 `agent_service.py` 正式 RBAC；新增反例確認缺列時 `get_assignable_agents("system_admin")` 不會洩漏 Supervisor）。
  - **G2**：`scripts/twin_scout.py` 新增 `extract_created_task_id()`，嚴格讀取真實 `CreateTaskResponse` 的 `body["task"]["id"]`，拒絕平層 `body["id"]` 或空白 ID。
  - **G3 / G4**：`scripts/twin_scout.py` 改查真實資料表 `archon_tasks`（`select("id,title,attachments")`），並新增 `extract_latest_agent_output_from_attachments()` 對齊 `query_logic.py`，不再讀取不存在的 `tasks` 表或 `agent_output` 欄位。
  - **G5**：移除非同步 `pg.on("response", asyncio.create_task(...))` 競爭監聽，於 `YAMLScenarioRunner` 新增 `capture_task_id: true`，在送出 `click` 外包覆 `pg.expect_response(...)` 同步擷取 `POST /api/tasks` 的 `task.id`（`marketing_chat.yaml` 已啟用）。
  - **G6**：`enduser-ui-fe/src/components/task-modal/TaskAgentGroupChat.tsx` 將 `useMemo` 依賴由 `[messagesLength]` 改為 `[task.id, messages]` 並將 key 改為 `${task.id}-${idx}`。修復前新增的同數量切換測試先呈現 RED（仍顯示 `Task A supervisor dispatch`），修復後轉 GREEN（`4 passed`）。
  - **G7**：`reconcile_multi_agent_chat()` 移除 `or dom_task_id` 回退；泡泡缺失或空白 `data-task-id` 直接回傳 `multi_agent_dom_missing_bubble_task_id`。
  - **G8 測試證據**：`pytest` P0 回歸 **`172 passed, 6 warnings in 4.48s`**（`Exit 0`）、`TaskAgentGroupChat.test.tsx` **`4/4 passed`**、`tsc --noEmit` `Exit 0`、`ruff check`（`twin_scout.py` 及兩支契約測試）`All checks passed!`；G2/G7 隔離變異測試皆成功抓出回退。
  - **Docker 隔離實機驗證（`2026-12-23 11:28–11:35 CST`，Supabase `54321`/`54322` + API `18181` + UI Vite proxy `15173`，`4/4` 寫入劇本全數通過）**：
    - **G1 實庫對帳**：`init_db.py` 執行前 `archon_role_agents`（`system_admin`）僅 `[dev-bot, librarian, market-bot]`，執行後補齊 `supervisor`；`GET /api/agents/assignable` 回 HTTP 200（4 筆，含 `f0f00000-0000-0000-0000-000000000000 | Supervisor (Group Chat)`）。實庫 `archon_tasks` 確認 `attachments=True, agent_output=False`。
    - **`marketing_chat`（固定非付費模型輸出，真實 Auth → UI → API → Service → DB → UI）**：
      - Task A `b38e6fd6-ec9a-4664-9b33-ca7903cb9fef`：實測 `POST /api/tasks` 回傳 `envelope_keys=['message', 'task']`，經 `TaskService.save_agent_output`（實際 `assignee='Supervisor (Group Chat)'`）寫入 `archon_tasks.attachments`，重整 UI 後 `reconcile_multi_agent_chat` 通過（`messages=2, roles=['marketbot', 'supervisor']`）。
      - 錯誤 `expected_task_id` 反例：`multi_agent_db_invalid: task_id mismatch` 拒絕。
      - Task B `89ae4d91-6be9-48a9-ae5a-0d0135189d34`（同訊息數 2，角色 `devbot` + `supervisor`）：G6 實機確認無 Task A 舊泡泡殘留（`PASS`）。兩筆測資均已刪除。
    - **`david_rbac_matrix.yaml`**：`EXIT=0`（`# WORKFLOW_SUCCESS`，`report_scenario_20261223_113406_080271.md`）。
    - **`fanout_executive_summary.yaml`**：`EXIT=0`（`# WORKFLOW_SUCCESS`，`report_scenario_20261223_113408_045458.md`）。
    - **`charlie_approval_guard.yaml`**：`EXIT=0`（`# WORKFLOW_SUCCESS`，`report_scenario_20261223_113459_809731.md`，實庫確認 `changes_requested` + `review_notes`，fixture 已刪除）。
    - **`smoke --public-only`**：`Exit 0`（`4 routes + 2 APIs, 0 broken images`，`13s`）。
    - 測試後已關閉隔離 API/UI 並執行 `supabase stop`（不刪 volume，不動 `archon-server`/`mcp`/`agents`）。
  - **獨立待驗項（維持未勾選）**：真實付費多代理模型整合驗收（未授權）與本次 `TaskAgentGroupChat.tsx` 修改部署後的正式五角色 `audit` 回歸。


## 11. 104 採集交接給 Mac mini（已交接，正式補採成功，三日觀察待驗）

2026-12-23 使用者同意建置獨立爬蟲環境。第 5 節的唯讀盤點限制仍適用於原有私人資料。以下僅涵蓋 104 名單採集及職缺存活檢查。切換後以 mini 取代第 7、8 節的 Pi 執行端，HF 繼續負責查重、寫入、下游排程與模型。Pi 停跑，保留人工回切能力。先按同一批量比較採集、HF ingest 和下游耗時，換機無法消除 HF 延遲或模型限流。

1. 在 Late 2012 Intel mini 上先確認可用磁碟、備份、網路、睡眠及斷電重啟行為。先用無正式憑證的環境驗證 Python 3.12、curl_cffi、TLS 和 SQLite。若 Catalina 上依賴或系統維護有問題，優先評估獨立外接 SSD 開機的受維護 x86_64 Linux，保留原系統與私人資料。需確認能接受切換開機系統。若必須維持 macOS，另做 launchd 入口，驗證掛載卷識別、可寫性及 Python fcntl 排他鎖。現有 runner 依賴 Linux 的 findmnt、flock 和獨立 ext4，不能直接照搬。
2. 沿用 scripts/grok_vm_lead_harvester.py 和 scripts/harvest_journal.py。以專用帳戶執行固定 SHA 的乾淨版本，憑證放在 repo 外。正式入口強制驗證 HARVESTER_STATE_DIR，缺卷、錯卷、無法寫入或鎖被占用時禁止啟動第二份採集。SQLite 放本機持久卷。先用錄製的測試資料驗證重啟、查重故障及 POST 遺失回應，再錯開 Pi 做小量 --dry-run。此旗標跳過遠端查重及日誌資料庫，不能證明寫入安全。
3. 先部署查重失敗回 503 的 API，確認 /health 就緒。停 Pi cron，等舊程序退出，核對最後一批 URL、回執和下游執行結果。有未結案狀態就先對帳，禁止以空白 SQLite 重跑同一天。若已有同版日誌，停寫後用 SQLite 備份並驗證完整性，只交給一台機器。兩台的本機鎖無法互斥。
4. 下一個台北日才啟用 mini 唯一排程。由 .github/workflows/hf-restart.yml 換算時間（目前台北 07:21），保留 /health 等待。單工、每批 10、每日最多 20、寫入逾時 180 秒。連續三日依第 7 節對帳，另驗證重啟後能續跑。遇到 429、查重失敗、未明 POST 或重複下游就停止升量。P2.1 回執完成前禁止自動重送未明寫入。
5. 回切時先停 mini 並確認程序退出，核對或移交最新日誌及未明批次，再恢復 Pi 的已驗證版本及唯一排程。無法確認 mini 是否仍在執行時先告警，保持停跑。


### 2026-12-23 mini 驗證結果

- 內建 250.1 GB SATA SSD，SMART Verified，APFS 可用 41 GiB。沿用 Catalina 和內建碟。專用 Conda 環境 `~/archon-harvester/env` 使用 Python 3.12.11。依 python/uv.lock 安裝含測試工具的 24 個套件，pip check 通過。
- 首輪 Python 關鍵字試抓一頁，預熱 HTTP 403 後仍取得 2 筆，received 和 saved 都是 0。此結果不能用於正式放行。修正試抓與正式模式在預熱 403、429、503 的判定差異後，未再對 104 發送請求。須先確認來源允許存取，再驗證修正版。
- 本機 70 項相關測試通過，mini 在 `releases/trial-08ead7a1` 離線執行 test_harvest_journal.py，17 項通過。版本識別為試驗封裝 SHA-256 前綴，尚未形成正式 Git 版本。第一次解壓混用的目錄已隔離。
- `scripts/mac_run_harvester.py --plist` 讀取 hf-restart.yml 產生台北 07:21 的 launchd 設定。mini 的 `~/archon-harvester/local.archon.harvester.plist` 已通過 plutil，確認指向 trial-08ead7a1。未載入排程。鎖衝突與缺少設定均已驗證阻擋。正式執行使用 --run，專用 .env 僅接受未加引號的 KEY=value，權限 600。此階段尚未移交憑證，後續補採見下方。

### 2026-12-23 Pi 與 mini 的 403 對帳

Pi 實機 checkout 為 `7bd11025`。其 job104_client.py 與 M5 的 Git HEAD `dbf37d44` 同為 blob `7e211ea3`。歷史提交 `14008af3` 處理職缺列表請求被拒，`0c4b0209` 處理預熱網址編碼。兩者均已包含在 Pi 及 mini。Phase 7.2 第 16 行記錄一次預熱與列表皆 200。後續實機仍發生預熱 403。Pi 的 curl-cffi 為 0.17.1，mini 依 uv.lock 使用 0.15.0，現有資料不足以歸因於版本或硬體。

Pi 的 /mnt/ssd/archon-harvester/logs/harvester.log 對完全相同的行去重後，12/19–22 共六次預熱 403。依時間對應後續結果（無 run ID）。12/19 兩次與 12/22 10:26 一次試抓各 1 筆。12/20 正式收到 20 筆、存入 0 筆。12/21 在第 10/15 批 ingest 遇到 502。12/22 10:05 收到 150 筆、存入 2 筆並觸發下游。以上均不能將預熱列為成功。Pi 舊版只記錄警告，mini 試驗版遇預熱 403 即停止。這是未提交的行為差異，切換前須單獨驗證。

12/23 Pi 07:21 自動更新失敗，沿用原版。HF readiness 出現 DNS 解析錯誤，07:51:15 在 49 次嘗試、1800 秒後停止，尚未進入 104。稍後從 Pi 重查 HF /health 為 200 healthy，Pi 未補跑採集。此事件與 mini 的預熱 403 分開追蹤。

### 2026-12-23 10:20 台北時間，mini 正式補採受阻

Pi 無執行中的採集，07:21 cron 保留。mini 已移交四組關鍵字、地區及 HF 連線設定，專用 .env 權限 600。HF dbf37d44 健康檢查通過，3 筆已知 URL 查重結果一致。此版本尚未部署查重故障回 503 的修正。

mini trial-08ead7a1 正式補採首個預熱請求收到 HTTP 403，退出碼 2。SQLite 第 1 頁 blocked、finished=0，職缺、業務批次、回應不明批次皆為 0。未啟用 mini 排程。後續確認來源允許的存取方式並核對 Pi 最新批次後再續跑，避免跨日接續舊任務造成重複。


### 2026-12-23 10:26 台北時間，排程正式移交

- Pi 上確認執行鎖可取得且無採集程序。原 crontab 備份在 Pi 的 `~/archon-harvester/cron-before-mini.gq8d5A`，只註解 07:21 的 rpi_run_harvester.sh，回讀確認其他項目逐位元組一致。
- mini 已在 vin 的 GUI 工作階段以 launchd 實測產生 plist，通過後卸載測試工作。正式 `~/Library/LaunchAgents/local.archon.harvester.plist` 指向 trial-08ead7a1。實查 gui/501/local.archon.harvester 為 waiting、runs=0、07:21。首個預定執行時間為 12/24 07:21。重開機後須登入 vin，不能登出。斷電自動重啟仍關閉。
- 核對 12/23 唯一頁為 blocked、沒有列表、職缺或批次後，將原檔封存至 mini 的 `~/archon-harvester/state/blocked-20261223.sqlite3`。未立即重試。104 預熱 403 尚未解決，仍須驗證來源、查重、回執及下游。mini 已持有正式設定，Pi 保留回切用設定。
- 每次檢查 mini 的 `~/archon-harvester/logs/launchd.err`、launchctl 的 runs 和退出碼、SQLite 的 runs/pages/batches。確認 403 時停止當輪，排程已載入不等於資料已交付。回切前先確認 mini 作業已結束，卸載 GUI 工作並移出 LaunchAgents 防止重新登入時啟動。核對未明寫入後只恢復 Pi 的單條 cron，不以舊備份覆寫整份 crontab。


### 2026-12-23 10:38 台北時間，104 分端點驗證

使用者在 Pi 4 獨立量測 HTML 搜尋頁 403、列表與詳情 JSON 各 200。先前我方 Pi 探針在 HTML 頁就中止，未量到列表。12/23 早上 Pi 的故障發生於 HF DNS 解析，現有日誌無法證明斷線或供電是根因。

mini 版本 `trial-a0b23cc0` 只請求採集所需的列表與詳情，兩者任一回 403、429、503 均停止。涵蓋試抓與持久化模式。本機 76 項測試通過，mini 23 項測試通過。以「大語言模型應用」一頁最多 2 筆試抓取得 2 筆，未寫入。已核對 launchd 除版本路徑外設定相同，載入後驗證新路徑，保留每日 07:21 及 Pi 暫停設定。


### 2026-12-23 10:38:42–10:44:10 台北時間，mini 正式補採成功

執行 `trial-a0b23cc0` 的正式入口，退出碼 0。證據位於 mini 的 `~/archon-harvester/logs/replay-20261223-a0b23cc0.log`。設定 4 個關鍵字，實查 1 個「大語言模型應用」的第 1 頁即達上限。略過 5 個已存在網址，SQLite 計得 20 筆、20 個相異 URL。日誌中的 across 4 keywords 為設定數，不能據此判定其餘 3 個關鍵字有執行。

HF 兩批各收到 10 筆，皆 HTTP 200、saved=0。批次耗時約 33 秒及 156 秒，第二批接近 180 秒逾時上限。未觸發下游。存活檢查 15 筆，關閉 0，封存 0。回執未提供逐筆未入庫原因。這次是手動補採，尚未驗證連續三日自動執行。

### 2026-12-24 `saved=0` 40 筆逐筆對帳（Supabase `archon_logs` `job_board_service_triage`）

| 日期 / 來源 | `received` | `saved` | `logged` | `unknown` | `company_too_small` | `dual_track_filter` | `ic_executor` | `excluded_industry` | `salary_below_cap` | `layer1_similarity` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-12-23 手動（`02:38–02:45Z`） | 20 | 0 | 20 | 0 | 10 | 4 | 2 | 2 | 1 | 1 |
| 2026-12-24 自動（`23:21–23:26Z`） | 20 | 0 | 20 | 0 | 8 | 5 | 4 | 1 | 1 | 1 |
| **合計** | **40** | **0** | **40** | **0** | **18** | **9** | **6** | **3** | **2** | **2** |

兩輪皆 0 `ERROR` / 0 `WARNING`，無未明遺失；`saved=0` 全數為既定 Layer 1 / 1.5 / 2 業務規則正常淘汰。

### 2026-12-24 `a03aa038` 最終部署回歸與 P0.3 隔離故障恢復證據

- **PR #688 CI（`8c9099eb`）**：[Run `51498554488`](https://github.com/info-vin/Archon/actions/runs/51498554488) 三大 job 全數 `success`（Backend `pytest, ruff, mypy` 含 `ffmpeg`、Playwright Chromium、`backend_type_health`、`preflight_cross_container`、`phase_audit --offline`；`enduser-ui-fe` `tsc, vitest, test:e2e`；`archon-ui-main` `tsc, vitest, build`）。
- **Merge & HF 部署（`a03aa038`）**：[Deploy to Hugging Face Spaces `51499912204`](https://github.com/info-vin/Archon/actions/runs/51499912204) `success`；`/health` 回報 `git_sha: "a03aa038"`、`ready: true`、`schema_valid: true`。
- **公開 Smoke（`a03aa038`）**：`uv run --project python python scripts/twin_scout.py --mode smoke --public-only` → Exit 0（`4 routes + 2 APIs, 0 broken images`）。
- **正式五角色 Audit 連續三輪（`EXPECTED_FRONTEND_SHA=a03aa038 EXPECTED_API_SHA=a03aa038`，`status=VERIFIED`）**：
  - 完整三輪原始輸出已永久封存於 `.twin/diagnostics/archive_a03aa038/three_round_audit_a03aa038.log`（`12,085 bytes`），並同步保留 R3 獨立報告 `.twin/diagnostics/archive_a03aa038/report_20261224_113041_469103.md`（因 `twin_scout.py` 預設 Metabolism 自動清除舊報告，故前兩輪單檔未留於根目錄，改以 `three_round_audit_a03aa038.log` 完整保存）。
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
  2. **Mac mini 自動觀察**：`2026-12-25` 與 `2026-12-26` `07:21 CST` 尚未到達（Pi 4 維持停用，禁止手動補跑冒充）。
