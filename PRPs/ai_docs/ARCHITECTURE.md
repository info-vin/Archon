# Archon Architecture

## Overview

Archon is a knowledge management system with AI capabilities, built as a monolithic application with vertical slice organization. The frontend uses React with TanStack Query, while the backend runs FastAPI with multiple service components.

## Tech Stack

**Frontend**: React 18, TypeScript 5, TanStack Query v5, Tailwind CSS, Vite
**Backend**: Python 3.12, FastAPI, Supabase, PydanticAI
**Infrastructure**: Docker, PostgreSQL + pgvector

## Directory Structure

### Backend (`python/src/`)
```text
server/              # Main FastAPI application
├── api_routes/      # HTTP endpoints
├── services/        # Business logic
├── models/          # Data models
├── config/          # Configuration
├── middleware/      # Request processing
└── utils/           # Shared utilities

mcp_server/          # MCP server for IDE integration
└── features/        # MCP tool implementations

agents/              # AI agents (PydanticAI)
└── features/        # Agent capabilities
```

### Frontend (`archon-ui-main/src/`)
```text
features/            # Vertical slice architecture
├── knowledge/       # Knowledge base feature
├── projects/        # Project management
│   ├── tasks/       # Task sub-feature
│   └── documents/   # Document sub-feature
├── progress/        # Operation tracking
├── mcp/             # MCP integration
├── shared/          # Cross-feature utilities
└── ui/              # UI components & hooks

pages/               # Route components
components/          # Legacy components (migrating)
```

## Core Modules

### Knowledge Management
**Backend**: `python/src/server/services/knowledge_service.py`
**Frontend**: `archon-ui-main/src/features/knowledge/`
**Features**: Web crawling, document upload, embeddings, RAG search

### Project Management
**Backend**: `python/src/server/services/project_*_service.py`
**Frontend**: `archon-ui-main/src/features/projects/`
**Features**: Projects, tasks, documents, version history

### MCP Server
**Location**: `python/src/mcp_server/`
**Purpose**: Exposes tools to AI IDEs (Cursor, Windsurf)
**Port**: 8051

### AI Agents
**Location**: `python/src/agents/`
**Purpose**: Document processing, code analysis, project generation
**Port**: 8052

## API Structure

### RESTful Endpoints
Pattern: `{METHOD} /api/{resource}/{id?}/{sub-resource?}`

**Examples from** `python/src/server/api_routes/`:
- `/api/projects` - CRUD operations
- `/api/projects/{id}/tasks` - Nested resources
- `/api/knowledge/search` - RAG search
- `/api/progress/{id}` - Operation status

### Service Layer
**Pattern**: `python/src/server/services/{feature}_service.py`
- Handles business logic
- Database operations via Supabase client
- Returns typed responses

## Frontend Architecture

### Data Fetching
**Core**: TanStack Query v5
**Configuration**: `archon-ui-main/src/features/shared/config/queryClient.ts`
**Patterns**: `archon-ui-main/src/features/shared/config/queryPatterns.ts`

### State Management
- **Server State**: TanStack Query
- **UI State**: React hooks & context
- **No Redux/Zustand**: Query cache handles all data

### Feature Organization
Each feature follows vertical slice pattern:
```text
features/{feature}/
├── components/      # UI components
├── hooks/           # Query hooks & keys
├── services/        # API calls
└── types/           # TypeScript types
```

### Smart Polling
**Implementation**: `archon-ui-main/src/features/ui/hooks/useSmartPolling.ts`
- Visibility-aware (pauses when tab hidden)
- Variable intervals based on focus state

## Database

**Provider**: Supabase (PostgreSQL + pgvector)
**Client**: `python/src/server/config/database.py`

### Main Tables
- `sources` - Knowledge sources
- `documents` - Document chunks with embeddings
- `code_examples` - Extracted code
- `archon_projects` - Projects
- `archon_tasks` - Tasks
- `archon_document_versions` - Version history

## Key Architectural Decisions

### Vertical Slices
Features own their entire stack (UI → API → DB). See any `features/{feature}/` directory.

### No WebSockets
HTTP polling with smart intervals. ETag caching reduces bandwidth by ~70%.

### Query-First State
TanStack Query is the single source of truth. No separate state management needed.

### Direct Database Values
No translation layers. Database values (e.g., `"todo"`, `"doing"`) used directly in UI.

### Browser-Native Caching
ETags handled by browser, not JavaScript. See `archon-ui-main/src/features/shared/api/apiClient.ts`.

## Deployment

### Development
```bash
# Backend
docker compose up -d
# or
cd python && uv run python -m src.server.main

# Frontend
cd archon-ui-main && npm run dev
```

### Production
Single Docker Compose deployment with all services.

## Configuration

### Environment Variables
**Required**: `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`
**Optional**: See `.env.example`

### Feature Flags
Controlled via Settings UI. Projects feature can be disabled.

## Recent Refactors (Phases 1-5)

1. **Removed ETag cache layer** - Browser handles HTTP caching
2. **Standardized query keys** - Each feature owns its keys
3. **Fixed optimistic updates** - UUID-based with nanoid
4. **Configured deduplication** - Centralized QueryClient
5. **Removed manual invalidations** - Trust backend consistency

## Performance Optimizations

- **Request Deduplication**: Same query key = one request
- **Smart Polling**: Adapts to tab visibility
- **ETag Caching**: 70% bandwidth reduction
- **Optimistic Updates**: Instant UI feedback

## Testing

**Frontend Tests**: `archon-ui-main/src/features/*/tests/`
**Backend Tests**: `python/tests/`
**Patterns**: Mock services and query patterns, not implementation

## Future Considerations

- Server-Sent Events for real-time updates
- GraphQL for selective field queries
- Separate databases per bounded context
- Multi-tenant support

## Cross-Agent Routing Matrix (SSOT)

> 本節為跨代理對話路由的單一事實來源（不另建新檔、不改既有程式碼）。數據基準：雲端 Supabase `2026-11-25`–`2026-12-25` 唯讀實測。

### 1. 線上業務路由表（4 角色 × 5 核心 Agents + `clockwork`）

原則：**確定性首跳優先 → A2A 單向主鏈（防乒乓）→ 寫入/對外操作必經 `human` 審批 → 模糊任務才落回 `supervisor`（Decisions API）**。

| 角色 / 入口 | 任務類型 | 首跳（Canonical Key） | 允許 A2A 下一跳 | 審批 / 斷路閘門 | 終點 | 近 30 天實測 (`handoff_history`) |
|---|---|---|---|---|---|---|
| **Alice** | 職缺／情資蒐集與查庫 | `librarian` / `market-bot` | `librarian` → `market-bot` → `summary` | 讀為主；`perform_web_crawl` 受 XP 限制 | `end` | `marketbot -> end`: **18**、`marketbot -> summary`: **2**（`librarian` A2A: **0**） |
| **Bob** | B2B 行銷文案／開發信／簡報 | `market-bot` | `market-bot` → `summary`（缺資料才回 `librarian` 限 1 次） | `generate_sales_email` / 對外發送必經 **`human`** + B2B 護欄 | `end` / `human` | 同上 |
| **Charlie** | 專案／任務規劃與追蹤 | `po-bot` | `po-bot` → `librarian` → `summary` | `manage_task` 依 RBAC | `end` | **0**（`a2a_handoff.py` 尚未註冊 `po-bot`） |
| **Admin** | 程式修復／架構／工具執行 | `dev-bot`（審查：`david`） | `dev-bot` → `david` → `summary` | `apply_modification`、`execute_shell_command`、`propose_code_fix` 必經 **`human`** | `end` / `human` | `devbot -> david`: **7**、`david -> end`: **7**、`devbot -> summary`: **4**、`devbot -> supervisor`: **1** |
| **系統排程** | 定時採集／健康檢查／摘要 | `clockwork` | 確定性觸發 pipeline（不經 LLM 猜路由） | 遇 `503`／未明批次鎖定停送並告警 | `end` | 不走 A2A |
| **模糊／跨領域** | 無法確定分類的請求 | `supervisor`（Decisions API） | 分派 1 次至上述單一主代理 | 置信度不足轉 `human`；保留 `max_steps` | `end` / `human` | `supervisor_routing_decision`: **49 筆 / \$0.041 USD** |

### 2. 開發協作路由表（Codex × Gemini CLI × 人類）

| 工作類型 | 主執行者 | 複核者 | 硬邊界 |
|---|---|---|---|
| 實作、修補、跑測試、產出 `git diff` | Gemini CLI（`agy`） | Codex（唯讀看 diff 與 log） | 必帶絕對路徑、命令白名單、`stream-json` 落盤 usage |
| 跨層審查、退回缺口、風險判斷 | Codex | 人類 | 不代跑大測試、不貼長報告回過期舊對話 |
| 正式 DB SQL、HF 變數、切換與結案 | **人類決定** | 任一代理核對 | 嚴禁 `docker exec` 強修雲端 DB |
| 隔夜／閒置 >1h／壓縮 ≥1–2 次／雜問 | **新視窗** | SSOT 文件 | 依 `.agents/skills/token-hygiene/SKILL.md` |

### 3. 路由執行順序與標準交接格式（立即可用）

任何 Agent（或開發者）遇到跨代理請求時，按以下 4 步直接判斷，**不必猜測、不必重複詢問**：

1. **有明確入口角色或排程？** → 直接進表 1 對應的首跳 Agent（不先叫 `supervisor`）。
2. **需要轉交下一位？** → 嚴格只走表 1 的「允許 A2A 下一跳」，輸出標準格式：
   ```text
   [HANDOFF: <marketbot|librarian|summary|devbot|david|end> | <具體原因與已完成項目>]
   ```
   *(同一輪最多轉交 1 次到對應下游，完成後交給 `summary` 或 `end`，禁止雙向互踢。)*
3. **涉及寫入工具或對外發送？** → 轉 `human` 確認（`generate_sales_email`、`apply_modification`、`execute_shell_command`、`propose_code_fix`）。
4. **開發端派工給 Gemini CLI（`agy`）？** → 直接套用以下標準指令，確保權限明確、路徑固定且記錄真實用量：
   ```bash
   agy --model gemini-4-hydrogen-low --mode accept-edits --sandbox \
     --output-format stream-json -p "<單一任務 + 絕對路徑 + 驗收指令>" \
     | python3 .agents/skills/token-hygiene/scripts/log_agy_usage.py --label "<task>"
   ```

> **成本錨點（2026-11-25～12-25 雲端實測）**：線上成本大頭在 Alice 評估鏈（**\$1.81 / 佔 75%**），`supervisor_routing_decision` 僅 **\$0.041 / 49 筆**；因此優化優先級為：**① 開發端切新視窗與 `token-hygiene` → ② Alice 評估鏈 → ③ 最後才動路由程式碼**。
