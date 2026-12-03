# Phase 5.32: ROI 活化與核心服務安全減重（不造輪子、不改 A 壞 B）

## 目標與原則
1. **SSOT & DRY**：所有開關與參數收斂至 `settings.py`（Pydantic Config）；100% 復用既有 `RAGService`、`crawler_patrol`、`WorkflowEngine`。
2. **檔案邊界安全（不讓 B 變大、不生 `<50L` 碎檔）**：
   - `scheduler_service.py`（368 → ~275 行）→ 實作下沉至既有 `scheduler/utils.py`（167 → ~255 行），保留薄 Facade 相容現有測試 `patch.object`。
   - `report_service.py`（372 → ~270 行）→ 不碰已達 348 行的 `report_enrichment_service.py`，抽至 `report_context.py`（~105 行），保留 `_get_leads_context` 薄 Facade。
   - `job_board_service.py`（373 → ~285 行）→ 配額與 DTO 組裝抽至 `crawling/helpers/lead_triage.py`（~90 行）。

---

## Wave 1：止血 ＋ 核心服務安全減重
- [x] 於 `SchedulerConfig` 新增 `auto_repair_dispatch_enabled: bool = Field(default=False, alias="AUTO_REPAIR_DISPATCH_ENABLED")`，`patrol.py` 預設只告警不自動觸發 `agentic_workflow`（止血 31/31 失敗工單）。
- [x] 完成 `scheduler_service.py`、`report_service.py`、`job_board_service.py` 減重並維持 Facade 相容性。
- [x] 通過 `ruff`、`mypy`、`pytest`（含 `test_dag_disconnect.py`、`test_scheduler_service.py`、`test_report_service.py`、`test_job_board_service.py`）與 `phase_audit.py --offline`。

## Wave 2：3 項高 ROI 活化（零新輪子）
- [x] **Alice 案例庫**：`SalesPitchGenerator` 呼叫既有 `RAGService().perform_rag_query()` 撈取 1 筆案例佐證寫入瑞士極簡簡報。
- [x] **Bob 研報素材庫**：確認 `crawler_patrol.py` 白名單抓取資料寫入 `knowledge/`，供 `blog_generator.py` 交叉引用。
- [x] **`agents/` 高價值手動入口**：於 Telegram 潛客卡新增手動觸發按鈕（`🕵️ 深度背調` / `📄 David 求職亮點`），僅手動點擊才喚醒 `WorkflowEngine`。
