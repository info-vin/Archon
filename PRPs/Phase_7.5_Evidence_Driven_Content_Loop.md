# Phase 7.5: 證據驅動內容閉環（Evidence-Driven Content Loop）PRP

**Status**: In Progress — **Wave 1/2 結案，Wave 3 已完成項保留，進度仍為 12/13**。硬指標「無證據連續兩天零起稿零生成 Token」未驗；01/02 Bob 任務 `f8c7b530` `failed`、回執 `pending`、重入阻擋，首次中斷原因與費用未知；正式自動送審待驗（詳見第 12 節）。Codex 本機獨立回歸 `279 passed, 5 warnings`，未部署、未補送。
**Date**: 2027-01-02（原案 2026-12-25）
**Related SSOT**: 延續 [Phase_7.4_Unified_Report_Quality_Gates.md](./Phase_7.4_Unified_Report_Quality_Gates.md)（不重複定義報告門禁，直接復用 `Keep-Better`、`layer2_used` 與 `quality_audit` 契約）  
**Evidence Base**: 雲端 Supabase（`blog_posts` 最新 10 篇、`archon_sources` 10 筆、`archon_crawled_pages` 32 筆、`token_usage` 近 30 天 4,789 筆）× 本機 `git log`（153 commits → 22 個高訊號候選）× `GuardrailService` 實測

後續規劃見 [Phase 7.6 經營月報與週報改善](Phase_7.6_Business_Review_and_Decision_Followup.md)。

---

## 1. 問題定義與實證（Zero Guessing）

1. **開環生產線（根本問題，非單點規則問題）**：
   - 上游 Alice 評估鏈消耗線上總成本約 **75%**（**\$1.81 / 540.9 萬 tokens**），近 1 個月 `blog_posts` 自動生成稿 **`published = 0`**，全部卡在 `draft`（分數 35–73）。
   - 下游「不 PO／退件」訊號**沒有回流上游**，導致系統持續對陌生企業套殼寫作、持續燒 Token。
2. **RAG 缺乏真實第一手素材**：
   - `archon_sources` 全庫僅 **10 筆**（4 外部網頁、2 短 `style-lesson`、4 份 6/02 靜態文件），`archon_crawled_pages` 僅 **32 筆**；提及 `git log` / `commit ` / `dockerfile` / `event loop` / `agents.md` 的筆數為 **`0`**。
   - 唯一 `published`（98 分）的 11/25 文章寫的正是真實運維事故（漏打包 `AGENTS.md` 停機 3 天、Event Loop 卡 4.8 秒）。
3. **實測證據（凱基證券 `eb26cfe3` vs 真實 commit `2e942564`）**：
   - 凱基證券稿算錯假 ROI（`1,000 × 0.5 × 500 − 50,000` 誤寫 `NT$ 150,000`），且雲端 `initial=73 → final=50`、`rewritten=True`、`kept_rewrite=True`、`layer2_used=False`。
   - 用 `2e942564` 重製的 B2B 稿含兩張實體 PNG（架構對比圖 + ROI 敏感度圖），本機 `GuardrailService` 卻給 **`78 分`** 並回報 `['缺少 Mermaid 視覺流程／架構圖']`（只認純文字 `mermaid` 字樣，不認 PNG 圖片）。

---

## 2. 是否跳脫「局部補丁」？（誠實界定）

- **若只做「塞 git log」或「修改寫保留初稿」** → 那**仍然只是局部補丁**。
- **必須同時打通以下三段閉環，才算跳脫局部**：
  1. **前置止損（Input Gate）**：沒有經檢核的真實 `Evidence Pack`（來自 `git log` / 實測數據 / 已驗證事件）→ **直接跳過起稿（0 生成 Token）**。
  2. **資料驅動產出（No Template Art）**：文字與圖表都必須忠實映射該筆資料本身的結構，禁止套圖、禁止編造百分比或假 ROI。
  3. **下游回流（Closed-Loop Feedback）**：人類實際按「發布／退件」的紀錄寫回 `style-lesson` 與選題權重，決定下一輪哪些主題繼續做、哪些停產（止損）。

```mermaid
flowchart LR
    G["git log / 實測紀錄<br/>(0 Token 篩選)"] --> E{"有真實<br/>Evidence Pack?"}
    E -->|"否"| S["直接跳過 (0 Token)<br/>不腦補陌生公司"]
    E -->|"是"| R["寫入既有 RAG<br/>archon_sources / crawled_pages"]
    R --> D["Bob 起稿 (復用 BlogGenerator)<br/>依資料形狀決定圖表類型"]
    D --> Q["Phase 7.4 統一門禁<br/>Keep-Better + layer2_used"]
    Q --> H["人類審核 (Telegram)<br/>發布 / 退件"]
    H -->|"發布"| L["寫回 style-lesson 黃金樣本"]
    H -->|"退件原因"| E
```

---

## 3. 圖表原則：禁止套圖（Data-Driven Visuals）

**硬性規則：不得把不同文章塞進同一張固定版型圖片。** 依 `Evidence Pack` 的實際欄位動態決定是否出圖與圖表類型：

| `Evidence Pack` 資料特徵 | 允許產出的視覺圖 | 禁止事項 |
|---|---|---|
| 含 **前後拓樸／狀態流差異**（如共用連線 → 隔離） | 狀態／架構對比圖（真實節點數與箭頭因果） | 禁止固定 3 格或 4 格套版 |
| 含 **時間序列或前後實測數值**（如延遲、錯誤數、bytes） | 折線圖／分組長條圖（標明單位與來源 commit） | 禁止在沒有量測數據時畫趨勢線 |
| 含 **成本／頻率參數且需決策判斷** | 敏感度／損益兩平圖（明標「情境模擬，非保證」） | 禁止編造未驗證的 `%` 或假 ROI 金額 |
| **僅文字決策或單純觀點，無量化／拓樸資料** | **不出圖**（誠實留白或簡短對照表） | 禁止為了通過檢查硬湊無意義裝飾圖 |

---

## 4. 最小實作拆分（SSOT / DRY，零造輪子）

### Wave 1：離線素材萃取與乾跑（不寫正式 DB）
- 新增 `scripts/extract_git_evidence.py`：純標準庫唯讀掃描 `git log --stat`，排除 `chore/docs/style/test`，輸出結構化 `Evidence Pack` JSON（含 `sha`、`date`、`summary`、`diff_stat`、`touched_files`、`data_shape`）。
- 驗收：153 commits 穩定篩出高訊號候選；重複執行輸出完全一致（冪等）。

### Wave 2：入庫既有 RAG + 對齊 Phase 7.4 門禁
- 復用 `archon_sources`、`archon_crawled_pages`、`RAGService`：以 `source_id = git-case-<sha>` 冪等寫入（**不另建新向量庫**）。
- 復用 `Phase 7.4` 契約修正 `blog_research_audit.py`：
  - **Keep-Better**：只有 `final_score > initial_score` 才覆蓋初稿（杜絕凱基 `73→50`、碩望 `73→65`）。
  - **禁假通過**：`layer2_used=False` 時標記 `unscored` 留 `draft`，禁止拿 Layer 1 關鍵字分數冒充過審。
- 擴充 `GuardrailService.find_visual_structure_gaps`：除 `mermaid` 外，同步認列合法圖片語法 `![...](https://...)`；且依 `data_shape` 判斷是否需要圖表（**不強迫無數據文章硬塞假圖**）。

### Wave 3：下游閉環回流（真正跳脫局部）
- 在現有 Telegram 審批／`BlogLifecycleService` 結案入口：
  - **發布（Published）**：將該篇標題、結構特徵與來源 `git-case-<sha>` 寫入既有 `style-lesson-*`，作為後續選題與寫作的正向錨點。
  - **退件（Rejected）**：記錄結構化退件原因（無真實證據 / 算錯數字 / 非商業語言 / 裝飾圖無意義），禁止無上限自動重寫燒 Token。

---

## 5. 不改 A 漏 B 影響對照表（依實體 `grep` 查核）

| 異動層 | 受影響檔案 / 模組 | 關鍵發現（禁造輪子 / 禁漏改） | 必同步檢查 / 測試 |
|---|---|---|---|
| 素材入庫 | `scripts/extract_git_evidence.py`、`archon_sources`、`archon_crawled_pages` | 新增唯讀萃取；寫入採 `git-case-<sha>` 冪等鍵 | 冪等重跑不重複；不碰現有外部網頁來源 |
| 視覺與評分 | `guardrail_service.py`、`blog_generator.py:360`、`blog_lifecycle_service.py:56`、`telegram_command_handlers.py:248` | **`score_b2b_article` 共有 4 處正式呼叫端**（含先前易漏的 `telegram_command_handlers.py:248`） | 更新 `test_blog_quality_gate.py`、`test_phase_7_1_lifecycle_services.py` |
| 改寫與審計 | `blog_research_audit.py:72-125,197-224`、`report_guardrail.py:225-283` | **`report_guardrail.py` 已有 `Keep-Better` 與 `build_quality_audit_payload`**；修正 `blog_research_audit.py:109` 硬寫 `kept_rewrite=True` | 覆蓋「改寫變差保留初稿」與「`layer2_used=False` 不放行」 |
| 黃金樣本回流 | `librarian/business_archiver.py:131,240`、`blog_lifecycle_service.py`、`telegram_blog_handlers.py` | **`business_archiver.py` 已實作 `style-lesson-%` 寫入與查詢**，直接復用不重寫 | 執行 `b2b-content-hygiene`（`preflight_telegram.py --dry-run`） |
| 總門禁 | 全專案 | — | `ruff`、`mypy`、`make phase-audit`、相關 `pytest` |

---

## 6. 零虛假驗證硬門禁（Anti-Fake-Validation Gate）

每一波（Wave 1–3）宣稱完成前，**必須**同時通過以下 5 條物理驗收，缺一即判定未完成（`PENDING`）：

1. **反向證明（原版必失敗 → 修復必通過 → 撤回必再失敗）**：
   - `Keep-Better` 必須用「改寫變差（如 `73 → 50`）」反例測試，證明舊邏輯會覆蓋、新邏輯保留初稿。
   - `layer2_used=False` 必須用「Judge 回 `None` / 逾時」測試，證明絕不靜默放行。
   - 視覺檢查必須同時測「合法 PNG 連結通過」與「缺圖且需要圖表時攔截」。
2. **禁止假資料與假算術**：
   - 文章內所有 ROI 計算、行數統計、前後差值一律由 Python 確定性計算並比對 `Evidence Pack`；LLM 不得心算或輸出未佐證百分比。
3. **禁止 Mock 掩護斷層**：
   - `scripts/extract_git_evidence.py` 必須對真實 repo `git log` 實跑並核對至少 2 筆 SHA 的實際 `diff_stat`；禁止只餵假字串測完就宣稱通過。
4. **視覺產物實機檢核**：
   - 若有產出圖表 PNG，必須檢查檔案存在、非空白、尺寸正確、且經人工或視覺模型讀圖確認**零缺字方框、零文字重疊、無固定套圖**。
5. **證據留存與誠實狀態**：
   - 每次驗證須附實際命令、退出碼與關鍵輸出；未實際執行的項目（例如正式雲端寫入、Live Layer 2 Judge、Telegram staging）一律標記 `PENDING`，**嚴禁宣稱通過**。

---

## 7. 驗收標準（Acceptance Criteria）

### Wave 1：離線素材萃取（Dry-Run）
- [x] `scripts/extract_git_evidence.py` 對真實 repo `git log` 執行退出碼為 `0`，0 LLM Token 消耗。
- [x] 連續執行兩次輸出 byte-for-byte 一致（冪等）。
- [x] 至少抽樣核對 2 筆輸出 SHA 的 `diff_stat` 與 `git show --stat` 100% 吻合（`e2710b09`、`40788bd1`）。
- [x] 無 `chore/docs/style/test` 純雜訊混入；每個候選明確標註 `data_shape`（拓樸 / 量測 / 成本 / 純文字）。

### Wave 2：入庫既有 RAG + 門禁對齊 `Phase 7.4`
- [x] 重複執行寫入腳本，`archon_sources` 中 `source_id LIKE 'git-case-%'` 筆數不重複膨脹（實測 `BEFORE (10, 32, 0)` → `RUN 1 (13, 35, 3)` → `RUN 2 (13, 35, 3)`；且 `embedding` 已透過既有 `BusinessArchiver._generate_valid_embedding` 補齊 `3/3`）。
- [x] 單元測試實證：`initial_score=73, final_score=50` 時 **保留初稿**（`kept_rewrite=False`）。
- [x] 單元測試實證：`layer2_used=False` 時狀態必為 `draft` 且標記 `unscored`，**嚴禁**冒充過審。
- [x] 單元測試實證：`find_visual_structure_gaps` 認列合法 `![...](https://...)` 圖片連結；且無圖但 `data_shape` 需圖時仍攔截、`純文字` 時不強迫硬湊裝飾圖。
- [x] 靜態與既有回歸門禁：`ruff check`、`mypy src/`、`make phase-audit` 與相關 `pytest` 均為退出碼 `0`。

### Wave 3：端到端閉環與人工放行（Business Outcome）
- [x] 至少完成 **3 篇** 基於真實 `git-case-<sha>` 的完整端到端文章（對照既有失敗範例重製，不含任何未佐證 `%` 或錯誤 ROI 算術），且由人類**親自審核願意按發布（`published`）**。（`2026-12-25` 實查 3 篇皆已 `status='published'`、`review_notes='Approved via Telegram'`：`f94317ba...`、`70caf16f...`、`f29b810e...`）
- [x] 該 3 篇發布後，系統將其結構特徵與 `source_id` 寫回既有 `case-*` / `style-lesson-*`；退件時留存結構化退件原因且不觸發無上限重寫。（已依 HITL Active Learning 補上 `human_approved=True` override，背景自動巡檢仍嚴守 `>= 85`；3 篇已發布文章已回填 `case-*` 並實查 `SOURCES=3 | PAGES=3 | WITH_EMBEDDING=3`：`case-f94317ba-1754-4a15-8e81-`、`case-70caf16f-79b4-407e-a621-`、`case-f29b810e-3ba9-43cf-a640-`）
- [x] Telegram 預演通過 `b2b-content-hygiene` 技能（`preflight_telegram.py --dry-run`：`html_chunks=1, swiss_png=261556B, swiss_pdf=391123B, editorial_png=188525B`，退出碼 `0`）。
- [ ] **正式結案硬指標**：連續 **2 天** 觀察期內，自動排程在「無真實 `Evidence Pack`」時 **0 次起稿（0 生成 Token）**，不再持續把套殼文塞進 `draft`。

---

## 8. 明確不做（Anti-Scope）
- **不做**新的向量庫、新的文章產生器、新的評分框架。
- **不做**固定模板套圖器。
- **不改動**低成本的 `a2a_handoff.py` / `supervisor_router.py`（近 30 天僅 \$0.041 / 49 筆）。
- **不宣稱**任何未實際執行的驗證已通過；實作前須先核准本 PRP，從 Wave 1 離線 Dry-Run 開始。

---

## 9. 2026-12-25 實機修復與對帳紀錄（Wave 3 進行中）

| 項目 | 對應 Commit / 實測證據 | 狀態 |
|---|---|---|
| 公開封面 bucket SSOT (`blog_assets`) | `665814cc`；3 張暖色編輯風 PNG 已匿名 `GET` 驗證 `HTTP 200 image/png`（`447,531` / `390,639` / `450,917` B）；私有 `archon_documents` 未變動 | 已完成 |
| Telegram HTML `parse_mode` 與優先送公開 `image_url` PNG | `665814cc`；`telegram_blog_handlers.py` 補傳 `parse_mode` 與 `config`，有 `https://` 公開圖時不套 BMC | 已完成 |
| Telegraph 結構化 Markdown → DOM 轉換 | `7bacd9bc`；`telegram_formatting.py`（`393L`）支援 `h3`/`h4`/`blockquote`/`figure`/`ul`/`ol`/`hr`/行內連結與粗體 | 已完成 |
| Swiss & BMC 移除寫死套版文案 + 三層訊號欄位 | `briefing_payloads.py`（`352L`）；移除 `ZERO`/`雙北`/`Alice/Bob/David`/`招募與官網訊號`，缺欄標 `待驗證`；`BMC` 改收 live DB `min_gate_score`；`preflight_telegram.py --dry-run` 退出碼 `0`（`swiss_png=206165B, swiss_pdf=308311B, editorial_png=188525B`） | 已完成 |
| 3 篇 `review` 文章寫入雲端與 Telegram 審核卡 | `f94317ba-1754-4a15-8e81-3c555e845ee5`（`msg_id=491`）、`70caf16f-79b4-407e-a621-8944f525748e`（`msg_id=492`）、`f29b810e-3ba9-43cf-a640-844a31e55482`（`msg_id=493`）；`2026-12-25` 實查 3 篇皆為 `status='published'`、`review_notes='Approved via Telegram'` | 已完成 |
| 發布後 `case-*` / `style-lesson-*` 回寫驗證與 2 天觀察期 | `human_approved=True` 已接線並回填 3 篇 `case-*`（`SOURCES=3 | PAGES=3 | WITH_EMBEDDING=3`）；背景巡檢 `sentinel_patrol.py` 維持 `>= 85`；2 天零無證據生成尚未於正式環境驗證 | `12 / 13`（待正式觀察期） |

---

## 10. 2026-12-27 正式稽核與部署紀錄

- **正式環境已查事實**：
  - 3 篇人工發布文章（`f94317ba...`、`70caf16f...`、`f29b810e...`）與 3 組 `git-case-*` 及 `case-*` embedding 已實查確認存在。
  - `2026-12-26` 實查 `6178a6b4`（`draft`、`43` 分）其 `generation_metadata` 僅含 `quality_audit`，缺乏來源引用、task／lead 與 Token 用量關聯，無法倒推無證據或零花費；原 `has_grounded_evidence_pack` 亦會誤接受空 `[RAG]:`、裸 `git-case-`、不存在 `source_id` 與任意 metadata。
  - 12/27 15:36 台北時間唯讀對帳，當天 `blog_posts` 新增及更新各 0 筆，行銷任務 0 筆。`archon_logs` 最近一次 `bob_market_report` 完成於 12/26 11:59:59。今日 `token_usage` 僅見 NexusOracle、TTS，沒有可對帳的新版文章樣本。這段期間不列為證據門禁通過。
  - `scheduler_service.trigger_lead_downstream_events` 觸發 Bob，`leads_patrol.run_market_report` 依合格名單建立文章任務。16:18 的 Daily Executive Summary 獨立排程，無法代替文章驗收。
  - **來源 ID 契約回歸**　以正式庫的 38 筆片段唯讀重播，替換搜尋輸入，實跑 `execute_rag_pipeline` 與 `extract_verified_rag_sources`。基準 `ec7a9941` 格式化後 15 筆遺失頂層來源，23 筆通過。修復後 38 筆保留來源，36 筆通過、2 筆風格素材排除。片段 ID、合成序號不作為來源。此測試未呼叫生成模型，未建立文章。
  - 連續 2 天正式觀察期「無證據零起稿／零生成 Token」**尚未驗證**。
- **已部署的修復與隔離測試**　PR #696 合併後，HF 已升至 #697（`ec7a9941`）。
  - **嚴格證據門禁（`blog_evidence.py`、`blog_research_audit.py`、`blog_generator.py`、`dispatcher.py`）**：`has_grounded_evidence_pack` 改以真實查得之非空可追溯 RAG／DB 來源或有效官網摘要驗證，拒收空 `[RAG]:`、裸 `git-case-`、不存在 `source_id`、任意 metadata 與風格約束（`style-lesson-*`、`editorial_constraint`、`[BRAND VOICE CONSTRAINTS]`）；覆蓋 `DailyMarketReportStrategy`、`DraftFromLeadsStrategy` 與候選 fallback，無證據時 0 起稿／0 重寫／0 Judge／0 建草稿，dispatcher 兩入口僅送增量 `evidence_skip_reasons` 交由 `update_logic.py` 集中合併並檢查 `update_task` 回傳，失敗／跳過不獎勵 XP。
  - **單次精確計量（`blog_usage_metadata.py`、`blog_generator.py`）**：沿用 `TokenUsageService.log_usage` 與 `receipt_usage_scope`，由 `_invoke_gemini_json` 統一於每次有回應呼叫計量一次（覆蓋 `draft_blog`、日報起稿、重寫、E-E-A-T Judge、`draft_from_leads` 與退件修訂），須有匹配之真實 `ReceiptUsageRecord` 始為 `usage_confirmed=True`，按階段關聯並記錄實際模型（禁猜 `DEFAULT_TEXT`），缺 `usage_metadata`、缺匹配紀錄、缺定價或寫入失敗一律標為 `usage_confirmed=False`、`cost_usd=None`（絕不偽造 `$0`）。
  - **完整 `generation_metadata` 追溯**：保留來源引用（`evidence_sources`）、`task_id`／`lead_id`／`company_name`、`quality_audit`、`token_usage` 階段關聯與跳過原因；`revise_rejected_blog_post` 改稿保留既有溯源與 `audit_history`／`token_usage` 歷程，並維持 Keep-Better、`unscored` 與人工核准邊界（不自動 `published`）。
- **待驗**　逐篇核對來源 ID、素材、task／lead、品質判定及初稿、重寫、Judge 的用量紀錄，確認無重複計費。缺紀錄時費用未知。連續兩天無證據零起稿及零生成 Token 仍待實證，Wave 3 保持開放。

> **邊界共識**：`Internal BMC`（內部商務決策畫布）、`Swiss SCQA`（對外 1-on-1 提案：Trigger Event → Industry Benchmark → Proof Point）與 `Warm Editorial Blog`（對外品牌長文）三者用途與內容結構完全分離；僅視覺版型共用樣式系統，禁止靜默塞入萬用套版文案。

---

## 11. 2026-12-31 過去一週 Git Log 對帳（`2026-12-24` → `2026-12-31`）

| 指標 | 實測數值 |
|---|---|
| 驗收項勾選進度 | **12 / 13（92.3%）**（Wave 1：4/4、Wave 2：5/5、Wave 3：3/4） |
| `12/25` 開發波次 | **12 筆提交**（`40e74025` → `8ec68fe2`）：完成萃取、RAG 入庫、Keep-Better、`unscored`、PNG 視覺、`blog_assets`、Telegraph DOM、3 篇發布與 `case-*` 回填 |
| `12/27` 門禁與溯源合併 | **PR #696**（`33ce2cb4`，`blog_evidence.py` / `blog_usage_metadata.py`）、**PR #699**（`4d7ca31a`，RAG 來源 ID 保留：38 片段重播由 23/38 升至 38/38） |
| 正式庫查詢範圍 | 12/28 至 12/31 08:22（台北時間），12/28–12/30 未見新增或更新文章，缺少可核對的無證據排程紀錄 |
| 唯一未勾選硬指標 | 連續 **2 天**自動排程在無真實 `Evidence Pack` 時 **0 次起稿（0 生成 Token）** |
| 12/31 正式樣本 | `daily_market_report` 新增兩篇草稿，兩篇的 `evidence_sources.rag_sources` 各有 5 筆引用，分別為 5、4 個不同來源 ID，無法據此驗收無證據情境 |
| 用量對帳 | 兩次起稿及兩次改寫的 metadata 合計 26,215 Tokens，四次均標記 `missing_pricing`。以四個 `request_id` 查詢 `token_usage` 均未命中。待核對定價與記帳，不能計為零用量 |

## 12. 2027-01-01　15 篇草稿的生成版本與正式成效複核

**結論**　15 是跨版本草稿存量。12/27 嚴格門禁版可由文章追至排程的有 5 篇，來自 2 個任務、4 個不同 lead_id，0 篇自動進 review。這些樣本證明低分稿有攔下，無法證明能穩定生成合格文章。當日查詢無法涵蓋 1/1 09:02 的 `f35d02c0` 用量修補之後的生成成效。下表時間均為台北，ID 為前綴。

| 建稿日期 | archon_logs 建單 task_id | blog_posts ID 與儲存分數 | 版本依據 |
|---|---|---|---|
| 12/22 | 4296c6ee | 1dda76 73、674d1b 73、a74fc4 50 | 無 quality_audit，早於 12/25 |
| 12/23 | 681af0f1 | 2624dc 50、eb26cf 50、9bff91 35 | 15dc8fbd，尚未包含 eb70dc1f |
| 12/24 | b85f67c2 | a411ed 35、92660d 65、c22b61 50 | SHA unknown，早於 12/25 |
| 12/26 | e445ead3 | 6178a6 43 | de76abb8 含 eb70dc1f，舊門禁可接受文字標記，未含 1df9abd3 |
| 12/31 | b2137f43 | 98bd15 66、add7d9 65 | dea214af 含 1df9abd3、ce7d3293 |
| 01/01 | 147f4530 | ec00dc 66、428d5b 43、34704f 66 | af2f8c4b 含 1df9abd3、ce7d3293 |

前 10 篇無文章層 task_id，表中並列同時段 Bob 建單日誌，不能當作逐篇外鍵。後 5 篇核對 `entry_point=daily_market_report`、task_id、候選 lead_id 與 quality_audit.git_sha，並以 git merge-base --is-ancestor 查版本。12/25 的三篇另屬 editorial，來源 git-case-2e942564、git-case-b806b978、git-case-4c2586c4，均為 65 分、Approved via Telegram，未計入自動通過。

### 實際流程與缺口

1. **更正證據數量。** evidence_sources 是四鍵物件。後 5 篇各有 5 筆 RAG 引用，依表中順序分別有 5、4、5、5、3 個不同來源。25 筆引用合計 7 個 source_id，均可於 archon_sources 找到，按 source_id 和 URL 在 archon_crawled_pages 各命中非空正文。verified_source_ids 均空、無官網摘要。程式允許具 ID 和正文的 RAG 片段獨立通過起稿門禁。當前可追溯不保證當時逐字相同或能支持特定企業主張，亦不構成無證據跳過測試。
2. **評分與內容須分開驗。** 後 5 篇 min_score=85、passed=false、layer2_used=false、unscored=true。記錄顯示四篇被判缺少負向條件，其中 98bd15 有「不適用時機」，ec00dc 有「可暫緩導入」，34704f 有「暫緩導入時機」，均未命中現有詞表。add7d9 正文出現「萬里雲互聯」卻被判公司不符，須對當時完整上下文複驗。428d5b 的 5–10% 維運費用說法另被判缺少佐證。不能自動加分或推論 L2 會通過。
3. **重複起稿。** 147f4530 於 07:45:38 建立，07:46:24 已保存 ec00dc。08:55:22 task-sentinel 記錄 timeout_reclamation=第 1 次，08:55:25 再派工，08:56:06 保存 428d5b，與首稿相同 task_id、lead_id f977aee8 及候選序號 0。08:56:37 保存曜越 34704f。任務附件僅回報該輪 held 2 drafts，跨次實有 3 篇。首輪中斷原因未證實。DailyMarketReportStrategy 會把 held 標 done，且可進入 XP 路徑。scheduler completed 僅確認建單，任務 done 不作採用證據。
4. **用量。** 5 篇起稿與改寫共 10 個 request_id、63,100 tokens，均標 missing_pricing，對應 archon_logs.agent_action 的 token_request_id。另有 07:46:56 起稿事件 blog-draft-1787fa94 未匹配這五篇。11 個 ID 在 token_usage 均無列，不能宣稱費用為零或重複扣款。

後續複驗須分開記錄自然排程「無證據不生成」、「有證據但低分留稿」、「有證據且通過兩層後進 review」、逾時重入同一候選不重複起稿與逐次用量。原清單的人工批准及離線測試不能代替以上結果。保留原稿與實際分數。

本機回歸（2027/01/01）：在 python/ 執行 `uv run --offline --frozen --no-sync python -B -m pytest -p no:cacheprovider -q tests/server/services/test_blog_quality_gate.py tests/server/services/test_blog_evidence_and_usage.py tests/services/test_daily_market_report_strategy.py tests/server/services/test_rag_pipeline_blog_evidence_contract.py`，30 passed、5 warnings。這是現有測試範圍，未驗收正式產出或重入防重。
