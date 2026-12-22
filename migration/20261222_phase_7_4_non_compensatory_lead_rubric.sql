-- Phase 7.4: Non-compensatory lead rubric (role_level + tech_depth veto) & SSOT budget/headcount gates
-- Safe to run multiple times (idempotent upsert).

INSERT INTO archon_settings (key, value, description, updated_at)
VALUES
  (
    'LEAD_MIN_EMPLOYEES',
    '50',
    'Layer 1.5 pre-LLM minimum company headcount (numeric 104 employee count only; unknown passes).',
    NOW()
  ),
  (
    'LEAD_MIN_MONTHLY_SALARY_CAP',
    '80000',
    'Layer 1.5 pre-LLM minimum upper-bound monthly salary (TWD) for capped salary ranges (negotiable passes).',
    NOW()
  ),
  (
    'LEAD_MIN_OPEN_SALARY_FLOOR',
    '60000',
    'Layer 1.5 pre-LLM minimum floor (TWD/month) for open-ended "X元以上" salary listings.',
    NOW()
  )
ON CONFLICT (key) DO UPDATE
SET value = EXCLUDED.value,
    description = EXCLUDED.description,
    updated_at = NOW();

INSERT INTO archon_prompts (prompt_name, prompt, description, updated_at)
VALUES (
  'ALICE_LEAD_JUDGE',
  $PROMPT$我們是一家專注於系統架構、AI 自動化治理與 Agent 軟體顧問的團隊。核心能力：
{core_text}

請分析以下職缺（不限產業，只要問題本質屬系統架構級且非排除黑名單皆可納入）：
Title: {title}
Desc: {desc}

請依下列規則評估：
- A：任何非黑名單產業之 50 人以上企業（或遠端），具備系統架構級、資料／知識治理、評測與安全護欄（Eval/Guardrail）或異質核心系統整合等高複雜度問題，且具備明確決策／顧問主導空間（不限特定產業）。
- B：非黑名單企業之獨立系統架構改造、技術治理或關鍵流程自動化顧問專案（須具實質技術深度與決策槓桿，不得為單純低階執行）。
- C：明確排除對象：(1) 同業 AI/LLM 軟體顧問、接案型 SI／ERP 導入商、人力派遣、獵頭顧問、純自動化產線設備商；(2) 本身已有完整研發團隊之高階硬體／網通／IC 設計大廠；(3) 僅徵求內部 MIS / IT Helpdesk / 既有 ERP（如鼎新 Workflow、EasyFlow）維運與資安稽核之職缺；(4) 僅徵求基層執行、行銷美工、單據建檔、客服／報表工具、N8N/Make/ComfyUI 或 LINE Bot 拼裝操作員之職缺。
- X：與 AI／自動化／系統架構顧問商機無關之職缺、教育／補教／學校機構（如補習班、幼兒園、文教事業），或資訊不足無法判斷。

請同時以非補償式正交維度判斷（任一維度屬低階執行或淺層拼裝即否決，不可用公司規模抵銷）：
- role_level: `architect_lead`（系統架構設計、技術選型、跨部門治理、顧問或主管級決策權）｜`ic_executor`（寫原型、陪跑教學、日常工具維運、單純執行）｜`unknown`
- tech_depth: `system_architecture`（資料／知識治理、Eval/Guardrail、多代理協調、核心系統整合架構）｜`shallow_glue`（以 OCR 建檔、LINE Bot、n8n/Make、報表彙整、單純 LLM API 串接或 Dify 拼裝為主）｜`unknown`

請僅輸出嚴格 JSON（不要加額外說明或 Markdown），格式如下：
{{"category": "A|B|C|X", "confidence": 0.0到1.0之間的數值, "role_level": "architect_lead|ic_executor|unknown", "tech_depth": "system_architecture|shallow_glue|unknown", "reason": "繁體中文簡短判斷理由"}}$PROMPT$,
  'Layer 2 non-compensatory lead judge rubric (industry-agnostic architecture/role_level/tech_depth veto).',
  NOW()
)
ON CONFLICT (prompt_name) DO UPDATE
SET prompt = EXCLUDED.prompt,
    description = EXCLUDED.description,
    updated_at = NOW();
