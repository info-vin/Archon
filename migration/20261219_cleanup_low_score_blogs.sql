-- Phase 7.1 Post-Deploy Cleanup: Delete 3 legacy archived posts + 6 low-score published posts (<60) + 3 unillustrated pitch-style drafts/changes_requested
-- Execute in Cloud Supabase SQL Editor.
-- Remaining after deletion: 5 published rows (post-1, post-2, post-3, b4000001-...0004, b4000001-...0002), all with L1 >= 63.

BEGIN;

DELETE FROM public.blog_posts
WHERE id IN (
    -- 3 legacy archived posts (missing cover image / publish_date, previously archived in Phase 6.11)
    '00f7c7ee-d21d-4fb7-8c4c-e9e79ddf17a9', -- archived | L1=50 | 製造與金融業數位轉型盲點：手動串接與技術債如何拖垮營運效率
    '74af9f4b-26ba-46b2-9cef-053526e525a7', -- archived | L1=63 | 台灣企業 AI 落地潮：從光學檢測到生技教育的架構轉型實戰解析
    'bc96084c-7b33-4d06-9c87-6049fbcc68c8', -- archived | L1=20 | 🔥 傳統產業全面暴衝！AI 應用與決策系統成今日求職市場最強黑馬 🚀

    -- 6 published legacy seed posts with GuardrailService L1 score < 60
    'b4000001-0000-4000-8000-000000000005', -- published | L1=40 | 為什麼我們用 Godot 4 幫 AI 系統做「數位雙生」？還自己手寫無頭測試框架！
    'b4000001-0000-4000-8000-000000000003', -- published | L1=50 | 測試全綠卻線上炸裂？我們這樣拆穿 AI 寫碼的「幽靈開發」
    'b4000001-0000-4000-8000-000000000001', -- published | L1=40 | 半夜把免費額度燒光、報告卻交白卷：我們修好 Multi-Agent 失控的三道護欄
    '3acf5222-93ae-47b7-9b73-7141b2766ac4', -- published | L1=50 | 獲客引擎升級：端到端數據統計與深度洞察報告 (08-08 vs 08-15)
    '8009b45e-1aae-407f-948d-8c236f5b03b9', -- published | L1=50 | 系統架構演進：RAG 知識庫架構重構與容災韌性升級
    '88888888-8888-8888-8888-888888888888', -- published | L1=50 | 企業數位轉型：如何以『PM思維』將 AI Agent 工作流精準落地應用層

    -- 3 unillustrated ~500-char pitch-style drafts / changes_requested
    'd82a3405-0525-46f3-9a74-ea0a493dc149', -- draft | L1=73 | 打破窩客商務中心多工行政耗損：以事件驅動與唯讀護城河重塑跨部門工作流
    '9313998d-174a-46b6-9896-25c79045ec6d', -- draft | L1=88 | 突破窩客商務中心多工行政耗損：以非破壞性自動化管線守住跨部門交接效率
    '2ec434fa-41b5-4de9-95d4-851980b51a25'  -- changes_requested | L1=86 | 告別跨系統人工搬磚：聲活數位如何透過輕量整合降低營運試錯成本
);

COMMIT;
