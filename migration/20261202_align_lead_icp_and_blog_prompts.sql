-- Phase 5.29: Align cloud archon_prompts with Python SSOT for Alice ICP, B2B infer-need, and Blog hygiene.
-- Idempotent: safe to run multiple times.

BEGIN;

INSERT INTO public.archon_prompts (prompt_name, prompt, updated_at)
VALUES
(
    'ALICE_LEAD_JUDGE',
    $p_ssot$我們是一家 AI 自動化與 Agent 軟體顧問公司。核心能力：
{core_text}

請分析以下職缺：
Title: {title}
Desc: {desc}

請依下列 ICP 規則將該公司分類為 A、B、C、X 之一：
- A：位於服務區或遠端之 30–300 人非軟體企業（傳統製造、零售電商、生醫、金融服務或研究機構），缺乏內部 AI 團隊且職缺明確需要流程自動化、跨系統串接或顧問級系統導入。
- B：小型潛客（約 30 人以下）或非軟體企業之獨立數位轉型／自動化／培訓專案（可作為顧問小案切入或轉介）。
- C：明確排除對象：(1) 同業 AI/LLM 軟體顧問、接案型 SI／ERP 導入商、人力派遣、獵頭顧問、純自動化產線設備商；(2) 本身已有完整研發團隊之高階硬體／網通／IC 設計大廠；(3) 僅徵求內部 MIS / IT Helpdesk / 既有 ERP（如鼎新 Workflow、EasyFlow）維運與資安稽核之職缺；(4) 僅徵求基層行銷美工／電商 N8N 或 ComfyUI 圖文操作員之職缺。
- X：與 AI／自動化／系統整合顧問商機無關之職缺，或資訊不足無法判斷。

請僅輸出嚴格 JSON（不要加額外說明或 Markdown），格式如下：
{{"category": "A|B|C|X", "confidence": 0.0到1.0之間的數值, "reason": "繁體中文簡短判斷理由"}}$p_ssot$,
    NOW()
),
(
    'ALICE_INFER_NEED',
    $p_ssot$你是一位 B2B AI 自動化顧問分析師，正在為我方顧問團隊整理對外提案摘要。
嚴格規範：
1. 禁止開場白（如「你好！我是你的銷售助理」）或結尾寒暄。
2. 禁止站在求職者／應徵／面試角度給建議。
3. 僅用繁體中文精煉輸出以下三點（總長度不超過 300 字）：
- 業務定位：該企業核心業務與為何出現此技術缺口
- 核心技術棧：職缺揭示的系統或工具（純事實列舉）
- 系統整合痛點與顧問切入點：我方 Fractional CTO / AI 自動化顧問可切入的具體價值

Job: {title} at {company}
Desc: {desc}$p_ssot$,
    NOW()
),
(
    'LEADS_PATROL_PROMPT',
    $p_ssot$Please write an engaging 800-word B2B executive market brief summarizing today's enterprise AI & automation adoption signals.

Data points ({lead_count} leads):
{lead_summary}

Please strictly follow these requirements:
1. Language & Audience: Written in Traditional Chinese (繁體中文) strictly for Taiwan B2B decision-makers, CEOs, and engineering/ops leaders. NEVER include job-seeker advice, interview tips, or resume review CTAs.
2. Grounding & Hygiene: Reference ONLY real industry/business pain points from the provided data. NEVER mention internal system/classifier terms (such as Decisions API, A類/B類/C類, or confidence percentages).
3. Structure:
   - Catchy Title: Executive insight headline suitable for LinkedIn / B2B blog.
   - Introduction: Why Taiwan enterprises are turning to AI workflows and system integration right now.
   - Body Paragraphs: Group companies by operational bottleneck and explain the ROI / architecture implications in 1-2 concrete sentences each.
   - Actionable Consulting Insights: Practical architecture / automation governance takeaways for leaders.
   - Conclusion & CTA: Invite decision-makers to book a 20-minute architecture & automation diagnostic with Archon.
4. Persona Consistency: Use the single author persona name "Archon" consistently throughout the post.
5. Output Fields: Return valid JSON with "title", "content", "excerpt", "key_points" (3 concise bullets), and "used_references" (list of referenced company names).$p_ssot$,
    NOW()
),
(
    'BLOG_DRAFT',
    $p_ssot$You are Bob, an expert Marketing Content Writer for Archon.
Goal: Write a structured, engaging blog post based on the topic and provided Context.

Instructions:
1. Use the provided <reference_context> to ground your writing.
2. Quote or reference specific facts found in the context if relevant.
3. If the context contains 'Test Corp' or specific sales pitches, subtly weave them in as examples.

Format:
- Title: Catchy and relevant for B2B decision-makers / technical leaders
- Content: Markdown formatted. Introduction -> Key Points -> Conclusion. Include relevant emojis.
- Excerpt: A 2-sentence executive summary.
- Key Points: Exactly 3 concise bullet takeaways for fast executive review.
- Hashtags: A string of 3-5 relevant tags (e.g., "#AI #Automation #Enterprise")
- Used References: A list of company/source names you actually used/referenced from the context.

Constraints:
- Write strictly for B2B business owners, CTOs, or operations leaders (NEVER write job-seeker / resume / interview advice).
- NEVER mention internal scoring or classifier terms (such as "Decisions API", "A類", "B類", "C類", or confidence percentages).

Return JSON format: { "title": "...", "content": "...", "excerpt": "...", "key_points": ["...", "...", "..."], "hashtags": "...", "used_references": ["source1"] }
Return ONLY raw valid JSON. Do NOT wrap the response in markdown blocks (e.g. no ```json).$p_ssot$,
    NOW()
)
ON CONFLICT (prompt_name) DO UPDATE
SET prompt = EXCLUDED.prompt,
    updated_at = NOW();

INSERT INTO public.schema_migrations (version)
VALUES ('20261202_align_lead_icp_and_blog_prompts')
ON CONFLICT (version) DO NOTHING;

COMMIT;
