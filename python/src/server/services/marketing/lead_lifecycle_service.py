"""Single domain state machine for leads lifecycle transitions (Phase 7.1 Wave 1)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from ...repositories.base_repository import BaseRepository
from ...schemas.scheduler_settings import SchedulerConfig
from ..settings_service import load_settings_model
from ..shared_constants import LeadStatusEnum

_VALID_LEAD_STATUSES: frozenset[str] = frozenset(item.value for item in LeadStatusEnum)
_LEGACY_STATUS_ALIASES: dict[str, str] = {
    "lost": LeadStatusEnum.ARCHIVED.value,
    "won": LeadStatusEnum.CONVERTED.value,
}
_TERMINAL_LEAD_STATUSES: list[str] = [
    LeadStatusEnum.CONVERTED.value,
    LeadStatusEnum.DORMANT.value,
    LeadStatusEnum.ARCHIVED.value,
]


class LeadLifecycleService(BaseRepository):
    """Sole authorized state-transition writer for public.leads."""

    def __init__(self, supabase_client: Any, *, execute_query_fn: Any = None) -> None:
        super().__init__(supabase_client)
        self._exec = execute_query_fn or self.execute_query

    @staticmethod
    def normalize_status(status: str) -> str:
        """Normalize legacy aliases ('LOST'->'archived', 'won'->'converted') and validate SSOT enum."""
        raw = str(status or "").strip().lower()
        canonical = _LEGACY_STATUS_ALIASES.get(raw, raw)
        if canonical not in _VALID_LEAD_STATUSES:
            raise ValueError(f"Invalid leads status '{status}'. Allowed: {sorted(_VALID_LEAD_STATUSES)}")
        return canonical

    def _prepare_update_payload(self, fields: dict[str, Any]) -> dict[str, Any]:
        payload = dict(fields)
        if "status" in payload and payload["status"] is not None:
            payload["status"] = self.normalize_status(str(payload["status"]))
        return payload

    def update_lead_fields(
        self,
        lead_id: str,
        fields: dict[str, Any],
        *,
        context: str = "Update lead",
    ) -> tuple[bool, dict[str, Any]]:
        """Update lead fields while enforcing canonical LeadStatusEnum values."""
        payload = self._prepare_update_payload(fields)
        return self._exec(
            self.supabase_client.table("leads").update(payload).eq("id", lead_id),  # 合法
            context,
        )

    def mark_contacted(
        self,
        lead_id: str,
        *,
        followup_days: int,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any], datetime]:
        """Transition lead to contacted with last_contacted_at and next_followup_date."""
        ts = now or datetime.now(UTC)
        next_followup = ts + timedelta(days=max(1, followup_days))
        ok, res = self.update_lead_fields(
            lead_id,
            {
                "status": LeadStatusEnum.CONTACTED.value,
                "last_contacted_at": ts.isoformat(),
                "next_followup_date": next_followup.isoformat(),
            },
            context="Mark lead contacted",
        )
        return ok, res, next_followup

    def mark_converted(self, lead_id: str) -> tuple[bool, dict[str, Any]]:
        """Transition lead to converted when promoted to a vendor/customer."""
        return self.update_lead_fields(
            lead_id,
            {"status": LeadStatusEnum.CONVERTED.value},
            context="Mark lead converted",
        )

    def mark_dormant(
        self,
        lead_id: str,
        *,
        reason: str = "stale_auto_dormant",
    ) -> tuple[bool, dict[str, Any]]:
        """Transition a stalled lead to dormant with an explicit reason."""
        return self.update_lead_fields(
            lead_id,
            {
                "status": LeadStatusEnum.DORMANT.value,
                "auto_archived_reason": reason,
            },
            context=f"Mark lead {lead_id} dormant",
        )

    def archive_lead(
        self,
        lead_id: str,
        *,
        reason: str = "archived",
    ) -> tuple[bool, dict[str, Any]]:
        """Archive a skipped or disqualified lead with reason recorded for L5 memory."""
        return self.update_lead_fields(
            lead_id,
            {
                "status": LeadStatusEnum.ARCHIVED.value,
                "auto_archived_reason": reason,
            },
            context=f"Archive lead {lead_id}",
        )

    def fetch_stale_leads(self, *, limit: int = 3) -> tuple[int, list[dict[str, Any]]]:
        """Fetch top active leads older than SchedulerConfig.stale_lead_threshold_days."""
        threshold_days = max(1, load_settings_model(SchedulerConfig, self.supabase_client).stale_lead_threshold_days)
        cutoff_date = (datetime.now(UTC) - timedelta(days=threshold_days)).isoformat()
        ok, res = self.execute_query(
            self.supabase_client.table("leads")  # 合法
            .select("id, company_name, job_title, updated_at, enrichment_score")
            .lt("updated_at", cutoff_date)
            .not_.in_("status", _TERMINAL_LEAD_STATUSES)  # 合法
            .order("enrichment_score", desc=True)
            .limit(max(1, limit)),
            "Fetch top stale leads",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        return threshold_days, [r for r in rows if isinstance(r, dict)]

    def fetch_recent_negative_rules(self, *, limit: int = 8) -> list[str]:
        """L5 Feedback Memory: summarize recent archived/lost lead reasons for screening avoidance."""
        ok, res = self.execute_query(
            self.supabase_client.table("leads")  # 合法
            .select("company_name, job_title, auto_archived_reason, lost_reason")
            .eq("status", LeadStatusEnum.ARCHIVED.value)
            .order("updated_at", desc=True)
            .limit(max(1, limit * 2)),
            "Fetch recent negative lead feedback",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        rules: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            reason = str(row.get("lost_reason") or row.get("auto_archived_reason") or "").strip()
            company = str(row.get("company_name") or "").strip()
            if reason and company:
                rules.append(f"{company}: {reason[:100]}")
            if len(rules) >= limit:
                break
        return rules
