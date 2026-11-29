# Phase 5.17: `stats/` 模組 SSOT 與 DRY 全量收斂

**日期**: 2026-11-29  
**狀態**: 🟢 Completed（已通過全套 `pytest`、`make lint` 與 `phase_audit.py`）  
**關聯文件**: `GEMINI.md`, `PRPs/Phase_5.16_Manager_Nexus_HUD_Consolidation_and_Data_Alignment.md`

---

## 1. AS-IS 全量物理盤點與既有資產檢查

### 1.1 既有可複用資產（禁止重造輪子）
- `python/src/server/services/shared_constants.py`（122 行）：已定義 `RoleEnum`、`StatusEnum`、`TaskStatusEnum`、`WorkflowStatusEnum`、`AgentNames`、`AgentUUIDs`（目前僅缺少 Lead 狀態列舉 `LeadStatusEnum`）。
- `python/src/server/services/agent_registry.py`（226 行）：已定義 `FALLBACK_AGENT_CONFIG`、`get_agent_config()`、`get_agent_uuid()`。
- `python/src/server/utils/`：目前無共用 ISO 時間字串解析函式。

### 1.2 `python/src/server/services/stats/` 實查缺口與行數基準

| 檔案 | 目前行數 | 實查 SSOT / DRY / 硬編碼缺口 |
| :--- | :---: | :--- |
| `metrics.py` | 48 | 無（純 Facade 委派）。 |
| `consolidated_service.py` | 196 | L16 `_PENDING_BLOG_STATUSES` 未引用 `StatusEnum.DRAFT` / `StatusEnum.CHANGES_REQUESTED`；L13–15、L108、L185 快取/超時/降級分數常數集中於檔內。 |
| `__init__.py` | 239 | **L124–129** `agents_manifest` 手寫 4 個 Agent（漏 `MarketBot`/`POBot`/`Supervisor`），未讀 `agent_registry`；**L152–155 vs L192** 兩處重複硬寫排程 Job ID 清單；L220 `error_count < 10` 魔術數字。 |
| `performance.py` | **346** | **L152–162, L301** 硬寫 `"changes_requested"`、`"published"`、`"done"` 與 `"bob"`/`"alice"`/`"charlie"`/`"twin_scout"`；**L187, L193** 重複 `4.28`；**L250–255 vs L265–271** 重複遍歷 `FALLBACK_AGENT_CONFIG`；**L38–63** `calculate_ai_score` 扣分數字散落；**L90** 硬寫 `"v4.6.23"`。 |
| `domains/agent_metrics.py` | 174 | **L44, L85, L98, L127** 已匯入 `StatusEnum`/`AgentNames` 卻仍硬寫 `"marketing"`、`"done"`、`"converted"`；**L76–105** 重複 3 次 ISO 時間解析與時數計算；**L148–154** 手寫 `ai_names` 陣列（漏 `SUPERVISOR`）。 |
| `domains/knowledge_metrics.py` | 77 | **L40–55** 重複 2 次相同 ISO 時間解析迴圈；L22, L57 視窗常數 `60` / `14` 寫死。 |
| `domains/marketing_metrics.py` | 90 | **L29, L66** 硬寫 Lead 狀態鍵值與 `"converted"`；L36–42 硬寫職稱關鍵字表；**L67–69** 重複 ISO 時間解析與時數計算。 |
| `domains/system_metrics.py` | 273 | **L27, L145** 硬寫 `"done"`；**L36, L54, L162** 重複 3 次 ISO 時間解析；L188–189, L227, L241 寫死工作時段 `9–18`、候補時段 `[9, 13, 16]`、fallback 日期 `"2026-06-01"`。 |

---

## 2. 整合方案與 TO-BE 目標架構

1. **補齊 `shared_constants.py`（不另建第二套常數檔）**
   - 新增 `LeadStatusEnum`（`new`, `qualified`, `contacted`, `shortlisted`, `converted`, `archived`）。
   - `stats/` 所有狀態與角色字串一律改用 `RoleEnum`、`StatusEnum`、`TaskStatusEnum`、`LeadStatusEnum`。

2. **新增輕量共用工具 `stats/_helpers.py`（~40–50 行）**
   - 集中 `parse_iso_datetime(raw: Any) -> datetime | None` 與 `calc_duration_hours(start_raw: Any, end_raw: Any) -> float | None`，消除 4 檔共 7 處重複時間解析。
   - 集中 `stats/` 領域專用常數：`DAYS_PER_MONTH_TO_WEEKS = 30 / 7`（取代 `4.28`）、`AI_SCORE_RULES`（保留原數值）、排程 Job 分類常數與可用性視窗預設值。

3. **對齊 `agent_registry`（消除多份 Agent 清單）**
   - `__init__.py` `agents_manifest` 與 `agent_metrics.py` `ai_names` 改從 `agent_registry`（`FALLBACK_AGENT_CONFIG` / `get_agent_config`）動態推導。
   - `performance.py` `get_agent_xp_stats` 合併兩次 `FALLBACK_AGENT_CONFIG` 迴圈為單次建表。

4. **檔案大小守恆（防大型檔案回潮）**
   - `performance.py` 預期由 **346 行縮減至 ~315–325 行**（遠離 360 行警戒與 400 行上限）。
   - 其餘 `stats/*.py` 與 `stats/domains/*.py` 均維持 ≤ 275 行；`shared_constants.py` 約 ~130 行。

5. **清理本機未暫存差異**
   - 同步還原 `enduser-ui-fe/src/features/manager/hooks/useManagerNexusStats.ts` L127（保留已上線的 `pending_versions: [], total_pending: 0`）。

---

## 3. 影響分析與「防改 A 壞 B」契約鎖定

已實查上游呼叫方與既有測試：
- **API 契約**：`python/src/server/api_routes/stats_api.py`（`CollabSynergyResponse`, `SLAReliabilityResponse`, `SystemOverviewResponse`, `KnowledgeROIResponse`）、`marketing_api.py`（L248）、`nexus_oracle_agent.py`（L146–151）。
- **業務呼叫方**：`agent_service.py`（L139 `calculate_ai_score`）、`agent_tool_executor.py`（L38 `get_agent_xp_stats`）。
- **測試契約**：`python/tests/services/test_stats_service.py`（斷言 `calculate_ai_score` 精確分數 `50` / `90` / `100`）、`test_stats_api.py`、`test_nexus_oracle.py`、`test_marketing_api_contract.py`、`test_marketing_api_stats.py`。

**不變式（Invariants）**：
1. **公開方法名稱、參數簽章、回傳 dict 鍵名與 DTO 欄位 100% 不變**。
2. **`calculate_ai_score` 所有門檻與扣分權重只抽常數、不改數值**。
3. **先補齊回歸測試**（覆蓋 `get_collab_synergy`、`get_knowledge_roi`、`get_marketing_intelligence`、`get_agent_xp_stats`、`parse_iso_datetime`）**再進行重構**。

---

## 4. 驗收標準

- [x] 新增 `stats/_helpers.py` 並完成 `shared_constants.py`、`stats/__init__.py`、`performance.py`、`consolidated_service.py` 及 4 個 `domains/*.py` 收斂，且無重複時間解析與手寫 Agent 清單。
- [x] `python/tests/services/test_stats_service.py`、`python/tests/server/test_nexus_oracle.py`、`python/tests/server/api_routes/test_stats_api.py`、`python/tests/server/api_routes/test_marketing_api_contract.py`、`python/tests/server/test_marketing_api_stats.py` 全數通過。
- [x] `make lint` 全數通過（含 `ruff`、`mypy`、`.single()`、`lean_proofs`）。
- [x] `python3 scripts/phase_audit.py` 顯示 `Found 0 monoliths (>400 lines)`、`performance.py < 360 lines`（無警告），且 Step 7–11 全過。
- [x] `git status` 無未預期的殘留修改（`useManagerNexusStats.ts` 同步完成）。
