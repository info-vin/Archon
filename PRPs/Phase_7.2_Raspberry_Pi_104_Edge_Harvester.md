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
- [ ] `archon_logs` 連續 3 天無雙邊重複抓職缺、無新增 `SalesBot 429`。（`crontab` 已掛每日 `09:30 CST`，待滿 3 天後實查）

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
