# Phase 5.44: Blog Quality Gate SSOT & Freelance Source Filter

**Status**: Completed & Archived (2026-12-14)
**Branch**: `dev/twins`

## Problem Statement (As-Is)
1. **Low-ROI Source Noise**: 104 job board crawler still admits freelance/outsourcing/piece-rate listings (e.g., `外部合作`, `論件計酬`, `接案`, `外包`) into `leads` and downstream blog generation, producing low-ROI targets such as 聲活數位 (`2ec434fa-41b5-4de9-95d4-851980b51a25`).
2. **Split Scoring Pipelines (Non-SSOT)**: `BlogGenerator` had divergent scoring paths across `draft_daily_market_report_physical`, `draft_blog`, `draft_from_leads_physical`, and `submit_blog` (which used a hardcoded `< 50` threshold).
3. **Inflated Evidence Bonus (False 100/100)**: `BlogQualityConfig.blog_evidence_terms` included generic words (`專案`, `經驗`, `來源`) that allowed templated articles without concrete metrics or real case evidence to receive full evidence points and reach 100/100.

## Target Architecture (To-Be)
1. **Layer 1.5 Source Filtering (0 new logic)**:
   - Extend `CrawlerJobConfig.dual_track_exclude_title_keywords` with `接案,外包,外部合作`.
   - Extend `CrawlerJobConfig.dual_track_exclude_salary_keywords` with `論件計酬`.
   - Sync both keys into `migration/2026_05_december_settings_and_prompts_consolidated.sql`.
2. **Single SSOT Scoring Pipeline (DRY/SSOT)**:
   - Unify `BlogGenerator` entry points (`draft_blog`, `draft_daily_market_report_physical`, `draft_from_leads_physical`, `submit_blog`) onto `BlogQualityConfig` (`blog_min_send_score = 85`), `calculate_ai_score(content, *, title="", context_text="")`, and `_resolve_post_status(score, low_status=...)`.
   - Remove hardcoded `< 50` in `submit_blog` and gate low-scoring `draft_blog` outputs to `"draft"`.
3. **Evidence Grounding Cap**:
   - Tighten `BlogQualityConfig.blog_evidence_terms` to `"實測,案例,上線,紀錄,數據"` (removing generic `專案,經驗,來源`).
   - Update `EEAT_JUDGE_SYSTEM_PROMPT` to explicitly forbid 5/5 (100 pts) when concrete metrics or real case evidence are absent.

## Verification Gates (Verified)
- `uv run ruff check src/ tests/` (All checks passed)
- `uv run mypy src/` (0 errors across 311 source files)
- `uv run pytest tests/server/services/test_blog_quality_gate.py tests/server/services/test_job_board_service.py tests/server/services/test_marketing_service_delegation.py -q` (passed)
- `python scripts/preflight_telegram.py --dry-run` (passed)
- `python scripts/phase_audit.py --offline` (0 monoliths, 0 SSOT violations)
