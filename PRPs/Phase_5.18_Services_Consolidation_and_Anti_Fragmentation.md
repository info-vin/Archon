# Phase 5.18: `services/` 過度碎片化收斂與雙向門禁實作計畫

> **狀態**: 待審核（僅完成物理盤點與計畫撰寫，尚未修改任何程式碼）
> **目標**: 在不觸發 `400` 行 Monolith 紅線（嚴守 `< 360` 行）且維持全量 `pytest` / `mypy --disallow-untyped-defs` 零錯誤的前提下，將 `python/src/server/services/` 從 **221 檔 / 32,276 行（平均 146 行/檔）** 分批收斂至 **~150–160 檔**，優先消滅 `< 60` 行碎檔與空 `__init__.py`。

---

## 一、物理基線盤點（2026-11-30 實測）

- **總規模**: `221` 檔、`32,276` 行（平均 `146` 行/檔），其中 `__init__.py` 共 `24` 個（`9` 個完全空白）。
- **行數分布**: `<50` 行 `42` 檔（19.0%）、`50–99` 行 `43` 檔（19.5%）、`100–199` 行 `74` 檔（33.5%）、`200–299` 行 `42` 檔（19.0%）、`300+` 行 `20` 檔（9.0%）。
- **保留不動區（ROI 過低或測試 patch 密集）**:
  - `services/agents/`（`__init__.py` 7L + `dispatcher.py` 326L）：被 `test_agent_timeout.py`、`test_phase46_19_neural_wiring.py`、`test_phase47_agent_loop.py`、`test_agent_awakening.py`、`test_mock_client_hardening.py`、`test_daily_market_report_strategy.py`、`test_scheduler_service.py` 密集 patch，且 `dispatcher.py` 已 326L 接近上限，**本計畫不搬動**。
  - `services/stats/`（9 檔 / 1,475L）：剛於 `Phase 5.17`（`312d54bc`）完成 SSOT/DRY 收斂，暫不動。

---

## 二、分波實作計畫（Waves 1–3）

### Wave 1：同套件 `< 60` 行碎檔內聚（預估 `-22` 檔，風險：極低）

所有合併均發生在**同一個子套件內**，並於原入口保留必要符號匯出，避免跨模組大規模改 import。

1. **`search/dictionaries/`（5 檔 / 301 行 → 1 檔 `search/dictionaries.py` 290L）**
   - 現況：`__init__.py` (8L)、`frameworks.py` (22L)、`languages.py` (34L)、`stop_words.py` (115L)、`tech_keywords.py` (122L)。
   - 動作：合併為單檔 `python/src/server/services/search/dictionaries.py`，保留公開常數匯出；檢查並更新 `search/` 內引用。
   - 減檔：**-4 檔**。

2. **`storage/code/`（6 檔 / 561 行 → 2 檔 `storage/code_extractors.py` + `storage/code_persistence.py`）**
   - 現況：`__init__.py` (0L)、`extraction.py` (27L)、`extractors.py` (217L)、`scoring.py` (27L)、`deduplication.py` (102L)、`summarization.py` (188L)。
   - 動作：將 `extraction.py` (27L) 併入 `extractors.py` (244L)；將 `scoring.py` (27L) + `deduplication.py` (102L) + `summarization.py` (188L) 合併為 `code_persistence.py` (~310L < 360)；移除空 `storage/code/__init__.py`。
   - 確認外部引用：僅 `storage/code_storage_service.py` 與 `code_extraction/code_extraction_service.py` 協調呼叫，無外部 `patch(...)` 測試。
   - 減檔：**-4 檔**。

3. **`crawling/helpers/` + `crawling/handlers/`（10 檔 / 940 行 → 4 檔）**
   - 現況：`helpers/__init__.py` (10L)、`config_factory.py` (27L)、`constants.py` (75L)、`rbac_rules.py` (43L)、`site_config.py` (95L)、`url_handler.py` (117L)、`naming.py` (217L)；`handlers/registry.py` (24L)、`url_type_router.py` (128L)、`orchestrator.py` (204L)。
   - 動作：
     - `config_factory.py` (27L) + `constants.py` (75L) + `site_config.py` (95L) + `rbac_rules.py` (43L) → 合併為 `crawling/helpers/config_helpers.py` (~235L)，並在 `helpers/__init__.py` 重新匯出 `get_base_crawler_config_kwargs`、`get_role_based_max_depth`；同步更新 `strategies/{recursive,batch,single_page}.py`、`handlers/url_type_router.py` 與測試 `test_rbac_and_auth_batch3.py`（`test_url_handler.py`、`test_url_canonicalization.py`、`test_source_id_refactor.py` 繼續使用 `url_handler.py` 不受影響）。
     - `handlers/registry.py` (24L) 併入 `handlers/url_type_router.py` (~152L)。
   - 減檔：**-4 檔**。

4. **`embeddings/` 與 `credentials/` 超小檔內聚（`-4` 檔）**
   - `embeddings/config_loader.py` (14L) + `embeddings/models.py` (49L) 併入 `embeddings/embedding_exceptions.py` 或 `embeddings/__init__.py`（現 26L），減 **-2 檔**。
   - `credentials/helpers.py` (41L) + `credentials/models.py` (53L) 合併為 `credentials/models.py` (~94L)，移除空 `credentials/__init__.py`（注意 `credentials/manager.py` 已 372L，**不可再往 `manager.py` 塞入邏輯**），減 **-2 檔**。

5. **空 `__init__.py` 清理（確認無套件內相對匯入依賴後刪除）**
   - 盤點剩餘空白 `__init__.py`（共 9 個，含 `storage/code/__init__.py`、`credentials/__init__.py` 等），確認 `python -m` 與 `pytest` 皆走 PEP 420 namespace package 或僅保留頂層套件 `__init__.py`。
   - 減檔：**-6 檔**（保守計）。

**Wave 1 小計：約 `-22` 檔，所有新檔均 `< 320` 行。**

---

### Wave 2：孤島目錄與 Root 雙層並存整併（預估 `-10` 檔，風險：低）

1. **`lean/`（1 檔 / 104 行）**
   - 現況：僅 `services/lean/compiler_service.py` (104L)，唯一測試引用為 `python/tests/services/test_lean_compiler.py`。
   - 動作：移至 `services/lean_compiler_service.py` 並同步更新 `test_lean_compiler.py` 與對應呼叫端，移除 `services/lean/` 目錄。

2. **`threading/`（2 檔 / 216 行）**
   - 現況：`threading/dispatcher.py` (182L) + `threading/metrics.py` (34L)。
   - 動作：合併為單檔 `services/threading/dispatcher.py` (216L) 或收回 `services/threading_service.py`（對齊現有 API `from src.server.services.threading_service import get_threading_service`）。

3. **`source_management/`（2 檔 / 317 行）vs Root `source_management_service.py`**
   - 現況：`source_management/logic/ai_metadata.py` (131L) + `storage_ops.py` (186L) 僅被 `source_management_service.py` 轉包，唯一測試 patch 在 `tests/services/test_source_management_parity.py`（`patch("src.server.services.source_management.logic.ai_metadata.get_llm_client")`）。
   - 動作：扁平化為 `services/source_management/ai_metadata.py` 與 `storage_ops.py`（消除多餘 `logic/` 層），或視 `source_management_service.py` 行數決定是否合為雙檔，並同步更新 `test_source_management_parity.py`。

---

### Wave 3：Discovery / Ollama / LLM 跨目錄對齊 + 雙向門禁（預估 `-18 ~ -22` 檔，風險：中）

1. **`discovery/`（8 檔 / 494 行 → 2 檔）**
   - 現況：8 檔平均僅 61 行（含 `engine.py` 45L、`models.py` 52L、4 個 provider handler 與 2 個 `__init__.py`）。
   - 動作：合併為 `discovery/provider_discovery.py`（~220L，含 `ProviderDiscoveryService`、`DiscoveryEngine`、`models`）與 `discovery/provider_handlers.py`（~260L，含 openai/google/anthropic_grok/ollama 4 個 handler）；同步更新 `test_provider_handlers.py` 與 `test_model_discovery_batch10a.py`。
2. **`ollama/`（12 檔 / 1,500 行 → 7 檔）**
   - `ollama/routing/fallback_strategy.py` (18L) + `vector_normalization.py` 併入 `ollama/routing/` 單檔；`ollama/discovery/network_scanner.py` (43L) 與 `manifest_parser.py` 併入 `ollama/discovery/` 單檔（注意 `embedding_router.py` 已 363L，不往該檔塞入）。
3. **`llm/`（10 檔 / 1,355 行 → 5–6 檔）**
   - 將 `base.py`、`models.py`、`utils.py`、`validation.py` 收斂為 2 檔，保留 `gemini_client.py` 與 `decisions_client.py` 獨立。
4. **`scripts/phase_audit.py` 雙向門禁升級**
   - 保留 `> 400` 行阻斷與 `> 360` 行警告，新增統計指標：**`services/` `< 50` 行碎檔數警示** 與 **空白 `__init__.py` 檢查**，防止後續開發為躲 360 行線而再度無止盡拆碎。

---

## 三、每波固定驗證步驟（禁止虛假驗證）

每一波完成後**必須全部執行並記錄實測數字**：
1. `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
2. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（必須全量 0 failed / 0 errors，特別驗證 `test_rbac_and_auth_batch3.py`、`test_source_management_parity.py`、`test_lean_compiler.py`、`test_provider_handlers.py`、`test_model_discovery_batch10a.py`）
3. `make phase-audit`（確認 `0` monoliths、`mypy src --disallow-untyped-defs` 全分區 `0` errors、Services 檔案數與行數實降）
