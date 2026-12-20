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
            if payload["status"] == LeadStatusEnum.CONTACTED.value:
                now = datetime.now(UTC)
                if not payload.get("last_contacted_at"):
                    payload["last_contacted_at"] = now.isoformat()
                if not payload.get("next_followup_date"):
                    from ...schemas.settings import CrawlerJobConfig

                    followup_days = max(1, load_settings_model(CrawlerJobConfig, self.supabase_client).lead_followup_days)
                    payload["next_followup_date"] = (now + timedelta(days=followup_days)).isoformat()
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

    def fetch_active_104_urls(self, *, limit: int = 50) -> list[str]:
        """Return qualified 104 job URLs for edge liveness verification."""
        ok, res = self.execute_query(
            self.supabase_client.table("leads")  # 合法
            .select("source_job_url")
            .eq("status", LeadStatusEnum.QUALIFIED.value)
            .ilike("source_job_url", "%104.com.tw/job/%")
            .order("created_at", desc=True)
            .limit(max(1, limit)),
            "Fetch active qualified 104 lead URLs",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        return [str(r["source_job_url"]).strip() for r in rows if isinstance(r, dict) and r.get("source_job_url")]

    def archive_closed_104_urls(
        self,
        closed_urls: list[str],
        *,
        reason: str = "job_closed_104",
    ) -> int:
        """Archive qualified leads whose 104 postings are confirmed closed (switch == off)."""
        cleaned = list(dict.fromkeys(u.strip() for u in closed_urls if isinstance(u, str) and u.strip()))
        if not cleaned:
            return 0
        ok, res = self._exec(
            self.supabase_client.table("leads")  # 合法
            .update(
                {
                    "status": LeadStatusEnum.ARCHIVED.value,
                    "auto_archived_reason": reason,
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            )
            .eq("status", LeadStatusEnum.QUALIFIED.value)
            .in_("source_job_url", cleaned),
            "Archive closed 104 qualified leads",
        )
        return len(res.get("data", [])) if ok and isinstance(res, dict) and isinstance(res.get("data"), list) else 0
