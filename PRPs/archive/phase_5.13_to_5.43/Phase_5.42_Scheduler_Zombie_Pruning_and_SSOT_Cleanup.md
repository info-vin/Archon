# Phase 5.42: Scheduler Zombie Pruning & SSOT/DRY Cleanup

> **目標**：徹底移除已被 CI 與 `make phase-audit` 取代的 8 支停用工程稽核排程（`ENABLE_ENGINEERING_AUDIT_JOBS=False` 區塊），消除約 800+ 行殭屍代碼與冗餘設定，嚴守 **SSOT / DRY / 不改 A 壞 B / 不造輪子 / 零虛假驗證**。

---

## 1. 物理盤點與取代對帳（已驗證，無猜測）

自 `920cbf77`（2026-12-01）將排程從 21 支收斂為 13 支後，以下 8 支被鎖在 `enable_engineering_audit_jobs=False` 的任務從未在線上執行，且功能已 100% 由確定性腳本與 GitHub Actions 取代：

| 停用排程 | 實體檔案 / 位置 | 已被誰取代（SSOT 單一事實來源） | 處置 |
| :--- | :--- | :--- | :--- |
| `tech_debt_audit` / `ssot_audit` / `weekly_engineering_retro` | `python/src/server/services/scheduler/jobs/tech_debt_patrol.py` (280L) | `scripts/phase_audit.py`（14 天 Git 健康門禁、`7104fdd2`）、`scripts/tia_tests.py`、`.github/workflows/weekly-tech-debt-audit.yml` | **刪除** |
| `architecture_health_audit` | `python/src/server/services/scheduler/jobs/architecture_patrol.py` (149L) | `scripts/backend_type_health.py` + `scripts/phase_audit.py` + `mypy src/` | **刪除** |
| `infrastructure_audit` | `python/src/server/services/scheduler/jobs/patrol_infra.py` (192L) | `.github/workflows/ui-health-check.yml`（Vercel）+ 活躍排程 `system_probe`（後端/Supabase） | **刪除** |
| `monthly_agent_rules_compaction` | `python/src/server/services/scheduler/jobs/agent_rules_compaction.py` (173L) | HF 無狀態容器重啟即還原，`.agents/rules/*.md` 僅應由本地 Git 維護 | **刪除** |
| `api_deprecation_scan` | `sentinel_patrol.py` (`run_api_deprecation_scan`) | 模型全集中於 `model_ssot.py`，開發期按需核對即可 | **移除函式與排程** |
| `meta_twin_audit` | `scheduler_service.py` (`_run_meta_twin_audit`) | `Phase 5.37` (`43451758`) 已改為 0-Token `scripts/twin_scout.py` | **移除排程（確認 `meta_twin_service` 無其他 caller 後同步清理）** |

> **保留不動的 13 支活躍核心排程**：
> `system_probe`、`log_patrol`、`task_dispatcher`、`system_probe_cleanup`、`prune_stale_leads`、`token_analysis`、`business_sentinel`、`daily_executive_summary`、`alice_auto_fetch`、`bob_market_report`、`whitelist_crawler_patrol`、`weekly_executive_summary`、`monthly_executive_summary`。

---

## 2. 執行步驟（SSOT / DRY / 防改 A 壞 B）

### Step 1：清理排程接線與殭屍模組
1. 刪除 4 支殭屍排程檔：
   - `python/src/server/services/scheduler/jobs/tech_debt_patrol.py`
   - `python/src/server/services/scheduler/jobs/architecture_patrol.py`
   - `python/src/server/services/scheduler/jobs/patrol_infra.py`
   - `python/src/server/services/scheduler/jobs/agent_rules_compaction.py`
2. 清理 `python/src/server/services/scheduler/jobs/sentinel_patrol.py` 中的 `run_api_deprecation_scan`。
3. 清理 `python/src/server/services/scheduler_service.py`：移除 Category 4 (`if config.enable_engineering_audit_jobs:`) 區塊、對應轉發方法與 `build_manual_job_map` 中的 4 個死鍵（`tech_debt_audit`, `api_deprecation_scan`, `meta_twin_audit`, `monthly_agent_rules_compaction`）。

### Step 2：Schema 與 Prompt SSOT 收斂
1. 精簡 `python/src/server/schemas/scheduler_settings.py`：移除 `enable_engineering_audit_jobs`、`meta_twin_audit_interval_mins`、`architecture_health_audit_days`、`weekly_engineering_retro_*`、`monthly_agent_rules_compaction_*`、`monthly_jules_compaction_*`（含 `_sync_compaction_aliases`）與 `maintenance_audit_*`。
2. `grep` 確認 0 caller 後，移除 `python/src/server/prompts/` 中僅供上述殭屍任務使用的 Prompt（如 `API_DEPRECATION_SCAN_PROMPT`、`TECH_DEBT_CLEANUP_PROMPT`、`TECH_DEBT_SSOT_AUDIT_PROMPT`、`ENGINEERING_RETRO_DEFAULT` 等）。

### Step 3：測試精準對齊（嚴防改 A 壞 B）
1. **刪除純殭屍專測**：`python/tests/services/test_patrol_infra.py`。
2. **保留共測檔的有效測試**：
   - `python/tests/unit/services/test_architecture_type_health.py`：**僅移除** `architecture_patrol` 測試片段，**完整保留** `scripts/backend_type_health.py` 的全部測試。
   - `python/tests/unit/services/test_scheduler_service.py`、`python/tests/integration/services/test_phase49_clockwork_patrol.py`、`python/tests/server/services/test_credentials_and_patrol_batch7_9.py`：僅移除對應已刪除函式的測試案例，保留其餘活躍排程、憑證與 `Auto-Repair` 測試。

---

## 3. 物理驗證門禁（禁止虛假驗證）
完成所有修改後，必須全數通過以下指令（任一失敗即修正或還原，不可跳過）：
1. `uv run --directory python ruff check`
2. `uv run --directory python mypy src/`
3. `uv run --directory python pytest -q`
4. `uv run python scripts/phase_audit.py --offline`
5. `uv run python scripts/preflight_cross_container.py`
