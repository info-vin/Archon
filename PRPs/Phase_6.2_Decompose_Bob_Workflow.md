# Phase 6.2: 分拆 Bob 工作流程（業務歸 Alice、資料歸 Librarian、寫作歸 Bob、審查歸 Guardrail）

> **狀態**：規劃完成（**尚未動代碼，待核准後切新分支執行**）
> **前置條件**：已完成 Phase 6.1（`a8bed1bc`，移除無效益 Marketing UI）
> **核心原則**：**不硬編碼、嚴守 SSOT / DRY、不造輪子、不改 A 壞 B、無虛假驗證**

---

## 1. As-Is 現況痛點（已實查，零猜測）

| 檔案 | 現況行數 | 耦合問題與風險 |
| :--- | :---: | :--- |
| [leads_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/leads_patrol.py) | **359L**（逼近 360L 預警線） | `run_market_report()` 同時執行 **Alice 業務線**（到期跟進提醒、Top 3 潛客豐富化、商業雷達、破冰信、`[Sales Follow-up]` 工單）與 **Bob 內容線**（`Daily Market Intelligence` 任務）。任一端失敗或無新文章需求時會互相牽連。 |
| [blog_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py) | **359L**（逼近 360L 預警線） | `draft_daily_market_report_physical()` 同時兼任 **Researcher**（RAG 查詢、品牌風格、` _fetch_company_website_snippet`）、**Writer**（生成文章）與 **Editor/Compliance**（兩層 E-E-A-T 評分與重寫）。 |
| [scheduler_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler_service.py#L223-L231) | 255L | `_run_auto_fetch_leads()` 成功後只觸發 `bob_market_report`，業務雷達與 Follow-up 無法獨立運作或單獨手動補跑。 |

---

## 2. To-Be 分工架構（全部複用既有 SSOT，零新輪子）

```mermaid
flowchart LR
    Fetch["alice_auto_fetch<br/>(leads_patrol.py)"] -->|"成功"| AliceJob["alice_sales_radar<br/>(業務開發線)"]
    Fetch -->|"成功"| BobJob["bob_market_report<br/>(內容行銷線)"]

    subgraph AliceFlow["Alice 業務線 (零寫作依賴)"]
        AliceJob --> F1["run_lead_followup_reminders()"]
        AliceJob --> F2["EnrichmentService + SalesPitchGenerator<br/>商業雷達 + Top 3 TG 互動卡"]
        AliceJob --> F3["[Sales Follow-up] 工單"]
    end

    subgraph BobFlow["Bob 內容線 (Research -> Write -> Review)"]
        BobJob --> Lib["Research (複用 LibrarianService +<br/>RAGService + 官網實證)"]
        Lib --> Write["Writer (BlogGenerator 專注寫作)"]
        Write --> Gate["Review (GuardrailService +<br/>EEAT Judge >= blog_min_send_score)"]
        Gate -->|"通過"| TG["Telegram 審核卡"]
    end
```

### SSOT / DRY 複用清單（嚴禁硬編碼）
1. **設定與閾值 SSOT**：一律透過 `load_settings_model(..., supabase)` 讀取：
   - `SchedulerConfig`（`scheduler_settings.py`）：`market_report_fallback_hours`、`system_timezone`
   - `BlogQualityConfig`（`blog_quality_settings.py`）：`blog_focus_lead_limit`、`blog_min_send_score`、`blog_max_rewrite_attempts`、`blog_enable_eeat_judge`
   - `NotificationConfig`（`settings.py`）：`usd_to_twd_rate`、`telegram_snippet_length`
2. **Agent 身分 SSOT**：複用 [shared_constants.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/shared_constants.py#L104-L116) 的 `AgentUUIDs`、`LeadTrackEnum`、`TaskStatusEnum`、`PromptNameEnum`。
3. **跨模組 DRY**：
   - 不重複撰寫網站抓取或 RAG 查詢，直接複用 `RAGService`、`LibrarianService` 與 `sales_pitch._fetch_company_website_snippet`。
   - 共用的「撈取本期高意向潛客」查詢抽成單一 helper，同時服務 `alice_sales_radar` 與 `bob_market_report`，避免重複查詢 `leads`。

---

## 3. 分波實作計畫（核准後切新分支 `refactor/phase-6.2-decompose-bob`）

### Wave 1：拆分業務雷達（Alice）與內容日報（Bob）
1. **拆分 `leads_patrol.py`（目標 `< 260L`）**：
   - 將「商業雷達總覽、Top 3 TG 互動卡、破冰信、Follow-up 工單、ROI 摘要、到期跟進提醒」抽至獨立服務模組（例如 `python/src/server/services/scheduler/jobs/sales_radar_patrol.py` 或同層 job），命名為 `run_alice_sales_radar()`。
   - `leads_patrol.py` 的 `run_market_report()` 只專注「建立 `Daily Market Intelligence` 內容產出任務」與共用高意向潛客查詢 helper。
2. **更新 `scheduler_service.py`**：
   - `_run_auto_fetch_leads()` 成功後同時觸發 `alice_sales_radar` 與 `bob_market_report`（使用既有的 `_trigger_stateful_daily_event`，互相失敗不阻塞）。
   - `build_manual_job_map` 補入 `"alice_sales_radar"`，方便後台或 CLI 單獨觸發業務雷達。
   - `check_and_resume_dag()` 同步檢查 `alice_sales_radar` 與 `bob_market_report` 的今日接力狀態。

### Wave 2：拆分 `BlogGenerator` 的 Research / Write / Review 邊界
1. **Research Context 聚合抽出（目標 `blog_generator.py < 290L`）**：
   - 將「RAG 案例查詢 + `LibrarianService.get_style_constraints` + `_fetch_company_website_snippet` 官網實證」與兩層 E-E-A-T 審查／重寫迴圈抽成純粹的 helper（複用既有 `GuardrailService`、`BlogQualityConfig`），讓 `BlogGenerator` 主檔脫離 `359L` 紅線並保持所有公開方法簽名不變（不改 A 壞 B）。

### Wave 3：修剪 Phase 6.1 遺留的純 UI 後端端點（視測試覆蓋安全修剪）
1. 盤點 `python/src/server/api_routes/marketing_api.py` 與 `enduser-ui-fe/src/services/api/ops.ts`：
   - **保留** `ApprovalsPage`、`BlogPage`、`ManagerNexus` 仍在呼叫的端點（`/approvals*`、`/blogs*`、`/leads*`、`/trends`、`/intelligence`、`/manager/*`）。
   - 僅評估移除已無任何 UI 與排程呼叫的孤島端點（並同步更新對應合約測試，不留死碼）。

---

## 3.5 反向檢查修正對策（已實查，防改 A 壞 B／防碎檔）

1. **保留 `leads_patrol.py` Facade 相容性**：
   - [telegram_blog_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_blog_handlers.py#L147) 直接匯入 `leads_patrol.build_daily_roi_summary`；拆至 `sales_radar_patrol.py` 後，於 `leads_patrol.py` 保留轉發匯出。
   - `leads_patrol.run_market_report()` 維持 `_get_last_run("bob_market_report")`（滿足 `test_dag_disconnect.py:44`）。
2. **同步對齊受影響的業務線測試**：
   - `test_commercial_pipeline.py`、`test_leads_outreach.py`、`test_leads_patrol_and_triggers_batch4.py`（含 `check_and_resume_dag` 的 `assert_called_once()`）需同步對齊 `run_alice_sales_radar()` 與 `bob_market_report` 的新邊界。
3. **保留 `BlogGenerator` 內部方法薄委派**：
   - `test_blog_quality_gate.py`、`test_blog_generator_keywords.py`、`test_daily_market_report_strategy.py` 會直接 mock `BlogGenerator._get_expert_style_context` 與 `_evaluate_eeat_judge`；抽出 helper 後必須保留這兩個方法作為薄委派。
4. **反碎片化紅線（`phase_audit.py` Step 4.5）**：
   - 新拆出的檔案（如 `sales_radar_patrol.py`、`blog_research_audit.py`）行數必須介於 **50L ～ 350L**，禁止產生 `<50L` 碎檔。
5. **Wave 3 `marketing_api.py` 修剪門禁**：
   - 目前有 8 支後端測試綁定 `/api/marketing/*`，Wave 3 僅能移除「0 前端呼叫且同步清理對應測試」的孤島端點。

---

## 4. 反向檢查與物理驗證門禁（禁止虛假驗證）

1. **跨容器與 Telegram 預演門禁**（修改 `scheduler/` 與 `leads_patrol` 必跑）：
   - `uv run --directory python python ../scripts/preflight_cross_container.py`
   - `uv run --directory python python ../scripts/preflight_telegram.py --dry-run`
2. **靜態檢查與型別門禁**：
   - `uv run --directory python ruff check`
   - `uv run --directory python mypy src/`
3. **影響測試全數實跑（TIA + 相關套件）**：
   - `tests/unit/services/test_scheduler_service.py`
   - `tests/server/test_leads_patrol_and_triggers_batch4.py`
   - `tests/server/services/test_blog_quality_gate.py`
   - `tests/server/services/test_telegram_lead_closed_loop.py`
   - `tests/test_dag_disconnect.py`
4. **系統稽核與 Code Review**：
   - `python/.venv/bin/python scripts/phase_audit.py --offline`（確認無 `>360L` 新增預警、無 `<50L` 過度碎片化、重複密度 `<= 4.5%`、0 測試弱化）。
   - 依 `.agents/skills/code-review/SKILL.md` 完成審查。
