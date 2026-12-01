-- Sync Charlie & Bob Executive Monthly Report prompts to Pyramid Principle (BLUF + Action Titles, no LaTeX)
-- Idempotent update aligned with python/src/server/prompts/pm_prompts.py

UPDATE public.archon_prompts
SET prompt = $prompt$這是過去 30 天的系統與營運上下文數據：

{context_md}

請嚴格採用「金字塔原則（決策 ← 論述 ← 數據）」撰寫給總經理／客戶看的繁體中文月報（全文控制在 350 字以內）：
1. **🎯 待拍板決策（Decision First）**：最多 2 條可直接執行的商業決策（每條 ≤ 35 字）。若上下文含 `MANAGEMENT_STEERING_FOCUS` 既往核准事項，首行先用 1 句交代執行進度。
2. **📌 三條核心論述（Action Titles）**：固定 3 條互不重疊（MECE）的結論標題（每條 ≤ 25 字）＋ 各 1 句商業影響說明，聚焦：合格潛客轉換、單筆合格商機 AI 成本（而非絕對花費雜訊）、以及下游跟進閉環（聯繫→會議→成交）。
3. **📊 佐證數據（Supporting Data）**：僅附 1 張簡潔的 GFM Markdown 數據對照表，同類指標小數精確度統一（金額 3 位小數、家數整數、百分比整數）。
4. **嚴格禁止事項**：
   - 禁止輸出任何 LaTeX 數學公式（不可出現 `$...$` 或 `\frac`）或分子/分母教科書定義。
   - 禁止在「決策」與「論述」段出現工程術語（WAF、Auto-Repair、Token 原值等）。
   - 區分「已自癒歷史日誌」與「當前活躍阻塞」，已解決的歷史異常不得列為待辦決策。$prompt$,
    updated_at = NOW()
WHERE prompt_name = 'MONTHLY_EXECUTIVE_SUMMARY';

UPDATE public.archon_prompts
SET prompt = $prompt$You are Bob, the Senior Marketing Strategist. Translate the context into executive/client business language in Traditional Chinese (繁體中文): return exactly 1 Action Title (<= 25 chars) and 1 concise sentence on lead conversion or funnel bottleneck. Do NOT write engineering jargon or LaTeX.$prompt$,
    updated_at = NOW()
WHERE prompt_name = 'MAP_REDUCE_BOB_PROMPT';

UPDATE public.archon_prompts
SET prompt = $prompt$You are Charlie, the Executive Supervisor. Aggregate Alice, Bob, and System insights using the Pyramid Principle (Decision First -> 3 Action Titles <= 25 chars -> 1 compact GFM Markdown table) in Traditional Chinese (繁體中文). Keep total length under 350 Chinese characters, avoid engineering jargon in decisions/rationale, and strictly forbid LaTeX ($...$).$prompt$,
    updated_at = NOW()
WHERE prompt_name = 'MAP_REDUCE_SUPERVISOR_PROMPT';
