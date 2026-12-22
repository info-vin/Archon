"""
Stats Package for Archon
Provides centralized metrics and performance auditing.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from ...repositories.base_repository import BaseRepository
from ._helpers import DEFAULT_ERROR_THRESHOLD, STATELESS_PATROL_JOBS
from .domains.agent_metrics import AgentMetrics, CommanderTrendDTO, ForceReadinessDTO
from .domains.domain_metrics import KnowledgeMetrics, MarketingMetrics
from .domains.system_metrics import SystemMetrics
from .performance import AgentXPStatDTO, PerformanceManager

logger = logging.getLogger(__name__)




class StatsService(BaseRepository):
    """
    Facade for all system statistics.
    """

    def __init__(self, supabase_client: Any = None) -> None:
        super().__init__(supabase_client)
        self.supabase = self.supabase_client
        self.agent_metrics = AgentMetrics(self.supabase)
        self.knowledge_metrics = KnowledgeMetrics(self.supabase)
        self.system_metrics = SystemMetrics(self.supabase)
        self.marketing_metrics = MarketingMetrics(self.supabase)
        self.performance = PerformanceManager(self.supabase)

    # --- METRICS & TRENDS ---
    async def get_marketing_intelligence(self) -> dict[str, Any]:
        return await self.marketing_metrics.get_marketing_intelligence()

    async def get_commander_trends(self) -> list[CommanderTrendDTO]:
        return await self.agent_metrics.get_commander_trends()

    async def get_force_readiness(self) -> ForceReadinessDTO:
        return await self.agent_metrics.get_force_readiness()

    async def get_knowledge_roi(self) -> dict[str, Any]:
        return await self.knowledge_metrics.get_knowledge_roi()

    async def get_sla_reliability(self) -> dict[str, Any]:
        return await self.system_metrics.get_sla_reliability()

    async def get_detailed_ai_usage(self, days: int = 30) -> dict[str, Any]:
        return await self.system_metrics.get_detailed_ai_usage(days)

    async def get_recent_token_usage(self, limit: int = 20) -> list[dict[str, Any]]:
        return await self.system_metrics.get_recent_token_usage(limit)

    # --- PERFORMANCE & XP ---
    @staticmethod
    def calculate_ai_score(content: str, metadata: dict | None = None) -> int:
        return PerformanceManager.calculate_ai_score(content, metadata)

    async def add_agent_action_log(
        self,
        agent_name: str,
        xp_change: int,
        message: str,
        details: dict | None = None,
        content: str | None = None,
        agent_id: str | None = None,
    ) -> None:
        await self.performance.add_agent_action_log(agent_name, xp_change, message, details, content, agent_id)

    async def get_agent_xp_stats(self) -> list[AgentXPStatDTO]:
        return await self.performance.get_agent_xp_stats()

    async def get_collab_synergy(self) -> dict[str, Any]:
        return await self.performance.get_collab_synergy()

    async def get_business_risks(self) -> list[dict[str, Any]]:
        return await self.performance.get_business_risks()

    _OVERVIEW_CACHE_TTL_SECONDS = 30.0
    _overview_cache: tuple[float, dict[str, Any]] | None = None
    _overview_inflight: dict[int, Any] = {}

    async def get_system_health_overview(self, force_refresh: bool = False) -> dict[str, Any]:
        """Consolidated health and performance overview for Admin with 30s TTL cache and singleflight."""
        import asyncio
        import sys
        import time

        use_cache = not force_refresh and "pytest" not in sys.modules
        if use_cache:
            cached = StatsService._overview_cache
            if cached is not None and (time.monotonic() - cached[0]) < self._OVERVIEW_CACHE_TTL_SECONDS:
                return cached[1]
            loop = asyncio.get_running_loop()
            loop_id = id(loop)
            inflight = StatsService._overview_inflight.get(loop_id)
            if inflight is not None:
                return await asyncio.shield(inflight)
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            StatsService._overview_inflight[loop_id] = fut
            try:
                result = await self._compute_system_health_overview()
            except BaseException as exc:
                if not fut.done():
                    fut.set_exception(exc)
                raise
            else:
                if result.get("status") in ("healthy", "degraded"):
                    StatsService._overview_cache = (time.monotonic(), result)
                if not fut.done():
                    fut.set_result(result)
                return result
            finally:
                StatsService._overview_inflight.pop(loop_id, None)
        return await self._compute_system_health_overview()

    async def _compute_system_health_overview(self) -> dict[str, Any]:
        """Compute consolidated health and performance overview using concurrent DB reads."""
        try:
            import asyncio

            from ..agent_registry import FALLBACK_AGENT_CONFIG
            from ..health_service import HealthService
            from ..scheduler_service import scheduler_service

            one_day_ago = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
            one_hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
            last_run_prefix = scheduler_service.last_run_prefix()

            (
                rag_health,
                (success, error_res),
                (success_cost, cost_res),
                (success_logs, logs_res),
                (agents_ok, agents_res),
                (success_db, db_keys_res),
            ) = await asyncio.gather(
                HealthService().check_rag_integrity(),
                self.execute_query_async(
                    self.supabase.table("archon_logs")  # 合法
                    .select("id", count="exact")
                    .eq("level", "ERROR")
                    .gt("created_at", one_day_ago),
                    "Get error count",
                ),
                self.execute_query_async(
                    self.supabase.table("token_usage").select("cost_usd").gt("created_at", one_day_ago),  # 合法
                    "Get token cost",
                ),
                self.execute_query_async(
                    self.supabase.table("archon_logs").select("source").gt("created_at", one_hour_ago),  # 合法
                    "Get active agents logs",
                ),
                self.execute_query_async(
                    self.supabase.table("archon_agents").select("agent_key, name, model_tier"),  # 合法
                    "Fetch agents manifest",
                    require_data=False,
                ),
                self.execute_query_async(
                    self.supabase.table("archon_settings").select("key, value").like("key", f"{last_run_prefix}%"),  # 合法
                    "Get db keys",
                ),
            )
            error_count = error_res.get("count", 0) if success else 0
            total_cost_24h = sum(float(r.get("cost_usd", 0)) for r in (cost_res.get("data", []) if success_cost else []))
            active_sources = {log["source"] for log in (logs_res.get("data", []) if success_logs else [])}
            active_sources_lower = [s.lower() for s in active_sources]

            db_agents = {
                str(row["agent_key"]): row
                for row in (agents_res.get("data") or [] if agents_ok and isinstance(agents_res, dict) else [])
                if isinstance(row, dict) and row.get("agent_key")
            }
            agents_manifest: list[dict[str, Any]] = [
                {
                    "id": key,
                    "name": str(db_agents.get(key, {}).get("name") or fallback_cfg["name"]).split(" (")[0],
                    "role": str(db_agents.get(key, {}).get("model_tier") or fallback_cfg.get("model_tier", "agent")),
                }
                for key, fallback_cfg in FALLBACK_AGENT_CONFIG.items()
            ]

            # 4. Phase 5.1.15: Clockwork Jobs Snapshot (reuses batched last_run query)
            clockwork_jobs: list[dict[str, Any]] = []
            try:
                last_run_rows = db_keys_res.get("data", []) if success_db and isinstance(db_keys_res, dict) else []
                last_run_map: dict[str, str | None] = {
                    str(row["key"]).replace(last_run_prefix, "").lower(): (
                        str(row["value"]) if row.get("value") is not None else None
                    )
                    for row in last_run_rows
                    if isinstance(row, dict) and row.get("key")
                }

                # Get memory state of scheduler jobs
                active_job_ids = set()
                if scheduler_service._scheduler:
                    for job in scheduler_service._scheduler.get_jobs():
                        active_job_ids.add(job.id)
                        next_run = job.next_run_time.isoformat() if job.next_run_time else None

                        # Handle stateless initial vs loop jobs and stateful catchup vs recurring jobs
                        display_id = (
                            job.id.replace("_initial", "")
                            .replace("_catchup", "")
                            .replace("_recurring", "")
                        )

                        # Determine Category based on phase 5.1.14 design
                        job_type = "stateful_daily"
                        if display_id in STATELESS_PATROL_JOBS:
                            job_type = "stateless_patrol"

                        # Deduplicate (preferring the active loop over the initial delay if both exist)
                        existing_job = next((j for j in clockwork_jobs if j["id"] == display_id), None)
                        if existing_job:
                            # Update next_run if this job is scheduled sooner
                            if next_run and (not existing_job["next_run"] or next_run < existing_job["next_run"]):
                                existing_job["next_run"] = next_run
                            existing_job["status"] = "scheduled"
                            continue

                        clockwork_jobs.append({
                            "id": display_id,
                            "name": display_id.replace("_", " ").title(),
                            "type": job_type,
                            "last_run": last_run_map.get(display_id.lower()),
                            "next_run": next_run,
                            "status": "scheduled" if next_run else "idle"
                        })

                # Find DB-only jobs that might have completed and been removed from scheduler
                for job_id, last_run_val in last_run_map.items():
                    if not any(j["id"] == job_id for j in clockwork_jobs):
                        clockwork_jobs.append({
                            "id": job_id,
                            "name": job_id.replace("_", " ").title(),
                            "type": "stateful_daily",
                            "last_run": last_run_val,
                            "next_run": None,
                            "status": "completed"
                        })

            except Exception as e:
                logger.error(f"Failed to fetch clockwork jobs: {e}")

            active_agents = []
            for agent in agents_manifest:
                agent_id = agent["id"]
                agent_id_compact = agent_id.replace("-", "")
                is_active = agent_id in active_sources or agent_id_compact in active_sources
                if not is_active:
                    for s_lower in active_sources_lower:
                        if agent_id in s_lower or agent_id_compact in s_lower:
                            is_active = True
                            break

                agent_data = {**agent, "status": "active" if is_active else "standby"}

                # Attach Phase 5.1.15 data to Clockwork
                if agent_id == "clockwork":
                    agent_data["jobs_snapshot"] = clockwork_jobs

                active_agents.append(agent_data)

            return {
                "status": "healthy" if rag_health.get("status") == "healthy" and error_count < DEFAULT_ERROR_THRESHOLD else "degraded",
                "rag": rag_health,
                "errors_24h": error_count,
                "active_agents": active_agents,
                "cost_24h": round(total_cost_24h, 4),
                "timestamp": datetime.now(UTC).isoformat(),
                "integrity_score": rag_health.get("score", 0),
                "knowledge_stats": {"total_nodes": rag_health.get("details", {}).get("total_sources", 0)},
            }
        except Exception as e:
            logger.error(f"StatsService: Overview failed: {e}")
            return {"status": "error", "error": str(e)}

    async def get_team_availability(self, user_ids: list[str], target_date: str) -> list[dict[str, Any]]:
        """Delegates to SystemMetrics for availability calculation (Phase 5.4.6)."""
        return await self.system_metrics.get_team_availability(user_ids, target_date)


# Global singleton instance
stats_service = StatsService()
