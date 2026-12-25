# enduser-ui-fe/AGENTS.md

本目錄局部規則（補充根目錄 `../AGENTS.md`；僅在修改本目錄時載入）。

- **連接埠**：Admin / End-user UI 開發埠永遠是 **`5173`**（**不是 `3737`**）。
- **技術棧**：React 19 + React Router 7 + XState 5 + Supabase JS + Tailwind。
- **UI 鐵律**：修改任何元件前必讀 `../PRPs/ai_docs/UI_STANDARDS.md`，嚴守 Tailwind v4 靜態類別、無障礙 ARIA 與 Anti-Patterns 禁令。
- **常用指令**：
  - 單元測試：`npm run test:unit`（`vitest run`）
  - E2E 測試：`npm run test:e2e`
  - 型別與建置：`npx tsc --noEmit`、`npm run build`
