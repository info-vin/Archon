import asyncio
import logging
from typing import Any

from ...repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)




class LeadHandler(BaseRepository):
    """
    Handles all Leads CRUD and scoring logic for MarketingService.
    Physically decoupled for Phase 4.6.47.
    """

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)

    _WBR_CACHE_TTL_SECONDS = 30.0
    _wbr_cache: tuple[float, Any] | None = None

    async def _get_wbr_settings(self, config_cls: Any, loader: Any) -> Any:
        import sys
        import time

        use_cache = "pytest" not in sys.modules
        if use_cache:
            cached = LeadHandler._wbr_cache
            if cached is not None and (time.monotonic() - cached[0]) < self._WBR_CACHE_TTL_SECONDS:
                return cached[1]
        settings = await asyncio.to_thread(loader, config_cls, self.supabase_client)
        if use_cache:
            LeadHandler._wbr_cache = (time.monotonic(), settings)
        return settings

    async def list_leads(
        self, user_id: str | None = None, role: str | None = None, *, pipeline: bool = False
    ) -> list[dict]:
        from datetime import UTC, datetime

        from ...schemas.wbr_settings import WBRBenchmarkConfig
        from ..settings_service import load_settings_model
        from ..shared_constants import LeadStatusEnum

        columns = "id,company_name,job_title,status,created_at" if pipeline else "*"
        q = self.supabase_client.table("leads").select(columns)  # 合法
        if role == "sales" and user_id:
            q = q.or_(f"assigned_sales_id.eq.{user_id},assigned_sales_id.is.null")
        query = q.order("created_at", desc=True)

        (success, res), settings = await asyncio.gather(
            self.execute_query_async(query, "Failed to fetch leads"),
            self._get_wbr_settings(WBRBenchmarkConfig, load_settings_model),
        )
        if pipeline and (not success or not isinstance(res, dict) or not isinstance(res.get("data"), list)):
            raise RuntimeError("Failed to load sales pipeline")
        rows = res.get("data", []) if success and isinstance(res, dict) else []
        if not rows:
            return []

        threshold_days = max(1, settings.wbr_max_stalled_days)
        now = datetime.now(UTC)
        enriched: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            item["stalled_threshold_days"] = threshold_days
            item["is_stalled"] = False
            item["stalled_days"] = None
            if str(item.get("status") or "").lower() == LeadStatusEnum.QUALIFIED.value and item.get("created_at"):
                try:
                    raw_ts = str(item["created_at"]).replace("Z", "+00:00")
                    dt = datetime.fromisoformat(raw_ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    days = max(0, (now - dt).days)
                    item["stalled_days"] = days
                    item["is_stalled"] = days >= threshold_days
                except Exception:
                    pass
            enriched.append(item)
        return enriched

    async def create_lead(self, lead_data: dict[str, Any] | Any, creator_id: str | None = None) -> tuple[bool, dict]:
        if "created_from_user_id" in lead_data:
            del lead_data["created_from_user_id"]

        if not lead_data.get("enrichment_score") or lead_data.get("enrichment_score") == 0:
            lead_data["enrichment_score"] = await self.calculate_lead_score(lead_data.get("job_title"))

        source_url = lead_data.get("source_job_url")
        if source_url:


            _, existing = self.execute_query(self.supabase_client.table("leads").select("id").eq("source_job_url", source_url), "Check existing lead")  # 合法
            if isinstance(existing, dict) and existing.get("data"):
                if lead_data.get("pitch_content"):
                    self.execute_query(
                        self.supabase_client.table("leads").update({"pitch_content": lead_data["pitch_content"]}).eq("id", existing["data"][0]["id"]),  # 合法
                        "Update pitch content"
                    )
                return True, {"lead": existing["data"][0]}


        success, res = self.execute_query(self.supabase_client.table("leads").insert(lead_data), "Failed to create lead")  # 合法
        if success and isinstance(res, dict) and res.get("data"):
            return True, {"lead": res["data"][0]}
        return False, res

    async def update_lead(self, lead_id: str, update_data: dict[str, Any] | Any) -> tuple[bool, dict[str, Any] | Any]:
        from ..shared_constants import LeadStatusEnum
        from .lead_lifecycle_service import LeadLifecycleService

        raw_status = str(update_data.get("status") or "").strip().lower() if isinstance(update_data, dict) else ""
        lifecycle = LeadLifecycleService(self.supabase_client, execute_query_fn=self.execute_query)
        success, res = lifecycle.update_lead_fields(lead_id, dict(update_data), context=f"Failed to update lead {lead_id}")
        if success and isinstance(res, dict) and res.get("data"):
            lead_data = res["data"][0]
            returned_status = str(lead_data.get("status") or "").strip().lower()
            if raw_status == "lost" or returned_status == "lost" or (returned_status == LeadStatusEnum.ARCHIVED.value and update_data.get("lost_reason")):
                try:
                    from ..librarian_service import LibrarianService

                    librarian = LibrarianService()
                    # The lead data will contain company_name and job_title. We extract lost_reason.
                    reason = update_data.get("lost_reason", "No reason provided")
                    company = lead_data.get("company_name", "Unknown Company")
                    job = lead_data.get("job_title", "Unknown Job")
                    import asyncio

                    # Run archiving as a background task to prevent blocking the UI
                    asyncio.create_task(
                        librarian.archive_failure_case(
                            content=f"Lead marked as archived/lost. Need: {lead_data.get('identified_need')}",
                            reason=reason,
                            company=company,
                            job_title=job,
                            metadata={"lead_id": lead_id},
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to archive failure case for lead {lead_id}: {e}")
            return True, {"lead": lead_data}
        return False, res

    async def promote_to_vendor(
        self, lead_id: str, vendor_name: str, email: str | None, notes: str | None, owner_id: str
    ) -> tuple[bool, dict]:
        try:
            vendor_data = {
                "name": vendor_name,
                "contact_email": email,
                "description": notes or "Promoted",
                "status": "active",
                "owner_id": owner_id,
            }
            success, vendor_res = self.execute_query(self.supabase_client.table("vendors").insert(vendor_data), "Insert vendor")  # 合法
            if not success or not vendor_res.get("data"):
                return False, {"error": "Failed to create vendor"}

            new_vendor_id = vendor_res["data"][0]["id"]
            from .lead_lifecycle_service import LeadLifecycleService

            LeadLifecycleService(self.supabase_client, execute_query_fn=self.execute_query).mark_converted(lead_id)
            self.execute_query(self.supabase_client.table("visit_logs").update({"customer_id": new_vendor_id}).eq("lead_id", lead_id), "Update visit logs")  # 合法
            return True, {"vendor": vendor_res["data"][0]}
        except Exception as e:
            return False, {"error": str(e)}

    async def calculate_lead_score(self, job_title: str | None) -> int:
        try:
            from ..settings_service import SettingsService

            settings = SettingsService(self.supabase_client)
            from ...schemas.settings import LeadScoringConfig
            try:
                config = LeadScoringConfig.model_validate(settings.get_all_settings())
            except Exception as e:
                logger.warning(f"Failed to parse LeadScoringConfig, using defaults: {e}")
                config = LeadScoringConfig()

            w_strat = config.score_strategic
            w_tech = config.score_technical
            w_ops = config.score_operational
            w_base = config.score_base

            title = str(job_title or "").upper()
            if any(kw in title for kw in ["DIRECTOR", "VP", "HEAD", "CHIEF", "ARCHITECT", "FOUNDER"]): # 合法
                return w_strat
            if any(kw in title for kw in ["AI", "ML", "MACHINE LEARNING", "DATA", "PYTHON", "ENGINEER"]):
                return w_tech
            if any(kw in title for kw in ["MANAGER", "LEAD", "SENIOR", "TEAM LEAD"]):
                return w_ops
            return w_base
        except Exception as e:
            logger.warning(f"Lead Scoring Failed: {e}. Falling back to 40.")
            return 40

    async def reset_leads(self) -> bool:
        try:
            self.execute_query(self.supabase_client.table("leads").delete().eq("status", "archived").neq("id", "00000000-0000-0000-0000-000000000000"), "Reset leads (Clear Archived)")  # 合法
            return True
        except Exception as e:
            logger.error(f"Failed to reset leads: {e}")
            return False
