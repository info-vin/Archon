# archon-ui-main/AGENTS.md

本目錄局部規則（補充根目錄 `../AGENTS.md`；僅在修改本目錄時載入）。

- **連接埠**：開發埠為 **`3737`**（非 `enduser-ui-fe` 的 `5173`）。
- **技術棧**：React 18 + Radix UI + TanStack Query + Tailwind v4。
- **UI 鐵律**：修改任何元件前必讀 `../PRPs/ai_docs/UI_STANDARDS.md`，嚴守 Tailwind v4 靜態類別（禁動態拼接如 `bg-${color}-500`）、Radix `asChild` 組合、ARIA 無障礙與 Anti-Patterns 禁令。
- **資料與狀態**：TanStack Query 規範按需查 `../PRPs/ai_docs/DATA_FETCHING_ARCHITECTURE.md` 與 `../PRPs/ai_docs/QUERY_PATTERNS.md`。
- **常用指令**：
  - Lint：`/src/features` 用 `npm run biome` / `npm run biome:fix`；其餘舊程式用 `npm run lint:files <path>`
  - 型別：`npx tsc --noEmit`
  - 測試：`npm test`（`vitest run`）、建置：`npm run build`
