# Phase 7.4: 統一報告品質門禁（Unified Two-Layer Report Quality Gates）與分數落盤 PRP

**Status**: **原訂驗收項 8/8 正式結案（2027-01-02）**。[PR #701](https://github.com/info-vin/Archon/pull/701) 已合併並部署，正式 HF `576b6415` 已含月報 USD 誤判修補；修補後之自然月報驗證與重複記帳問題獨立追蹤，後續改善見 [Phase 7.6](Phase_7.6_Business_Review_and_Decision_Followup.md)。
**Date**: 2027-01-02（原案 2026-12-22）
**Evidence Base**: `git log`（`e552dc4f`, `e97859f9`, `62b71875`, `c68699e1`）× Cloud Supabase `archon_tasks`（`194f21ef`, `a7d65587`, `6d5968f0`）× 程式碼實體（`report_guardrail.py`, `report_service.py`, `agent_service.py`, `blog_research_audit.py`, `wbr_settings.py`）

後續規劃見 [Phase 7.6 經營月報與週報改善](Phase_7.6_Business_Review_and_Decision_Followup.md)。

---

## 1. 問題定義與實證證據（Zero Guessing）

1. **規則分岔（`2026-12-11` 同日開發斷裂）**：
   - `e552dc4f`（`11:11`）與 `e97859f9`（`11:28`）替 **WBR 週報 / Daily 日報 / Monthly 月報** 建立的 gate **只有 Layer 1 純字串檢查**（篇幅、表格欄名、公司名、禁用詞），**沒有**語義／因果／數字一致性審查。
   - `62b71875`（`16:22`）把 **Blog 文章** 升級為 **Layer 1 硬規則 + Layer 2 LLM E-E-A-T Judge + 針對性重寫 + 分數落盤**，但未回套到報告管線。
   - `c68699e1`（`2026-12-21`）僅將 `score_wbr/daily/monthly` 抽離至 `report_guardrail.py`，仍無 Layer 2 與 DB 落盤。
2. **實際故障案例（`2026-12-20` 週報 `194f21ef` & `2026-12-21` 日報 `a7d65587`）**：
   - 週報把 `contacted=0` 硬推論成 `SalesBot 429 阻斷外聯`、內文寫 `WoW 0%` 表格寫 `N/A`、未標示 `$0.80` 是日預算或週預算，**重算 `score_wbr_report()` 仍拿到 `(100, [])`**。
   - `report_service.py:240-347` 算完 `score` 與 `reasons` 後**只在記憶體使用**，未寫入 `archon_tasks.metadata`（實查皆為 `{}`）與 `log_details`。
   - `agent_service.py:312-322` 在 Daily 結案時只把 `gated_daily` 發往 Telegram，**未回寫覆蓋 `archon_tasks.description`**，導致 DB 永遠停在 `DAILY_EXECUTIVE_SUMMARY_DEFAULT` raw context（且 `pm_prompts.py:37` 有錯字 `商業開發線告`）。
3. **無 gate 的既有報告**：
   - `leads_patrol.py`（Bob 每日市場情報）、`sales_radar_patrol.py`（Alice 商業雷達）、`sentinel_patrol.py`（商業哨兵）、`patrol.py`（Token 成本分析）目前 `0` 處呼叫 `score_*` / `GuardrailService`。

---

## 2. 作業閉環圖（As-Is 斷層 vs To-Be 統一閉環）

```mermaid
flowchart LR
    subgraph ASIS["As-Is（現況斷層）"]
        A1["Report / Patrol 產出"] --> A2["WBR/Daily/Monthly<br/>僅 Layer 1 字串檢查"]
        A2 --> A3["score / reasons 用完即丟<br/>metadata = {}"]
        A3 --> A4["Daily 未回寫 description<br/>DB 殘留 raw context"]
        A5["Market / Radar / Sentinel / Token<br/>0 gate 直接送出"]
    end

    subgraph TOBE["To-Be（標準 4 階段：Format → Fact → Repair+KeepBetter → Persist）"]
        B1["1. 初稿產生 (Draft v0)"] --> B2["2. L1 確定性格式檢查 (0 Token)<br/>report_guardrail.py"]
        B2 -->|"L1 失敗（不浪費 L2 Token）"| B4["4. Targeted Repair (最多 1 次)<br/>攜帶 L1/L2 具體錯誤"]
        B2 -->|"L1 通過"| B3["3. L2 事實／因果／一致性 Judge<br/>(共用 helper)"]
        B3 -->|"L2 通過"| B7["6. Persist Audit Trail + Final Text<br/>archon_tasks.metadata.quality_audit<br/>(含 initial/final score, rewritten, git_sha, reasons)"]
        B3 -->|"L2 失敗"| B4
        B4 --> B5["5. 再驗證 (L1 → 若過再 L2)<br/>Keep-Better: final >= initial 才採用"]
        B5 --> B7
        B7 --> B8{"final_score >= SSOT gate?"}
        B8 -->|"是"| B9["status=done + 發送 Telegram"]
        B8 -->|"否"| B10["status=review + held_for_review=true<br/>附真實 reasons 警示（不靜默放行）"]
    end
```

---

## 3. 複用既有資產（零造輪子・嚴守 SSOT / DRY）

| 職責 | 直接複用既有模組（不新造平行框架） | 最小調整範圍 |
|---|---|---|
| **門檻與設定 SSOT** | `python/src/server/schemas/wbr_settings.py`（`WBRBenchmarkConfig` / `DailyReportConfig` / `MonthlyReportConfig`） | 補齊 `enable_fact_judge: bool` 開關與 `prompt` SSOT 鍵 |
| **Layer 1 規則評分** | `python/src/server/services/report_guardrail.py` | 保留既有 L1；新增共用 `evaluate_fact_consistency_judge()`（對標 `blog_research_audit.py:46-68`） |
| **兩層 Cascade & 重寫** | `python/src/server/services/report_service.py` | 將 `enforce_daily_quality_gate()` 與 `_enforce_map_reduce_quality_gate()` 收斂為**單一共用 helper**（`run_two_layer_report_gate()`），回傳 `(content, passed, audit_dict)` |
| **Daily 結案回寫** | `python/src/server/services/agent_service.py:312-322` | 將 `gated_daily` 與 `quality_audit` 寫回 `archon_tasks`（`description` + `metadata`），修掉 DB 殘留 raw context |
| **錯字修復** | `python/src/server/prompts/pm_prompts.py:37` | `商業開發線告` → `商業開發線報` |
| **DB Schema** | **零新表、零新欄位** | 複用既有 `archon_tasks.metadata`（`jsonb`）儲存 `quality_audit: {score, min_score, passed, layer2_used, reasons, evaluated_at}` |

---

## 4. 分波實施範圍（避免一次改爆）

- **Wave 1（核心閉環：Daily / Weekly / Monthly）**
  1. 抽出共用 `run_two_layer_report_gate()`，統一 Layer 1 → Layer 2 事實／因果／一致性 Judge → 單次針對性重寫 → 再驗證。
  2. Layer 2 Judge 必檢 3 項：**① 因果歸因是否被 `context_text` 實體數據支持（禁把 `429` 推論成 `contacted=0`）**、**② 內文與表格數字／WoW 是否前後一致**、**③ 預算／基準單位（日 vs 週）是否明確標示**。
  3. 統一將 `quality_audit` 寫入 `archon_tasks.metadata` 與 `archon_logs.details`；**Daily** 結案回寫 `description = gated_daily`。
  4. **未達標處理一致化**：Daily / Weekly / Monthly 皆不 silently send；未達標統一 `held_for_review=true`、`status="review"`（不再只有 `logger.warning` 後照送）。
  5. 修復 `pm_prompts.py:37` 錯字 `商業開發線告`。
- **Wave 2（統一 `blog_posts.generation_metadata.quality_audit` — 已落地，SSOT / DRY）**
  - 複用共用 `report_guardrail.build_quality_audit_payload()`，將 `blog_generator.py`（`draft_daily_market_report`）與 `blog_research_audit.py`（`revise_rejected_blog`）對齊同一套 `quality_audit` schema（含 `final_score / min_score / passed / reasons / git_sha / evaluated_at`，零新表、零重複 LLM Judge）。
  - *註：`leads_patrol.py` 僅建立 `LEADS_PATROL_PROMPT` 工單，本文由 `BlogGenerator` 產出並審查；`sales_radar_patrol` 與 `sentinel_patrol` 屬確定性渲染，不需 LLM Judge。*

---

## 5. 驗收標準（Zero Fake Verification）

- [x] **反事實回歸驗證（真實 `2026-12-20` 週報 `194f21ef`）**：L1 給 `(100, [])`，實跑 L2 `evaluate_fact_consistency_judge()` 給 **`(53, ['...429...編造因果...', '...缺乏 Context 支持...', '...滯留潛客標準值未定義...'])`**。
- [x] **4 階段順序／Keep-Better／L2 離線誠實測試**：`test_phase_74_four_stage_gate_order_keep_better_and_audit_fields` 通過（L1 失敗不打 L2、重寫退化不覆蓋初稿、L2 不可用記錄 `layer2_used=False`）。
- [x] **確定性門禁**：`ruff check src/ tests/`、`mypy src`（317 檔 0 錯）、`test_wbr_report_context.py` + `test_agent_service_routing.py`（**`12 passed`**）、循環依賴實跑 `ALL_IMPORTS_OK`。
- [x] **大型檔案瘦身（`40dfb4ca`）**：`report_service.py`（`396L→319L`）、`report_guardrail.py`（`359L`）、`agent_service.py`（`395L→232L`）、`agent_workflow_runner.py`（`204L`），全數低於 `360L` 預警線。
- [x] **Code Review**：已完成 `40dfb4ca` 唯讀 `code-review`（無 Blocker / Medium，LGTM）。
- [x] **Weekly**　正式任務已寫入正文、品質稽核及送審狀態，見第 6 節。
- [x] **Daily**　自然排程已寫入正文、品質稽核及送審狀態，內容另列缺口。
- [x] **Monthly**　2027-01-01 09:00 自然排程執行，正文、品質稽核、送審狀態與日誌已核對，見第 8 節。

---

## 6. 2026-12-27 正式稽核與部署紀錄

- **正式環境實查事實（`2026-12-22`–`12-26`）**：
  - 正式環境 Daily 5/5 皆有回寫正文，但 **0/5 持久化 `metadata.quality_audit`**。
  - 根因定位：`python/src/server/services/projects/tasks/update_logic.py` 之 `TaskUpdateFieldsDTO` 與欄位白名單漏掉 `metadata`，導致 `agent_workflow_runner.py` 與 `report_service.py` 傳入之 `metadata` 在更新層被靜默丟棄；且兩處呼叫端未檢查 `task_service.update_task` 失敗回傳。
- **已部署的修復與隔離測試**　PR #696 合併後，Weekly 在 #697（`ec7a9941`）、Daily 在 #699（`4d7ca31a`）驗證。
  - `python/src/server/services/projects/tasks/update_logic.py`：`TaskUpdateFieldsDTO` 與 `_build_update_payload` 補齊 `metadata`（型別校驗為 `dict` 並與 `current_task.metadata` 合併保留舊鍵）；外部 API `UpdateTaskRequest` 維持不暴露 `metadata`，未放寬外部任意覆寫。
  - `python/src/server/services/agent_workflow_runner.py` 與 `python/src/server/services/report_service.py`：Daily／Weekly／Monthly 皆僅送新增 `metadata` 鍵（`quality_audit`、`held_for_review`），由 `update_logic.py` 集中與當前 DB `metadata` 合併以避免記憶體舊值覆寫 DB；`update_task` 失敗時 fail-fast 拋錯，不得報成功或發送 Telegram（含不觸發 Daily Fallback）；保留原 `done`／`review` 狀態規則。
  - 隔離單元測試已實測到實際 `archon_tasks` update payload（涵蓋 `done`、`review`、舊 metadata 保留、寫入失敗阻斷發送與外部 `UpdateTaskRequest` 隔離）。
- **Weekly 正式驗證**　15:18:59（台北）建立 `a8cb33ed-6807-42b4-8b3c-55e718410fc5`。唯讀查詢 `archon_tasks`，正文 1,188 字元，`status=review`、`metadata.held_for_review=true`。稽核版本 `ec7a9941`，初始與最終分數皆 85，門檻 95，已重寫並保留，`passed=false`。
  - 評分器回報「未點名具體待推進或滯留企業名稱」，但正文實際提到南山人壽和玉山銀行。`report_guardrail.run_two_layer_report_gate` 先檢查 L1，低於門檻即跳過 L2。兩次均低於門檻，`layer2_used=false` 符合規則。離線對照 85 與 95 分，L2 分別呼叫 0 與 1 次。

### 12/27 Weekly 正文與資料對帳

以下用 15:18:04 台北時間為近似切點，按七日區間查正式庫。未保存當時完整提示與初稿，無法還原名單排序或逐字比對重寫前內容。

| 檢查 | 結果 |
|---|---|
| 公司名稱 | 兩家公司在正式庫皆為 qualified。用正式名稱與正文離線重算，`extract_short_company_names` 漏掉以括號開頭的名稱，且把底線連接的銀行別名串在一起，重現 85 分。這是可重現的漏判情境，無法證明當次提示包含這兩筆。 |
| 初篩與外聯 | 本期 24 筆 qualified、22 個不同公司名稱，前期 1 筆。+2300% 是筆數增幅，不能寫成 24 家。1 筆 contacted 是本期新增名單的狀態，無法推論所有外聯活動。 |
| 成本與任務 | 已記帳成本由 USD 0.503464 降至 0.438899，初篩決策 0.222367，約占 51%。依 updated_at，本期 23 筆任務中失敗 0 筆，前期 213 筆中失敗 2 筆。 |
| 403 因果 | 12/23 11:13:38 有 104 WAF／限流紀錄。兩家公司當日 00:41:20 已入庫，此後至週報切點仍新增 12 筆 qualified。無法據此推論請求過頻、特定企業被阻擋、外聯或成本變化由 403 所致。 |
| 送審與用量 | 任務與 report-service 日誌的品質稽核一致。摘要發送條件未滿足，未取得 Telegram 端回執。送審前已生成 Podcast。報告日誌列輸入 14,981、輸出 833，15:18–15:20 的 token_usage 僅見 NexusOracle 與 TTS，無法逐筆核對生成及重寫費用。 |

落庫通過僅證明保存了結果。公司名稱辨識、計數單位、因果佐證與生成用量對帳仍待處理。保留原始週報及稽核結果。

### 12/27 Daily 正文與資料對帳

16:18:05 台北時間 HF 自然觸發，16:18:15 建立 `beacf7dc-38c0-4d3c-9cc0-65b0dfc727cc`。正式庫正文 582 字元，初始及最終 100 分，門檻 85，`layer2_used=true`、未重寫、`held_for_review=false`、`status=done`。HF 有 Telegram 派送日誌，未核對收件端。另有儲存代理輸出的授權警告，仍須獨立核對該寫入路徑。

- 當日新增 0 筆、10 篇草稿、8 篇已發布、前 24 小時記帳 USD 0.011916，與正文四捨五入結果相符。
- `report_context.fetch_leads_context` 只列前 5 筆樣本。正文卻寫庫存 5 家，正式庫實有 26 筆 qualified、24 個不同公司名稱。L2 未攔下此錯誤，100 分不能作為內容正確的證明。

---

## 7. 2026-12-31 過去一週 Git Log 對帳（`2026-12-24` → `2026-12-31`）

| 指標 | 實測數值 |
|---|---|
| 驗收項勾選進度 | **7 / 8（87.5%）**（僅 `Monthly` 未勾選） |
| 過去 7 日已合併 PR | **#696**（`33ce2cb4`）、**#697**（`ec7a9941`）、**#698**（`ff593ff5`）、**#700**（`71776cda`） |
| 修復合併 | [#701](https://github.com/info-vin/Archon/pull/701) 於 12/31 08:22 合併至 `dev/twins`（`e1dcb7b9`），[HF 部署成功](https://github.com/info-vin/Archon/actions/runs/52869775235) |
| PR #701 差異 | 全部 34 檔（+2,831 / -714）。其中 `3e681dc4`、`1ed41867` 涉及 32 個 Python 檔（+2,817 / -713），另有 `7a734cc9` 的兩份 PRP |
| 正式 HF 部署版本 | 12/31 08:27 台北時間，[#703 部署](https://github.com/info-vin/Archon/actions/runs/52870150705)後為 `ad4b6ebc`，包含 #701。HF 回報 RUNNING、`ready=true`、`schema_valid=true`，回執協議探測通過 |
| 回歸與自然排程 | 合併版本的報告、內部 API、採集派送及日誌測試共 85 項通過。08:26:50 HF 日誌確認載入 `monthly_executive_summary`，實際月報內容與落庫仍待驗 |
| 下一個自然排程驗收點 | **`2027-01-01 09:00 CST`（Monthly 月報）** |

## 8. 2027-01-01 月報自然排程驗收（台北時間）

依 `21c655c1` 分列落庫與內容查核，沿用 `f2cdfff0` 的自然排程驗收條件。第 7 節為 12/31 快照。以下由正式庫唯讀查得，未手動觸發或重送。

| 時間 | 正式證據 |
|---|---|
| 09:00:03.549 | `archon_settings.SCHEDULER_LEASE_MONTHLY_EXECUTIVE_SUMMARY` 取得執行鎖，符合每月 1 日 09:00 觸發條件 |
| 09:01:01–09:01:02 | 完成稽核，該期同標題任務僅 1 筆，ID `acfb8b10-5356-416d-88e6-ddd11ff25dc0` |
| 09:01:04.668 | 當日 `report-service` 月報日誌 1 筆，run `report-monthly-e844369f`，任務 ID、quality_audit、用量摘要均與任務一致 |
| 09:01:06.072 | `LAST_RUN_MONTHLY_EXECUTIVE_SUMMARY` 完成時間。此版本送審分支不符合摘要派送條件，未核對 Telegram 收件端 |

[07:21 啟動](https://github.com/info-vin/Archon/actions/runs/53054676957) 為 workflow_dispatch，[11:49 重啟](https://github.com/info-vin/Archon/actions/runs/53084521291) 為 schedule。下午 HF RUNNING、health ready/schema_valid 均 true，版本 `aab645aa`。HF 串流僅見重啟後載入，等待後逾時，未取得 09:00 原始行。上午執行依據為排程器鎖、完成鍵與同時段任務及日誌。

### 正文與記帳查核

- 以台北 12/02 09:00 至 01/01 09:00 左閉右開近似當時 30 天窗口，按查詢時狀態復核。qualified 28 筆、26 家，切點前全量 qualified 同為 28 筆、26 家。新進名單 contacted 1、converted 0，無法據此判定全部外聯活動。4,551 筆用量帳合計 USD 2.179409，除以 28、26 後分別四捨五入為 0.0778、0.0838，與正文相符。未取得原始上下文快照。
- 本次產報用量另計。按 run_id 查得 8 列，43,585 輸入、1,348 輸出，合計 44,933 tokens。僅 6 個不同 request_id，`report_monthly_map_sales-b8d05d59` 與 `report_monthly_map_marketing-300e2e76` 各有兩列相同 token 數及金額。逐列加總 USD 0.016446，摘要 USD 0.016445。即使 usage_confirmed=true，實際呼叫次數與供應商扣費仍待釐清，未刪改帳目。

### 月報誤判與回歸

唯讀查詢 `archon_tasks` 的 `[Monthly] Executive Summary (2026-12-02 ~ 2027-01-01)`，台北 09:01:01 稽核版本 `af2f8c4b`。初稿 40，採用重寫稿 70，門檻 95，`review`、`held_for_review=true`。整輪 `layer2_used=true`，入選稿 `selected_layer2_used=false`。現有最終理由無法還原初稿全部扣分。

正文 284 字，無「未追蹤」。同列 `$0.0778 USD`、`$0.0838 USD` 間的文字符合舊版成對美元符號規則。月報基分 50 + 焦點 20 + 成果 15 − 違規 15 = 70，另失去乾淨稿加分 15。共用 `has_latex` 現排除標明 USD 的價格前綴，月報分列兩種原因。使用 git show 取出 af2f8c4b 的評分器，對同份正式正文以預設設定、空 context 重現 70 分及原理由，工作樹呼叫 `score_monthly_report` 得 `(100, [])`。未重放原始上下文、L2 或推送，未修改正式任務。

`test_wbr_report_context.py::test_monthly_usd_amounts_and_forbidden_content` 五例修補前全失敗，修補後全通過，含兩筆美元、代數式、數字式、分數及禁詞。
