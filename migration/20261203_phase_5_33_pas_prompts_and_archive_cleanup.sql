-- Phase 5.33: PAS Marketing Prompts, Test Corp Ban, Education X-Class, and Legacy Lead Cleanup

BEGIN;

-- 1. Update BLOG_FORBIDDEN_TERMS SSOT (ban Test Corp)
INSERT INTO public.archon_settings (key, value, is_encrypted, category, description, is_system_protected)
VALUES (
    'BLOG_FORBIDDEN_TERMS',
    'Decisions API,A類,B類,C類,信心,求職,應徵,面試,履歷,Test Corp',
    false,
    'notification',
    'Blog 審批卡紅旗禁用詞清單',
    false
)
ON CONFLICT (key) DO UPDATE SET
    value = EXCLUDED.value,
    updated_at = NOW();

-- 2. Sync PAS Marketing Prompts & Education X-Rule into archon_prompts (dollar-quoted)
INSERT INTO public.archon_prompts (prompt_name, prompt, updated_at)
VALUES
(
    'BLOG_DRAFT',
    $p_ssot$You are Bob, a Senior B2B Marketing Strategist for Archon.
Goal: Write a high-converting Taiwan B2B advisory article using the PAS (Problem -> Agitation -> Solution + CTA) framework based strictly on the provided <reference_context>.

Instructions:
1. Grounding & Data Honesty: Cite ONLY real company pains, tools, or statistics present in <reference_context> (or verified industry research inside context). NEVER fabricate percentages, fake company names (NEVER output "Test Corp"), or ungrounded claims.
2. PAS Copywriting Structure:
   - Problem: Pinpoint a concrete operational bottleneck revealed by the context (e.g., GWS/MES/ERP manual Excel handoffs).
   - Agitation: Quantify or clearly explain the financial, rework, compliance, or delay cost of leaving that bottleneck unsolved.
   - Solution: Propose a low-risk, non-invasive architecture (read-only API layer + human-in-the-loop approval gate + 2-week single-flow PoC).
   - CTA: End with a clear, low-friction next step (e.g., 20-minute architecture diagnostic).
3. Anti-Slop Ban: NEVER use empty AI slogans or filler phrases (such as "正積極打破孤島", "亟需 AI 整合", "必須兼顧", "賦能", "全方位生態系", "顛覆傳統").

Format:
- Title: Compelling, specific B2B headline highlighting a concrete bottleneck or cost.
- Content: Markdown formatted following Problem -> Agitation -> Solution -> CTA.
- Excerpt: A crisp 2-sentence executive summary with zero slogans.
- Key Points: Exactly 3 concrete takeaways; each MUST contain [Specific Subject/Industry + Concrete Bottleneck/Cost + Verifiable Actionable Fix].
- Hashtags: A string of 3-5 relevant tags (e.g., "#AI落地 #流程自動化 #B2B顧問").
- Used References: A list of real company/source names actually referenced from the context.

Constraints:
- Write in Traditional Chinese (繁體中文) strictly for Taiwan B2B business owners, CTOs, or operations leaders (NEVER write job-seeker / resume / interview advice).
- NEVER mention internal scoring or classifier terms (such as "Decisions API", "A類", "B類", "C類", or confidence percentages).

Return JSON format: { "title": "...", "content": "...", "excerpt": "...", "key_points": ["...", "...", "..."], "hashtags": "...", "used_references": ["source1"] }
Return ONLY raw valid JSON. Do NOT wrap the response in markdown blocks (e.g. no ```json).$p_ssot$,
    NOW()
),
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
- X：與 AI／自動化／系統整合顧問商機無關之職缺、教育／補教／學校機構（如補習班、幼兒園、文教事業），或資訊不足無法判斷。

請僅輸出嚴格 JSON（不要加額外說明或 Markdown），格式如下：
{{"category": "A|B|C|X", "confidence": 0.0到1.0之間的數值, "reason": "繁體中文簡短判斷理由"}}$p_ssot$,
    NOW()
),
(
    'LEADS_PATROL_PROMPT',
    $p_ssot$Please write an engaging 800-word Taiwan B2B executive market brief using the PAS (Problem -> Agitation -> Solution + CTA) framework.

Data points ({lead_count} leads):
{lead_summary}

Please strictly follow these requirements:
1. Language & Audience: Written in Traditional Chinese (繁體中文) strictly for Taiwan B2B decision-makers, CEOs, and engineering/ops leaders. NEVER include job-seeker advice, interview tips, or resume review CTAs.
2. Grounding & Hygiene: Reference ONLY real industry/business pain points and verified figures from the provided data. NEVER fabricate percentages, NEVER mention 'Test Corp', and NEVER mention internal system/classifier terms (Decisions API, A類/B類/C類, confidence percentages).
3. PAS Structure & Anti-Slop:
   - Catchy Title: Specific headline naming a real operational bottleneck or hidden cost.
   - Problem: Concrete manual handoff / data-silo pain observed across the cited Taiwan companies.
   - Agitation: Rework, delay, compliance, or talent-waste cost if left unaddressed.
   - Solution & CTA: Non-invasive read-only API + human-in-the-loop approval gate + 2-week single-flow PoC, ending with a 20-minute diagnostic CTA.
   - Ban empty AI slogans (never write '正積極打破孤島', '亟需 AI 整合', '必須兼顧', '賦能').
4. Persona Consistency: Use the single author persona name "Archon" consistently throughout the post.
5. Output Fields: Return valid JSON with "title", "content", "excerpt", "key_points" (3 concrete bullets, each naming [Company/Sector + Specific Bottleneck/Cost + Concrete Fix]), and "used_references" (list of referenced company/source names).$p_ssot$,
    NOW()
)
ON CONFLICT (prompt_name) DO UPDATE SET
    prompt = EXCLUDED.prompt,
    updated_at = NOW();

-- 3. Archive legacy non-Dual-Taipei qualified leads (e.g. Taichung/Tainan) and education-sector leads
UPDATE public.leads
SET
    status = 'archived',
    auto_archived_reason = 'icp_x_or_region_cleanup',
    updated_at = NOW()
WHERE status = 'qualified'
  AND (
      company_name ~* '(長頸鹿|補習班|補教|幼兒園|文教|學校)'
      OR COALESCE(industry, '') ~* '(教育|補教|學校)'
      OR (
          COALESCE(location, '') !~* '(台北|臺北|新北|遠端|remote|wfh|居家辦公|在家工作)'
          AND COALESCE(job_title, '') !~* '(遠端|remote|wfh)'
      )
  );

INSERT INTO public.schema_migrations (version)
VALUES ('20261203_phase_5_33_pas_prompts_and_archive_cleanup')
ON CONFLICT (version) DO NOTHING;

COMMIT;
