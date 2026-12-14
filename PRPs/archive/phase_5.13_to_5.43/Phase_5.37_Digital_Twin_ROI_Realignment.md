# Phase 5.37: 數位雙生系統全域去重、SSOT 對齊與高 ROI 重構 (PRP)

> **狀態**：**Completed（已完成 Wave 0～2 實作與實機驗證）**
> **核心原則**：不重造輪子、不虛假覆蓋率（砍掉 100 支灌水靜態 YAML）、不改 A 壞 B、嚴守 SSOT／DRY、**保留本機 Docker 104 爬蟲（台灣 IP 避開 WAF）與 11 支真實業務端到端流程**。

---

## 1. 現況實體盤點 (As-Is — 全數實查、零猜測)

| 問題位置 | 實體證據 | 造成的技術債與負 ROI |
| :--- | :--- | :--- |
| **[Dockerfile.twin](file:///Users/vincenta/GoogleKwok022/Archon/Dockerfile.twin)** & **[docker-compose.yml:280-313](file:///Users/vincenta/GoogleKwok022/Archon/docker-compose.yml#L280-L313)** | 基於舊 `python:3.11-slim-bookworm` 且僅裝 4 個套件（缺 `pydantic`、`httpx`、`pyyaml`）；[Makefile:266](file:///Users/vincenta/GoogleKwok022/Archon/Makefile#L266) `make twin-scout` 早已改走 `docker exec archon-server` | 無法建置與執行的幽靈容器定義，重複維護兩套 Playwright 環境 |
| **[level_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/level_generator.py)** & `scripts/twin_scenarios/05_generated_levels/` | 4 個 `for` 迴圈產出 **100 支重複 YAML**：Campaign A（40 支，12 種角色路由組合重複且 `analysis.type="static"` 未斷言 403）、Campaign B（30 支重複）、Campaign C（20 支一模一樣）、Campaign D（10 支一模一樣） | 製造「100 關測試」的虛假安全感，實際只開頁面 `sleep` 就回傳 `WORKFLOW_SUCCESS` |
| **[simulator_runner.py:24-48](file:///Users/vincenta/GoogleKwok022/Archon/scripts/simulator_runner.py#L24-L48)** | 自行重寫 `is_hf_awake()` 並硬編碼 `time(0, 18)` ~ `time(6, 41)`；預設掃描 `05_generated_levels/` | 重造輪子＋硬編碼時間窗，未複用既有排程 SSOT |
| **[twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py)** | 第 94 行 Bob 快照誤查 `leads` 而非 `blog_posts`；第 460 行硬編碼 `"gemini-3.1-flash-lite"`；檔內重複 3 次 `create_client(url, key)` | Bob 數據對帳失準、違反 Model SSOT、重複連線樣板 |
| **[card_battler_verify.yaml](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scenarios/01_stateless_patrols/card_battler_verify.yaml)** | 仍等待已被 Phase 5.36 移除的 `iframe[title='Archon AI Card Battler Game']` | 執行必敗的過時場景 |

---

## 2. 目標全域架構 (To-Be)

```mermaid
flowchart TD
    Trigger["觸發來源：make twin-scout / make twin-simulator / 發版後煙霧巡檢"] --> Container["統一複用既有 archon-server 容器 (內建 Python 3.12 + Chromium)<br/>拔除失效 Dockerfile.twin 與 archon-twin-scout"]

    Container --> Mode{"執行模式"}
    Mode -->|"--zero-token 公開頁煙霧"| PublicSmoke["\$0 Token Playwright 驗證：<br/>Landing / Solutions / Blog / #/game/card-battler<br/>斷言 HTTP 200 + 0 Console Error + naturalWidth > 0"]
    Mode -->|"--mode audit (DB vs UI)"| AuditScout["twin_scout.py (SSOT / DRY)：<br/>Alice->leads, Bob->blog_posts, DevBot->archon_tasks<br/>數字吻合即短路跳過 LLM Vision ($0 Token)"]
    Mode -->|"make twin-simulator"| RealScenarios["11 支真實業務端到端 YAML (01_ ~ 04_)<br/>砍除 100 支 05_generated_levels 灌水檔<br/>複用 scheduler/utils.py is_hf_awake SSOT"]

    PublicSmoke --> Notify["異常才觸發 TelegramService 告警 + 寫入 archon_logs"]
    AuditScout --> Notify
    RealScenarios --> Notify
```

### 精簡保留的 **11 支** 高價值業務端到端 YAML（`111 → 11`，移除 90% 雜訊）
1. `01_stateless_patrols/`（**1 支**）：[card_battler_verify.yaml](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scenarios/01_stateless_patrols/card_battler_verify.yaml)（更新為驗新版 React《AI 導入決策沙盤》標題與圖片 `naturalWidth > 0`）。
2. `02_stateful_daily/`（**4 支**）：`alice_auto_fetch.yaml`、`bob_market_report.yaml`、`check_workbench_video.yaml`、`marketing_chat.yaml`。
3. `03_governance/`（**1 支**）：`fanout_executive_summary.yaml`。
4. `04_persona_workflows/`（**5 支**）：`alice_hunter_mode.yaml`、`alice_visit_log.yaml`、`bob_pitch_generation.yaml`、`charlie_approval_guard.yaml`、`david_rbac_matrix.yaml`。

### 2.1 數位雙生活化閉環設計（Activation — 不只是清債，而是真的用起來）
僅清理檔案不會產生價值，必須透過以下 **3 條零新輪子接線** 把雙生活化：
1. **線上生產端 `$0 Token` 煙霧巡檢 (`make twin-smoke` / `--zero-token`)**：
   - 直接針對線上 Vercel（`/#/landing`、`/#/solutions`、`/#/blog`、`/#/game/card-battler`）與 HF Space API（`/health`、`/api/game/public/daily-deck`）跑無頭瀏覽器快篩（HTTP 200、0 Console Error、所有 `<img>` `naturalWidth > 0`），**0 次 LLM 呼叫、15 秒內完成**，納入發版與 `audit-qa` 驗收。
2. **異常即時推播 Telegram（複用 `TelegramService`）**：
   - 拔除 [twin_scout.py:519-537](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py#L519-L537) 已過時的 `min_xp_level: 0` RPG 假回饋迴圈。
   - 改為一旦 `--zero-token` 或 `--mode audit` 抓到線上 404／白畫面／`PARITY_MISMATCH`，直接複用既有 `TelegramService.send_message()` 推播告警到手機，終結只寫入沒人看的 `.twin/diagnostics/*.md` 孤島。
3. **本機 104 爬蟲＋DB 筆數短路對帳**：
   - 保留本機 Docker 台灣 IP 跑 `alice_auto_fetch`；修準 `twin_scout.py` Bob 快照（`blog_posts`）與 Alice 快照（`leads`）後，利用既有的 Short-circuit Parity Gate（UI 數字吻合 DB 即跳過 Gemini Vision）達成低成本實機對帳。

---

## 3. SSOT、DRY 與防「改 A 壞 B」對帳

1. **`Makefile` 與 `scripts/` 連動對帳**：
   - `Makefile` 第 287–293 行 `twin-gen-levels` 與 `twin-simulator` 必須同步調整：`twin-simulator` 改為掃描 `scripts/twin_scenarios/01_`～`04_`（11 支真實場景），並移除失效的 `twin-gen-levels` / `scripts/level_generator.py`。
   - `.agents/skills/twin-scout/SKILL.md` 同步移除過時的「產生 100 個關卡 (`make twin-gen-levels`)」說明，對齊真實 11 支場景與 `--zero-token` 模式。
2. **SSOT 複用清單（零新輪子）**：
   - 資料庫連線：複用 `src.server.services.client_manager.get_supabase_client`（移除 `twin_scout.py` 內 3 處重複 `create_client(url, key)`）。
   - 模型名稱：複用 `src.server.config.model_ssot.SYSTEM_MODELS["DEFAULT_TEXT"]`。
   - HF 休眠判斷：檢查並複用既有排程 SSOT（`SchedulerConfig.hf_sleep_start` / `hf_sleep_end`）取代 `simulator_runner.py` 硬編碼 `time(0, 18)` ~ `time(6, 41)`。
3. **本機 104 爬蟲不受影響**：全程不更動 `SchedulerService` Category 1–3、`alice_auto_fetch` 與本機台灣 IP 爬取邏輯。

---

## 4. Pre-Action Risk Assessment & 分波執行計畫

### 風險評估
1. **移除 `Dockerfile.twin` 或 `05_generated_levels/` 破壞 CI / `Makefile` / `phase_audit.py`**：
   - *前置驗證*：`grep -rn "Dockerfile.twin\|archon-twin-scout\|level_generator\|05_generated_levels" .` 確認所有參照點（目前僅 `docker-compose.yml`、`Makefile`、`simulator_runner.py`、`twin-scout/SKILL.md`）。
2. **`simulator_runner.py` 改讀 `01_`～`04_` 後，無需登入與需登入 YAML 混合導致執行失敗**：
   - *防禦*：確保 `simulator_runner.py` 遞迴收集 `01_`～`04_` 合法 `.yaml` 並保留 `--scenario` 單點過濾與 `YAMLScenarioRunner` 原介面。

### 分波執行計畫（待核准後啟動）
- **Wave 0（停損清理幽靈設施與灌水 YAML）**：
  - 刪除失效 `Dockerfile.twin` 與 `docker-compose.yml` 中的 `archon-twin-scout` 區塊。
  - 刪除 `scripts/level_generator.py` 與 `scripts/twin_scenarios/05_generated_levels/`（100 支假重複檔）。
  - 更新 `Makefile`（移除 `twin-gen-levels`，`twin-simulator` 改跑真實場景）與 `.agents/skills/twin-scout/SKILL.md`。
- **Wave 1（SSOT、DRY 與場景對齊）**：
  - 修正 [scripts/twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py)：Bob 快照改查 `blog_posts`、複用 `get_supabase_client()` 與 `SYSTEM_MODELS["DEFAULT_TEXT"]`、加入 `--zero-token` 公開頁煙霧驗證。
  - 修正 [scripts/simulator_runner.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/simulator_runner.py)：移除硬編碼 `is_hf_awake()` 改接 `SchedulerConfig` SSOT，場景來源改掃描 `01_`～`04_`（11 支）。
  - 更新 [card_battler_verify.yaml](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scenarios/01_stateless_patrols/card_battler_verify.yaml) 對應新版《AI 導入決策沙盤》。
- **Wave 2（實體驗證與門禁公證）**：
  - 執行 `ruff check`、`make phase-audit`、`make test-be`、`docker compose config --quiet`。
  - 實跑 `get_workflow_snapshot` 唯讀對帳與 `twin_scout.py --zero-token` 實機煙霧驗證（0 筆 404 / `naturalWidth > 0`）。

---

## 5. 驗收標準 (Acceptance Criteria)
- [x] `Dockerfile.twin`、`archon-twin-scout`、`scripts/level_generator.py` 與 100 支 `05_generated_levels/` 已清理，且 `docker compose config --quiet` 通過。
- [x] `scripts/twin_scenarios/` 僅保留 11 支真實業務端到端 YAML，且 `card_battler_verify.yaml` 對應新版 React 沙盤。
- [x] `twin_scout.py` 與 `simulator_runner.py` 0 硬編碼模型／休眠時間窗／重複 `create_client`，Bob 快照實查回傳 `blog_posts` 筆數。
- [x] `ruff`、`make phase-audit`、`make test-be` 與 `make twin-smoke`（`--mode smoke`）實機驗證全數通過（無虛假跳過或寬鬆斷言）。
