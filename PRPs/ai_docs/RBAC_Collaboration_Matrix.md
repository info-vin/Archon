# Archon Human-Machine RBAC & Collaboration Matrix (Phase 7.1 SSOT)

**Audience**: Archon Developers, System Admins, Product Owners, AI Agents  
**Purpose**: Single Source of Truth for Human-AI RBAC, dual-channel (Telegram + Web `5173`) workflow boundaries, and domain state machines  
**Last Updated**: 2026-12-18 (Phase 7.1 Alignment)

---

## 1. Core Architecture & Channel Boundaries

Archon is a single-team **B2B AI Operations & Advisory Platform** built on a dual-channel model backed by unified domain state machines:

- **Public Surface** (`enduser-ui-fe`, Port `5173`): `/landing`, `/solutions`, `/blog`, `/blog/:id` (Japanese minimalist storefront & B2B trust engine).
- **Telegram Primary Execution Channel**: Daily sales radar, lead action cards, pitch drafts, deep research briefs, blog approval cards, 40s YouTube Shorts triggers, and actionable Daily/Weekly executive briefs (text + dual voice + inline action buttons).
- **Internal Web Workbench** (`enduser-ui-fe`, **Port `5173` — NEVER `3737`**) — consolidated to **4 minimal pages**:
  1. `/dashboard`: Task board with canonical `task.feature` role scoping (`sales_followup`, `content_marketing`, `daily_executive_summary`) + `RolePipelineBar` live lead/blog status summaries.
  2. `/approvals`: Unified approval inbox (`blog_posts` in `review`, `proposed_changes`, `agent_pending_approvals`) with HashRouter deep-linking (`useSearchParams`) and bidirectional Telegram card sync.
  3. `/admin`: Single Control Center (`Manager Control Center` read-only mode for `Charlie`, full `Admin Control Center` for `David`).
  4. `/settings`: Personal account settings.

> Deprecated pages (`/marketing`, `/brand`, `/sales-cart`, `/nexus`, `/team`, `/stats`) have been permanently removed; all workflows run through Telegram + the 4 pages above.

---

## 2. Human Role Specifications (`public.profiles.role`)

| Level | DB Role | Persona | Core Responsibilities | Web Routes Allowed |
| :--- | :--- | :--- | :--- | :--- |
| **L1** | `system_admin` | **David Howard** (`admin@archon.com`) | System governance, global Prompts, `archon_settings`, RBAC matrix, cost/health observability, code change approvals. | `/dashboard`, `/approvals`, `/admin` (Full), `/settings` |
| **L2** | `manager` | **Charlie Brown** (`charlie@archon.com`) | Content & proposal gatekeeper (`/approvals` + Telegram), team health/cost visibility (`/admin` `isOnlyManager`), Daily executive decisions. | `/dashboard`, `/approvals`, `/admin` (`isOnlyManager`), `/settings` |
| **L3** | `sales` | **Alice Johnson** (`alice@archon.com`) | Lead qualification follow-up (`alice_sales_radar`), outreach pitches, deep research requests, pushing stalled leads via Telegram & `/dashboard`. | `/dashboard` (`sales` scope + Lead Pipeline Bar), `/settings` |
| **L3** | `marketing` | **Bob Williams** (`bob@archon.com`) | Daily industry reports, B2B blog drafting (`BlogGenerator`), branded Editorial covers, 40s YouTube Shorts, tracking `review` / `changes_requested` pipeline. | `/dashboard` (`marketing` scope + Blog Pipeline Bar), `/settings` |

---

## 3. AI Agent Workforce (`public.profiles.role = 'ai_agent'`)

Model selection is governed strictly by **Model SSOT** (`python/src/server/config/model_ssot.py` and `archon_settings`); never hardcode model IDs in business services.

| Agent | Role | Core Responsibilities |
| :--- | :--- | :--- |
| **`MarketBot`** | Scout & Writer | 104 lead discovery (`alice_auto_fetch`), sales radar (`alice_sales_radar`), B2B blog drafting (`bob_market_report`), pitch generation. |
| **`Librarian`** | Knowledge & Memory | RAG vector retrieval (`archon_sources`), brand voice constraints, L5 style/failure archival. |
| **`DevBot`** | Builder | Code diagnostics and guarded `proposed_changes` proposals (subject to Poisson Gate). |
| **`POBot`** | Planner | Task specification refinement (`refine-description`). |
| **`Clockwork`** | Ops & Sentinel | Stateless/stateful scheduling, cross-instance leases, stale lead escalation (`sentinel_patrol`), token cost accounting, Daily/Weekly/Monthly executive briefs. |

---

## 4. Single Domain State Machines (Phase 7.1 SSOT)

All state transitions across Web, Telegram, and Clockwork patrols **must** route through their dedicated domain service (enforced statically by `scripts/audit_static_rules.py` Step 14):

| Entity | Canonical Enum (`shared_constants.py`) | Sole Authorized Writer | Key Invariants |
| :--- | :--- | :--- | :--- |
| **`blog_posts`** | `BlogStatusEnum`: `draft`, `review`, `changes_requested`, `published`, `archived` | `BlogLifecycleService` (`blog_lifecycle_service.py`) | Live `BlogQualityConfig.blog_min_send_score` gate; non-empty `image_url`; SSOT `publish_date` (deprecated `publish_at` forbidden); Telegram card coords persisted in `generation_metadata.telegram_card`. |
| **`leads`** | `LeadStatusEnum`: `new`, `qualified`, `contacted`, `shortlisted`, `converted`, `dormant`, `archived` | `LeadLifecycleService` (`lead_lifecycle_service.py`) | Legacy `"LOST"` → `archived`, `"won"` → `converted`; unknown statuses fail fast; `sentinel_patrol` notifies Telegram when escalating stale leads to `dormant`. |
| **Approvals** | `blog_posts (review)` + `proposed_changes` + `agent_pending_approvals` | `ApprovalManager` / `ProposeChangeService` / `ApprovalManager (agents)` | Unified in Web `/approvals` (`approvalMachine.ts`); Web blog decisions sync back to clear stale Telegram inline keyboards. |

---

## 5. RBAC Enforcement Rules

1. **Dynamic DB Matrix**: Permissions are loaded from `public.archon_roles_permissions` via `RBACService` and mirrored in `enduser-ui-fe/src/features/auth/hooks/usePermission.ts`.
2. **Render-Nothing UI**: Unauthorized controls and tabs are never rendered (`if (!hasPermission(...)) return null`), never merely `disabled`.
3. **Read-Only Manager Observability**: Health and telemetry endpoints (`/api/stats/*`, `/api/system/health/ai`, `/api/system/logs/connectivity`, `/api/system/settings`, `/api/auth/permissions`) require `TASK_READ_TEAM` / `verify_manager_role`; destructive or config-mutation endpoints require `MCP_MANAGE` / `verify_admin_role`.
4. **Automated Contract Parity**: `python/tests/server/test_phase_7_1_route_parity.py` verifies 100% of `enduser-ui-fe/src/services/api/*.ts` paths exist in FastAPI `app.routes`.

---

## 6. L5 Closed-Loop Intelligence & Feedback Memory

1. **Actionable Daily Briefs**: When `ReportService` dispatches `Daily`, `dispatch_daily_action_bar()` attaches inline Telegram buttons (`ed_rl:daily` to re-push stalled lead cards; `ed_rb:daily` to trigger automated rewrite of `changes_requested` blog posts), and executive decisions are tracked via `MANAGEMENT_STEERING_FOCUS`.
2. **Editorial Feedback Memory (Librarian EXP-02/03)**: Rejections trigger `LibrarianService.archive_style_critique()` (`style-lesson-*` in `archon_sources`), retrieved before drafting via `LibrarianService.get_style_constraints(category="marketing")`; human edits are tracked via `AI_CORRECTION` logs in `/admin`.
3. **Lead Disqualification Memory**: Lost/archived leads trigger `LibrarianService.archive_failure_case()` (`fail-*` in `archon_sources`) and `JobBoardService._fetch_excluded_companies()` prevents re-recommending negatively archived companies.
