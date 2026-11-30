# Phase 5.18: `services/` 過度碎片化收斂與雙向門禁實作計畫

> **狀態**: 已完成（Waves 1–4 全數完成並通過全量 `ruff` / `make phase-audit` / `pytest` 驗證）
> **目標**: 在不觸發 `400` 行 Monolith 紅線（嚴守 `< 360` 行）且維持全量 `pytest` / `mypy --disallow-untyped-defs` 零錯誤的前提下，將 `python/src/server/services/` 從 **221 檔 / 32,276 行（平均 146 行/檔）** 分批收斂至 **~160 檔**，優先消滅 `< 60` 行碎檔與無 caller 的薄 `__init__.py`。

---

## 一、物理基線盤點與實作結果（2026-11-30 實測）

- **初始基線**: `221` 檔、`32,276` 行（平均 `146` 行/檔），其中 `__init__.py` 共 `24` 個（`9` 個完全空白）。
- **最終實測（Waves 1–4 完成）**: `160` 檔、`31,359` 行（累計 **`-61` 檔 / `-27.6%`**，`-917` 行；`0` monoliths、`0` empty `__init__.py`、`<50L` 碎檔僅餘 `2` 檔）。
- **保留不動區（ROI 過低或測試 patch 密集）**:
  - `services/agents/`（`__init__.py` 7L + `dispatcher.py` 326L）：被 `test_agent_timeout.py`、`test_phase46_19_neural_wiring.py`、`test_phase47_agent_loop.py`、`test_agent_awakening.py`、`test_mock_client_hardening.py`、`test_daily_market_report_strategy.py`、`test_scheduler_service.py` 密集 patch，且 `dispatcher.py` 已 326L 接近上限，**本計畫不搬動**。
  - `services/stats/`（核心指標已於 `Phase 5.17` `312d54bc` 收斂；Wave 4 僅評估 `domains/` 內兩個 `< 90L` 小檔合併）。

---

## 二、分波實作計畫與狀態（Waves 1–4）

### Wave 1：同套件 `< 60` 行碎檔內聚（✅ 已完成：`956080d0`, `dd7902e7`，實減 `-23` 檔，`221 -> 198`）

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

**Wave 1 實測結果：`-23` 檔（`221 -> 198`），所有新檔均 `< 320` 行。**

---

### Wave 2：孤島目錄與 Root 雙層並存整併（✅ 已完成：`6158b803`，實減 `-2` 檔，`198 -> 196`）

> 註：Wave 1 提前收斂了部分 `threading/`/`source_management/` 碎檔並保留測試 patch 邊界，故 Wave 2 實減 `-2` 檔（原估算 `-10` 含部分與 Wave 1 重疊項目）。

1. **`lean/`（1 檔 / 104 行 → `services/lean_compiler_service.py` 104L）**
2. **`threading/`（2 檔 / 216 行 → `services/threading_dispatcher.py` 211L）**
3. **`source_management/`（2 檔 / 317 行 → `services/source_management_logic.py` 303L）**

---

### Wave 3：Discovery / Ollama / LLM 跨目錄對齊 + 雙向門禁（✅ 已完成：`78a84a86`，實減 `-13` 檔，`196 -> 183`）

1. **`discovery/`（`7 -> 2` 檔）**: 合併為 `discovery/__init__.py` (180L) + `discovery/providers.py` (177L)，移除硬編碼 legacy Gemini model map。
2. **`ollama/`（`11 -> 7` 檔）**: 合併為 `ollama/routing.py` (80L)、`ollama/discovery/capabilities.py` (258L)、`ollama/discovery/models.py` (284L)。
3. **`llm/`（`9 -> 7` 檔）**: 合併 `utils.py` + `validation.py` → `llm/models.py` (278L)；`search/` 合併 `rag_config.py` + `remote_rerank_service.py` + `result_formatters.py` → `search/rag_helpers.py` (105L)。
4. **`scripts/phase_audit.py` 雙向門禁升級**: 新增 `Step 4.5: Services Anti-Fragmentation Check`（空 `__init__.py` 阻斷、`< 50` 行碎檔警示）。
5. **實測門禁**: `ruff` 0 errors、`make phase-audit` Exit 0（`183` 檔 / `31,684` 行、`0` monoliths、`mypy` 360 檔 `0` errors）、`pytest` `1061 passed, 69 skipped, 4 xfailed`。

---

### Wave 4：收尾整併至 `160` 檔（✅ 已完成，實減 `-23` 檔，`183 -> 160`）

1. **Group A（`search/`, `embeddings/`, `storage/`，`-6` 檔，`183 -> 177`）**:
   - `search/web_researcher.py` → `search/web_research_strategy.py`；`search/dictionaries.py` → `search/query_analyzer.py`（保留 `search/__init__.py` 供 `test_rag_strategies.py` 使用）。
   - `embeddings/multi_dimensional_embedding_service.py` → `embeddings/embedding_service.py`；`embeddings/provider_error_adapters.py` → `embeddings/embedding_exceptions.py`。
   - `storage/progress_tracker.py` → `storage/chunking_utils.py`；`storage/repositories/document_repo.py` → `storage/base_storage_service.py`（移除 `storage/repositories/`）。
2. **Group B（`marketing/`, `code_extraction/`, `credentials/`, `knowledge/`, `stats/`，`-6` 檔，`177 -> 171`）**:
   - `marketing/visual_generator.py` + `marketing/approval_manager.py` → `marketing/content_handler.py`（保留全部 `content_handler` 測試 patch）。
   - `code_extraction/logic/constants.py` → `code_extraction/logic/code_validator.py`（同步更新 `code_extraction_service.py`）。
   - `credentials/models.py` → `credentials/repository.py`。
   - `knowledge/chunking_service.py` → `knowledge/__init__.py`。
   - `stats/domains/knowledge_metrics.py` + `marketing_metrics.py` → `stats/domains/domain_metrics.py`。
3. **Group C（零 caller 薄 `__init__.py` 與其餘小檔，`-11` 檔，`171 -> 160`）**:
   - 移除 5 個零 caller `__init__.py`（`crawling/clients/`, `crawling/helpers/`, `crawling/strategies/`, `ollama/`, `storage/`）。
   - 整併 `crawling/strategies/sitemap.py` → `batch.py`、`librarian/file_archiver.py` → `librarian_service.py`、`system/seeding_service.py` → `system/database_provisioner.py`、`llm/parsing.py` → `llm/hybrid_router.py`、`projects/project_creation_service.py` → `projects/project_service.py`、`search/query_analyzer.py` → `search/keyword_extractor.py`。
4. **實測門禁**: `ruff` 0 errors、`make phase-audit` Exit 0（`160` 檔 / `31,359` 行、`0` monoliths、`0` empty `__init__.py`、`mypy` 337 檔 `0` errors）、`pytest` `1061 passed, 69 skipped, 4 xfailed`。

---

## 三、每波固定驗證步驟（禁止虛假驗證）

每一波完成後**必須全部執行並記錄實測數字**：
1. `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
2. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（必須全量 0 failed / 0 errors，特別驗證 `test_rbac_and_auth_batch3.py`、`test_source_management_parity.py`、`test_lean_compiler.py`、`test_provider_handlers.py`、`test_model_discovery_batch10a.py`）
3. `make phase-audit`（確認 `0` monoliths、`mypy src --disallow-untyped-defs` 全分區 `0` errors、Services 檔案數與行數實降）
