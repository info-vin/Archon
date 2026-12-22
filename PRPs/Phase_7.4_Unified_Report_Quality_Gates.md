# Phase 7.4: 統一報告品質門禁（Unified Two-Layer Report Quality Gates）與分數落盤 PRP

**Status**: Draft — 待確認作業閉環圖後開始實作（**尚未修改任何程式碼**）  
**Date**: 2026-12-22  
**Evidence Base**: `git log`（`e552dc4f`, `e97859f9`, `62b71875`, `c68699e1`）× Cloud Supabase `archon_tasks`（`194f21ef`, `a7d65587`, `6d5968f0`）× 程式碼實體（`report_guardrail.py`, `report_service.py`, `agent_service.py`, `blog_research_audit.py`, `wbr_settings.py`）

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
- **Wave 2（收斂 `leads_patrol.py` Bob 每日市場情報 — 已實查結論，避免重複造輪子）**
  - 經實查 [leads_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/leads_patrol.py#L182-L203)：該任務僅建立派工 Prompt 工單（`LEADS_PATROL_PROMPT`），**真正報告本文是在 `BlogGenerator.draft_daily_market_report`（`blog_generator.py:249` / `blog_research_audit.py:205`）產出**，且已內建兩層審查（Layer 1 `score_b2b_article` + Layer 2 E-E-A-T Judge）並落盤 `ai_score`。
  - 故不在 `leads_patrol.py` 重複掛載 LLM Judge（防止把 Prompt 指令誤當報告評分，浪費 Token）。
  - *註：`sales_radar_patrol`（純結構化模板）與 `sentinel_patrol`（規則告警）屬於確定性渲染，不需要 LLM Layer 2 Judge（YAGNI）。*

---

## 5. 驗收標準（Zero Fake Verification）

- [x] **反事實回歸驗證（真實 `2026-12-20` 週報 `194f21ef`）**：L1 給 `(100, [])`，實跑 L2 `evaluate_fact_consistency_judge()` 給 **`(53, ['...429...編造因果...', '...缺乏 Context 支持...', '...滯留潛客標準值未定義...'])`**。
- [x] **4 階段順序／Keep-Better／L2 離線誠實測試**：`test_phase_74_four_stage_gate_order_keep_better_and_audit_fields` 通過（L1 失敗不打 L2、重寫退化不覆蓋初稿、L2 不可用記錄 `layer2_used=False`）。
- [x] **確定性門禁**：`ruff check src/ tests/`、`mypy src`（317 檔 0 錯）、`test_wbr_report_context.py` + `test_agent_service_routing.py`（**`12 passed`**）、循環依賴實跑 `ALL_IMPORTS_OK`。
- [x] **大型檔案瘦身（`40dfb4ca`）**：`report_service.py`（`396L→319L`）、`report_guardrail.py`（`359L`）、`agent_service.py`（`395L→232L`）、`agent_workflow_runner.py`（`204L`），全數低於 `360L` 預警線。
- [x] **Code Review**：已完成 `40dfb4ca` 唯讀 `code-review`（無 Blocker / Medium，LGTM）。
- [ ] **Daily 回寫／Weekly 實跑驗證**：待觀察今日 `16:18 CST` Daily 實際寫回 `archon_tasks.description` 與 `metadata.quality_audit`。
