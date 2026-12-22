# Phase 7.2: Raspberry Pi 4 無 Docker 104 邊緣爬蟲與 HF 單一入口收斂 PRP

**Status**: Live on `pi4` (`e83ce9f3`, 每日 `09:30 CST` 排程運行中；僅剩連續 3 天 `archon_logs` 觀察待完成)  
**Date**: 2026-12-19  
**Evidence Base**: `pi4.local` SSH 實機探針 × `git log`（`6de5da00`, `14008af3`, `d63cfc7b`, `eb911d96`, `c775390b`, `7075b1ba`, `a6d1be91`, `8661ecc2`）× Cloud Supabase 14 天遙測

---

## 1. 實機探針與現況事實（Zero Guessing）

| 項目 | 實測數據 | 結論 |
|---|---|---|
| **主機 / 網路** | `vincent@pi4.local`（`192.168.1.106`）、住宅對外 IP `175.181.154.222`、`aarch64` Debian、`Python 3.13.5` | SSH 金鑰免密直連已通；**無 Docker** |
| **記憶體 / 磁碟** | RAM `7.3Gi` 可用；SD `/`（`ext4`）剩 `22G`；SSD `/mnt/ssd`（`exfat`, `uid=1000,fmask=0022,dmask=0022`）剩 `239G` | 實測 `python3 -m venv --copies /mnt/ssd/...` 失敗：`Operation not permitted: 'lib' -> 'lib64'`。**`venv` 必須放 `ext4`，日誌/快照放 `/mnt/ssd`** |
| **連 HF Space** | `https://chiawei6-myrmidon.hf.space/health` → **`200`** | HF 端單一 Docker 容器（`:8181` Server + `:8051` MCP + `:8052` Agents）不動架構 |
| **104 WAF 實測** | 一般 `curl` → `403`；`curl_cffi 0.17.1` `impersonate="chrome"` → `403` (`cf=challenge`)；**`impersonate="chrome120"` → warmup `200`、API `200`（`131,388B`, `32` 筆職缺）** | `job104_client.py:249` 已鎖定 `impersonate="chrome120"`，可複用 |
| **後端 429 現況** | 14 天 `ALICE_LEAD_DECISION` 平日 `155–185`/天、週一 `397`/天；已撞 **3 次 `429 RESOURCE_EXHAUSTED`**；`a6d1be91` 已移除 HF/Ollama 備援 | 瓶頸在 **Gemini Free Tier RPM/RPD**，不在 104 |

---

## 2. 既有代碼斷層（動手前已抓出的 4 個坑）

1. **`job104_client.py:245-246` 隱性 DB 依賴**：`create_session()` 內直接呼叫 `SettingsService().get_setting("CRAWLER_PROXY_URL")`。樹莓派為無狀態邊緣節點（不配 Supabase 金鑰），需改為可選注入（由外層腳本 `grok_vm_lead_harvester.py` 讀取 `os.getenv("CRAWLER_PROXY_URL")` 後傳入，符合 `phase_audit` Step 9）。
2. **關鍵字與 SSOT 脫鉤**：`scripts/grok_vm_lead_harvester.py:64-67` 只讀 `--keywords` / `GROK_HARVESTER_KEYWORDS`，不會讀取 DB SSOT 的 `CRAWLER_JOB_KEYWORDS`（`8661ecc2`）與 `CRAWLER_104_AREA_CODES`。
3. **缺少單次節流與停抓保護**：樹莓派抓回後若一次 POST `50–100` 筆進 `/internal/leads/ingest`，HF `JobBoardService.identify_leads_and_save()` 會同步連續打 Gemini 造成逾時與 `429`/`503`；實測固定 `--batch-size 10`、`timeout=180s`、維持 `6~17s` 隨機延遲，並遇 HTTP `403/429/503` 立即停止當次排程（對齊 `eb911d96`）。
4. **雙邊重複抓職缺（已驗證既有保護）**：經查 HF run log 與 [utils.py#L214-L215](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/utils.py#L214-L215)，HF Space 已內建 `Skipped in remote cloud environment` 自動跳過 `alice_auto_fetch`，無須另造開關。

---

## 3. As-Is → To-Be 架構（最小修改、零造輪子）

- **複用既有資產**：不新造爬蟲、不新造接收 API，沿用 `scripts/grok_vm_lead_harvester.py` + `Job104Crawler` + `POST /internal/leads/ingest`（`ARCHON_INTERNAL_TOKEN`）。
- **樹莓派部署配置（無 Docker）**：
  - `venv`：`~/archon-harvester/.venv`（`ext4`, `69M`，僅裝 `curl_cffi`, `httpx`, `pydantic`）
  - 程式（自動 `git pull`）：`~/archon-harvester/repo`（`ext4`, `4.3M` sparse checkout，由 `scripts/rpi_run_harvester.sh` 每次執行前自動 `fetch + reset --hard`）
  - 機密設定：`~/archon-harvester/.env`（`ext4`, `chmod 600`；嚴禁放 `exfat` SSD）
  - 日誌：`/mnt/ssd/archon-harvester/logs/harvester.log`（`239G exfat`，保護 SD 卡）
  - 排程：`crontab` 呼叫 `bash ~/archon-harvester/repo/scripts/rpi_run_harvester.sh`（內建 `flock` 防重疊），錯開 HF 尖峰（避開週一 `10:15`、平日 `16:18`、`16:48`），每日總量 `<= 150` 筆
- **後端與腳本最小調整**：
  1. `job104_client.py`：`create_session(proxy_url: str | None = ...)` 支援無 DB 模式。
  2. `grok_vm_lead_harvester.py`：補齊 `--area-codes`、`--delay-min/max`、HTTP `403/429/503` 立即停抓與日誌落盤至指定目錄。
  3. HF 端：沿用既有 `utils.py:214` 雲端跳過保護，無須新增重複開關。

---

## 4. 驗收標準（Zero Fake Verification）

- [x] `pi4.local` 執行 `~/archon-harvester/.venv/bin/python grok_vm_lead_harvester.py --dry-run` 實抓職缺 `2` 筆，日誌寫入 `/mnt/ssd/archon-harvester/logs/dry_run_test.log`（驗證後已清理）。
- [x] `pi4.local` 對 HF `POST /internal/leads/ingest` 實推 1 小批（`2` 筆，帶 `ARCHON_INTERNAL_TOKEN`）回傳 **`200 OK`**（`received: 2, saved: 0`，無 `401/403/422`；`e45765c8` 自動 `git pull` 驗證通過）。
- [x] `pi4.local` 實推 **多批／中批量（`20` 筆 = `2×10`, `timeout=180s`）** 完整送完：`Batch 1/2` `57.0s`、`Batch 2/2` `58.8s`（均值 `5.79s/筆`，推導 `30s` 上限 `5.18` 筆、`150` 筆約 `30–35` 分鐘於 `10:05` 前結束）；雲端實查 `token_usage` 新增 `17` 筆（`ALICE_LEAD_DECISION: 15`, `ALICE_HYDE_BASELINE: 2`）、`archon_logs` 新增 `19` 筆真實篩選紀錄，零 `ReadTimeout`、零 `429`、零 stderr 遺失。
- [x] `ruff check`、`mypy src/`（313 檔 0 錯）、`pytest`（`test_phase_5_23_leads_ingest` + `test_phase_5_13_security_and_crawler`）全綠。
- [ ] `archon_logs` 連續 3 天無雙邊重複抓職缺、無新增 `SalesBot 429`。（`crontab` 已於 `2026-12-22` 改為 `07:21 CST` 自動對齊 `hf-restart.yml` + `/health` readiness gate；`12/22` 第 1 天已通過，待補驗 `12/23` 與 `12/24`）

---

## 5. `2026-12-20 09:30` 首跑實測覆盤（真實事故紀錄）

1. **現象**：`09:30:01 CST` cron 準時啟動並抓回 `75` 筆職缺（`09:37:50`），但 **`09:38:21`（30s 後）** 退出，cron 丟棄 stderr（`No MTA installed, discarding output`）；雲端 `token_usage` 確認第 1 批（20 筆）已有 `12` 筆進 `ALICE_LEAD_DECISION`。
2. **根因**：
   - 昨日只測過 `2` 筆（耗時 `23s`），未測真實 `20` 筆批次；`POST /internal/leads/ingest` 採同步處理 `identify_leads_and_save`，`timeout=30.0` 註定逾時。
   - `pi4` `.env` 手設 `HARVESTER_LIMIT=10, HARVESTER_MAX_PAGES=2` 壓低了抓取上限（對比 `CrawlerJobConfig` SSOT `32 / 3`）。
   - `rpi_run_harvester.sh` 最後 `exec` 未導向 `>> "$LOG_FILE" 2>&1`，導致未捕捉 traceback 消失。
3. **修復（SSOT / DRY / 零硬編碼）**：
   - `grok_vm_lead_harvester.py`：`limit`/`max_pages` 預設改讀 `CrawlerJobConfig` SSOT；新增 `DEFAULT_INGEST_TIMEOUT_SECS = 180.0`（可由 `HARVESTER_INGEST_TIMEOUT_SECS` 覆寫）、`DEFAULT_INGEST_BATCH_SIZE = 10` 與逐批成功／失敗日誌。
   - `rpi_run_harvester.sh`：移除重複預設值 `10`/`1`/`25`（交由 Python SSOT），並將 `exec` 的 stdout/stderr 全部導向 `$LOG_FILE`。

---

## 6. 存活回檢閉環、分數回測實證與「閉環 vs 飛輪」邊界（`2026-12-20` 唯讀稽核）

> **核心判定**：本階段補上 104 職缺存活回檢後，達成的是 **「資料衛生閉環（Closed Loop）」**，**尚非「飛輪（Flywheel）」**。飛輪需要真實業務結果（`contacted` / `visit_logs` / `won` / `lost`）持續回寫並校準篩選與評分；目前 `contacted=0`、`visit_logs=0`，飛輪仍缺燃料。

### 6.1 實測證據（Zero Guessing）
1. **104 下架訊號實測（`pi4` 住宅 IP + `Job104Crawler.get_headers()`）**：
   - 104 關掉職缺**不是回 `404`**，而是回 **`HTTP 200` + `data.switch == "off"`**（`header.appearDate == None`）。
   - `6` 筆現行 `qualified` 實測：`94ovx`（靜安健康股份有限公司／智慧AI照顧專案人員）為 **`switch=off`**（已下架但 DB 仍留 `qualified`）；其餘 `5` 筆（`98h4x`, `98d91`, `95nqv`, `98it7`, `978ow`）均為 `switch=on`。
2. **`leads.enrichment_score` 回測實證（`n=107`：`QUALIFIED n=6` vs `REJECTED_REAL n=44`）**：
   - 現有 `enrichment_score`：經歷 Phase 4.6（完整度）→ Phase 5.11.25（RAG 相似度）→ Phase 5.14（LLM 信心度）→ Phase 5.29（去前綴不拆欄）→ Phase 6.10（`fdc67845` 通勤加減分）共 **5 次改定義、0 次拆欄**；實測 `QUALIFIED` 均值 `68.3` vs `REJECTED_REAL` 均值 `70.2`，**Rank `AUC = 0.449`**（比擲硬幣差）。
   - `EnrichmentService` 完整度公式（`base=20 + contact=20 + url=15 + web=10 + sal=10`）：實測 `unique=[35, 75]`、`mean=74.3`，`QUALIFIED` 與 `REJECTED_REAL` 均為 `75.0`，**`AUC = 0.500`**（零鑑別力，**不拆出 `completeness_score`**）。
   - Phase 6.10 通勤加權（`compute_commute_adjusted_score`）：`AUC = 0.523`（趨近隨機）。
   - **狀態字串不一致**：DB `107/107` 筆 `enrichment_status` 為 `"completed"`，但 `enrichment_service.py:54` 檢查 `"success"`（`0/107` 命中）。
3. **「沒有窗口」實測根因（Cloud Supabase `n=107` + `pi4` 104 公開頁 + Gemini grounding 探針）**：
   - DB 實測：`contact_email = 0/107`、`contact_phone = 0/107`、`email = 0/107`；`company_website = 105/107` 但 `6/6 qualified` 存的全是 `104.com.tw/company/...`（源自 `job104_client.py:76` 直接寫入 `header.custUrl`），`contact_name` 多為 HR 統稱（`人力資源部` / `人資部`）。
   - `pi4` 實測 104 公開公司端點（`/company/{code}` SPA 殼、`/company/ajax/*` HTML fallback、`/api/companies/{code}` `404`、`/company/ajax/list` 無網址/電話/信箱、`/job/ajax/content/{jcode}` 5/5 皆 `contact.phone=[]` / `other=''`）：**`0/5` 可取得真實官網或窗口**。
   - 複用既有 `SYSTEM_MODELS["GROUNDING_TEXT"]`（`models/gemini-2.5-flash-lite`）＋ `GoogleSearch()` 實測 5 家 `qualified`：總耗時 `~34s`（均速 `4.8s/家`、`in=942 / out=1,636` tokens），**`5/5` 找到候選真實官網與電話／信箱**；但 HTTP 實體核對揪出幻覺風險（`3/5` 無 `grounding_chunks`、`拓緯` `contact_page_url` 出現壞編碼 `%E聯絡我們`、`衛利` 缺 `https://`、`福又達` email 首頁未出現、`士盟` timeout、`衛利` `RemoteDisconnected`）。

### 6.2 規格範圍（複用既有閉環，零新表、零新腳本、零新排程）
- **Part A｜104 存活回檢契約（待實作）**
  1. `python/src/server/services/crawling/clients/job104_client.py`：`JobDetailPayload` 新增 `is_open: bool | None`；`parse_job_detail_payload()` 解析 `data.switch`（`"on" -> True`、`"off" -> False`、其餘 `-> None`，fail-safe 不誤殺）；新增 `check_job_is_open_sync(session, job_url)` 複用既有 `_fetch_job_detail_payload_sync()`；**停止將 `104.com.tw/company/...` 寫入 `company_website`**。
  2. `python/src/server/api_routes/internal_api.py`（複用 `_require_internal_token`）：
     - `GET /internal/leads/active-urls`：回傳 `status = 'qualified'` 之 104 URL（`limit` 預設 `50`、上限 `100`）。
     - `POST /internal/leads/mark-closed`：僅將 `status = 'qualified'` 且命中 `closed_urls` 者更新為 `status = 'archived'`、`auto_archived_reason = 'job_closed_104'`（**絕不覆蓋** `contacted` / `won` / `lost` / 已 `archived`），並複用 `log_patrol_event("leads_liveness_sync", "completed", ...)`。
  3. `scripts/grok_vm_lead_harvester.py`：於既有 `run_harvester()` 尾端（非 `--dry-run`）回檢 active URLs（間隔 `1.5–3.0s`，遇 `CrawlerBlockedException` 立即中止且不誤封存）；`scripts/rpi_run_harvester.sh` 之 `SPARSE_PATHS` 已涵蓋，無須更動。
- **Part B｜狀態與評分止血（不猜權重，誠實移除假訊號）**
  1. `python/src/server/services/enrichment_service.py:54`：對齊 `"success"` 與 `"completed"`（統一常數）。
  2. **停止用 `AUC=0.449` 的分數誤導業務**：在尚未累積真實 `contacted` / `visit_logs` / `won` / `lost` 標籤（`n >= 20`）前，**不臆測新權重**（避免製造第 6 套任意尺規），並禁止 `enrich_lead()` 以常數 `75`（`AUC=0.500`）覆蓋既有 `enrichment_score`。
  3. **飛輪啟動前置條件（Human-in-the-Loop）**：待 Alice 寫入真實 `contacted` / `visit_logs` 與成敗結果後，再依實測標籤重新校準並回寫 `LeadTriage` 權重（對接 `Phase 7.1` Wave 3 L5 回饋記憶迴路）。
- **Part C｜真官網與公開窗口驗證寫回規則（複用既有 SSOT，零造輪子、零硬編碼）**
  1. **復用既有 SSOT 與 helper（嚴禁重造黑名單或驗證器）**：
     - 網域黑名單唯一真理：`CrawlerJobConfig.non_official_website_domains`（`python/src/server/schemas/settings.py:190`）。
     - 安全與官方網址判斷：`is_official_company_website(url, config)`（`python/src/server/services/marketing/sales_pitch.py:55`，已內建 `_is_safe_public_url` SSRF 防護）。
     - 既有 0-Token 解析器：`resolve_official_website(company, current_url, config)`（`sales_pitch.py:75`，`telegram_lead_handlers.py:241` 已在呼叫）。
  2. **觸發時機與兩段式查詢（省額度）**：
     - 僅在 `status = 'qualified'` 且缺少 `is_official_company_website()` 合法官網／`contact_phone`／`contact_email` 時觸發（嚴禁對全量 104 職缺觸發）。
     - 第一優先呼叫既有 `resolve_official_website()`（0 LLM token）；僅在其無法取得合法官網或需要補公開 `phone`/`email` 時，才呼叫既有 `SYSTEM_MODELS["GROUNDING_TEXT"]` ＋ `types.Tool(google_search=types.GoogleSearch())`。
  3. **官網 URL 驗證門禁（Fail-Closed）**：
     - 缺 scheme 時自動補 `https://`；跟隨轉址後仍須通過 `is_official_company_website(final_url, crawler_config)` 與 HTTP `200`。
     - 逾時／斷線／非 `200`／命中黑名單者**不得寫入** `company_website`（亦不得將壞編碼 `contact_page_url` 寫入 DB）。
  4. **電話／Email 實體核對門禁（Zero Hallucination）**：
     - **禁止盲信 LLM JSON 直接入庫**：回傳之 `public_email`（大小寫不敏感）與 `public_phone`（取末 7 碼純數字比對）**必須在已驗證 `200` 之官網首頁或同網域聯絡頁 HTML/文字中實際出現**，方可寫入 `contact_email` / `contact_phone`。
     - 無法在頁面實體核對者一律留 `null`（寧可空白，絕不寫假窗口）。
  5. **連動影響已對帳（防改 A 漏 B）**：
     - 停寫 `104.com.tw/company/...` 進 `company_website` 後：`sales_radar_patrol.py:133` 已安全 fallback 至 `source_job_url`；`sales_radar_patrol.py:189` 與 `telegram_lead_handlers.py:228` 之 `if not lead.get("company_website")` 將終於正確觸發補抓；`enrichment_service.py:118` 同步改用 `is_official_company_website()` 計分。

### 6.3 驗收標準（已實證通過，2026-12-20）
- [x] `job104_client` 單測涵蓋 `switch="on" -> True`、`"off" -> False`、缺失 `-> None`、`403` 拋 `CrawlerBlockedException`，且不將 `104.com.tw/company/...` 寫入 `company_website`。
- [x] `internal_api` 單測涵蓋 `401` / `403`、`active-urls` 過濾、`mark-closed` 僅封存 `qualified`（不動 `contacted`）且冪等。
- [x] `grok_vm_lead_harvester` 單測涵蓋僅送出明確 `False` 之 URL，遇 `CrawlerBlockedException` 立即中止且不送出封存。
- [x] `enrichment_service` 單測涵蓋 `"completed"` 正確早退，且不以常數完整度分數覆蓋既有 `enrichment_score`。
- [x] 真實官網／窗口驗證單測涵蓋：自動補 `https://`、拒絕人力銀行網域、非 `200`/逾時不寫入、`email`/`phone` 未在頁面比對到時一律留 `null`（對齊 `拓緯` 雙重命中通過、`福又達` 未命中 email 留空）。
- [x] `ruff check`、`mypy src/`（315 檔 0 錯）、`pytest`（`61 passed`）、`preflight_cross_container.py`、`phase_audit.py --offline`（Exit 0）全綠。
- [x] 推送 `dev/twins`（`bc906a22`）並部署 HF 後，於 `pi4` 實跑 `sync_closed_qualified_leads`（`{'checked': 6, 'closed': 1, 'archived': 1}`），雲端實查 `94ovx`（靜安健康）轉為 `archived` + `job_closed_104`，其餘 `5` 筆保持 `qualified`，`archon_logs` 寫入 `leads_liveness_sync: completed`。

---

## 7. 跨步驟軌跡契約修復（`git log` 反向對帳，SSOT / DRY）

> **背景（2026-12-21 唯讀稽核，已退役 `lean_proofs/` @ `9a9a5c4a`）**：逐跳追蹤 `104 → lead_triage → sales_radar_patrol → telegram_lead_handlers → sales_pitch` 後，確認 2 處既有／副作用斷裂：

### 7.1 已驗證根因（Zero Guessing）
1. **`sales_radar_patrol.py:189` 空轉短路**：
   - `2b402a53`（2026-12-03）抽出 `lead_triage.py:166` 時硬寫 `"enrichment_status": "completed"`；`test_commercial_pipeline.py:52` 亦斷言此值。
   - `bc906a22`（2026-12-20）將 `enrichment_service.py:70` 對齊為 `in ("success", "completed")` 早退後，導致缺 `company_website` 或 `industry` 的新進 lead 直接被跳過。
2. **`sales_pitch` 上下文白名單漏傳窗口欄位（兩處呼叫端）**：
   - `26bc0df1`（2026-12-05）只接了 `company_website`；`bc906a22` 接上 `verify_and_enrich_contact()` 後，漏改 `telegram_lead_handlers.py:249` 與 `sales_radar_patrol.py:31-36` 的 `context` 白名單，導致剛核對寫回的 `contact_phone` / `contact_email` 未送入 `SalesPitchGenerator`（`sales_pitch.py:186-194`）。

### 7.2 最小修復範圍（6 檔，不改 `lead_triage.py:166` 契約）
1. `python/src/server/services/marketing/sales_pitch.py`：定義單一 SSOT 常數 `PITCH_CONTEXT_FIELDS`（涵蓋 `location`, `salary`, `contact_name`, `contact_phone`, `contact_email`, `industry`, `company_employees`, `company_website`, `identified_need`）與 `build_pitch_context(lead)` helper。
2. `python/src/server/services/system/telegram_lead_handlers.py:249` 與 `python/src/server/services/scheduler/jobs/sales_radar_patrol.py:31`：兩處共用 `build_pitch_context(lead)`。
3. `python/src/server/services/scheduler/jobs/leads_patrol.py:117`：`fetch_qualified_leads_since` 的 `.select(...)` 補入 `contact_phone, contact_email`。
4. `python/src/server/services/enrichment_service.py:70`：早退條件改為 `lead.get("enrichment_status") in ENRICHMENT_DONE_STATUSES and lead.get("industry") and lead.get("company_website")`。
5. 測試與軌跡契約：更新 `test_enrichment_service.py`（補「`completed` 但缺官網仍執行」案例）；於 `test_core_invariants.py` 新增 `build_pitch_context` 與 `enrich → contact_verify → pitch_context` 串接不變量測試。

### 7.3 驗收標準（已實證通過，2026-12-21）
- [x] `pytest` 一次全綠：`test_enrichment_service.py`（unit + integration）、`test_commercial_pipeline.py`、`test_telegram_lead_closed_loop.py`、`test_briefing_renderer.py`、`test_leads_patrol_and_triggers_batch4.py`、`test_core_invariants.py`（**`68 passed`**）。
- [x] `ruff check`、`mypy`（315 檔 0 錯）、`preflight_cross_container.py`、`phase_audit.py --offline`（Exit 0）全綠。

---

## 8. 穩定化、Readiness Gate 與 Non-Compensatory Lead Rubric 收斂（`2026-12-22`，原提交前綴 `phase-7.4` 已併入本 PRP）

### 8.1 Pi 4 邊緣穩定化與動態排程（`0cce6d21` / `ac3381f1` / `7bd11025`）
- **Wi-Fi 與電源診斷**：移除 `bootfs/user-data` 異常 `bootcmd`；啟用 `CHT15681_5G1`（priority `100`）+ `netplan-wlan0-CHT15681`（priority `10`）雙向 `autoconnect` 與 `*/5` 守門 cron；建立 `/etc/NetworkManager/conf.d/wifi-powersave-off.conf`（`wifi.powersave = 2`），實測 `brcmf_cfg80211_set_power_mgmt: power save disabled`。`vcgencmd get_throttled` 實測 `0x50000`（開機尖峰 3 次欠壓＋曾降頻），**待更換足瓦 5V/3A 電源＋短粗線材後複測至 `0x0`**。
- **SSOT / DRY 與 Readiness Gate**：移除 `pi4 .env` 3 行重複覆寫（`HARVESTER_BATCH_SIZE`、`HARVESTER_INGEST_TIMEOUT_SECS`、`HARVESTER_MAX_TOTAL_JOBS`）；`grok_vm_lead_harvester.py` 新增 `wait_for_api_ready()`（指數退避 + jitter 輪詢 `GET /health` 至 `200` 且 `ready==true`，上限 `1800s`，實機探針通過）；`rpi_run_harvester.sh` 解析 `.github/workflows/hf-restart.yml`（UTC → `Asia/Taipei`）動態同步 `crontab` 為 `21 7 * * *`（以腳本檔名 `rpi_run_harvester.sh` 比對，不依賴絕對路徑）。
- **12/22 實跑紀錄（第 1/3 天）**：`09:34–10:05 CST` 實跑 `150` 筆、`15/15 批 200 OK`、零 `429`、`saved=2`、`downstream_triggered=True`、`liveness checked=8 closed=0`。

### 8.2 統計檢定與非補償式規格落地（`da945f6c` / `89581f0a` / `b22457dd`）
- **實測根因（Cloud Supabase `n=111`）**：
  - 分布漂移（`<=11/30 n=43` vs `>=12/02 n=68`）：**`PSI = 0.6522`**（`>=0.25` 警戒線 2.6 倍）、**`KS D = 0.3461, p = 0.00255`**；`[80,100]` 由 `34.9%` 降至 `7.4%`。
  - 反向指標：`qualified (n=8)` vs `telegram_skipped (n=11)` 的 `enrichment_score` **`AUC = 0.330`**（`Cliff's δ = -0.341`），`emp` 中位數 `135 vs 70`、公開薪資中位數 `60k vs 44k`、雙北 `8/8 (100%)`。
  - 台灣市場對照（2025–2026）：入門執行帶 `50k–80k`、中階／架構／主管 `90k–150k+`；DB 公開薪資 `n=45`（`P75=70k, P90=86k`），`待遇面議` 佔 `56.8%`（`63/111`）。
- **實作範圍**（對應既有已執行 SQL `migration/20261222_phase_7_4_non_compensatory_lead_rubric.sql`）：
  1. `settings.py`（`CrawlerJobConfig`）：`LEAD_MIN_EMPLOYEES=50`、`LEAD_MIN_MONTHLY_SALARY_CAP=80000`、`LEAD_MIN_OPEN_SALARY_FLOOR=60000`。
  2. `lead_triage.py`：抽出共用 `parse_monthly_salary_bounds()`（DRY 重用於 `detect_title_inflation_warning()`）；Layer 1.5 Pre-LLM 硬閘門擋 `<50 人`、封頂 `<80k`、`元以上 <60k`（`面議` 與 `暫不提供` 放行）。
  3. `prompts/__init__.py` & `lead_evaluator.py`：不封殺特定產業，導入 `LeadRoleLevel` / `LeadTechDepth` `StrEnum`（通過 Step 8 SSOT）；`LeadJudgeResult.is_qualified` 實作 Non-Compensatory Veto（`ic_executor` 或 `shallow_glue` 任一成立即否決）；`decisions_client` 僅 `C`/`X` 早退，`A`/`B` 必補跑 `ALICE_LEAD_JUDGE` JSON。
  4. `job_board_service.py`：攔截 `judge_result.category == "X" or veto_reason is not None`，防止否決項目漏入 `qualified`。
- **雲端處置**：已封存 6 筆不符名單（`龍星`、`正風`、`輝葉`、`福又達`、`拓緯`、`全日物流`），剩餘 `qualified=2`（`士盟`、`衛利`）。

### 8.3 驗收標準（已實證通過，2026-12-22）
- [x] `ruff check src/ tests/`、`mypy src`（316 檔 0 錯）、`phase_audit.py --offline`（Exit 0，Step 8 SSOT 通過）。
- [x] `pytest`：`test_phase_5_14_lead_scoring.py`、`test_job_board_service.py`、`test_commercial_pipeline.py`、`test_phase_5_23_leads_ingest.py`（**`63 passed`**）；`test_decisions_api_fallback.py`（**`4 passed`**）。
- [x] HF Space `/health` 部署 `b22457dd` 通過（`HTTP 200`, `ready=true`, `schema_valid=true`）；雲端 SQL 實測生效且 `.format()` 無 `KeyError`。
- [ ] 待辦：更換 `pi4` 足瓦 5V/3A 電源至 `vcgencmd get_throttled` 回傳 `0x0`；觀察 `12/23`（首次 `07:21` 冷啟動＋新 rubric）與 `12/24` 完成連續 3 天驗收。
