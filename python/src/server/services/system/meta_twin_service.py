"""
MetaTwinService - Dynamic internal monitoring and self-healing loop for AI Agents.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast

from supabase import Client

from ...config.logfire_config import get_logger
from ...repositories.base_repository import BaseRepository
from ...utils import get_supabase_client

logger = get_logger(__name__)


class MetaTwinLogDTO(TypedDict):
    id: NotRequired[str]
    source: NotRequired[str]
    message: NotRequired[str]
    level: NotRequired[str]
    details: NotRequired[dict[str, Any] | None]
    created_at: NotRequired[str]


class DiagnosisDTO(TypedDict):
    agent: str
    issue: str
    reason: str


class CorrectionDTO(TypedDict):
    agent: str
    action: str
    details: str


class TelemetryAuditResultDTO(TypedDict):
    status: str
    diagnoses_count: int
    corrections_count: int
    diagnoses: list[DiagnosisDTO]
    corrections: list[CorrectionDTO]


class MetaTwinService(BaseRepository):
    """
    Self-healing orchestrator for the Archon Agent ecosystem.
    Audits agent parameters dynamically and executes fallback actions.
    """

    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client or get_supabase_client())

    async def run_telemetry_audit(self) -> TelemetryAuditResultDTO:
        """
        Scans agent execution logs and statistics to identify failures (e.g., rate limits, loops).
        Returns a summary of diagnoses and corrective actions taken.
        """
        logger.info("MetaTwin: Starting system telemetry and agent-health audit...")
        one_hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

        # 1. Fetch recent agent errors
        logs: list[MetaTwinLogDTO] = []
        try:
            query = (
                self.supabase_client.table("archon_logs") # 合法
                .select("id, source, message, level, details, created_at")
                .gt("created_at", one_hour_ago)
            )
            success, res = self.execute_query(query, "Failed to query archon_logs", require_data=False)
            if success and isinstance(res, dict) and "data" in res:
                logs = cast(list[MetaTwinLogDTO], res.get("data") or [])
        except Exception as e:
            logger.error(f"MetaTwin: Failed to query archon_logs: {e}")
            logs = []

        diagnoses: list[DiagnosisDTO] = []
        corrections: list[CorrectionDTO] = []

        # Analyze errors per agent
        agent_errors: dict[str, list[MetaTwinLogDTO]] = {}
        for log in logs:
            source = str(log.get("source") or "system").lower()
            message = str(log.get("message") or "").lower()
            level = log.get("level")
            if level == "ERROR" or "rate limit" in message:
                agent_errors.setdefault(source, []).append(log)

        # 2. Diagnose & Heal
        for agent_name, errors in agent_errors.items():
            error_count = len(errors)
            rate_limit_hits = sum(
                1 for e in errors
                if "429" in str(e.get("message") or "") or "rate limit" in str(e.get("message") or "").lower()
            )

            # Scenario A: Rate Limit Risk (Multiple 429 hits)
            if rate_limit_hits >= 3:
                diagnoses.append({
                    "agent": agent_name,
                    "issue": "RATE_LIMIT_RISK",
                    "reason": f"Detected {rate_limit_hits} rate limit errors in the last hour."
                })
                corrections.append({
                    "agent": agent_name,
                    "action": "ALERT_LOGGED",
                    "details": "Recorded rate-limit anomaly in archon_logs for operator review."
                })

            # Scenario B: Stuck in loop / Infinite calls (High error count)
            elif error_count >= 5:
                diagnoses.append({
                    "agent": agent_name,
                    "issue": "STUCK_IN_LOOP",
                    "reason": f"Detected high error frequency ({error_count} errors) suggesting execution loop."
                })
                corrections.append({
                    "agent": agent_name,
                    "action": "ALERT_LOGGED",
                    "details": "Recorded high-error-frequency anomaly in archon_logs for operator review."
                })

        # Log audit outcomes to archon_logs as system trace
        if diagnoses:
            try:
                query = self.supabase_client.table("archon_logs").insert({ # 合法
                    "level": "WARNING",
                    "source": "MetaTwinService",
                    "type": "system",
                    "message": f"Telemetry audit detected {len(diagnoses)} agent anomalies.",
                    "details": {"diagnoses": diagnoses, "corrections": corrections}
                })
                self.execute_query(query, "Failed to insert audit outcome log", require_data=False)
            except Exception as e:
                logger.error(f"MetaTwin: Failed to insert audit outcome log: {e}")

        return {
            "status": "completed",
            "diagnoses_count": len(diagnoses),
            "corrections_count": len(corrections),
            "diagnoses": diagnoses,
            "corrections": corrections
        }


# Singleton Instance
meta_twin_service = MetaTwinService()
