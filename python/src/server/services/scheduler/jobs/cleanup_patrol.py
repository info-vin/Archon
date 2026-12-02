"""
Cleanup Patrol for Scheduler
Handles deletion of probe data, stale sources, and orphaned indexes.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.services.shared_constants import AgentUUIDs

logger = get_logger(__name__)


async def archive_completed_tasks(supabase_client: Any = None) -> int:
    """Archive completed tasks older than TASK_ARCHIVE_RETENTION_DAYS to keep active boards focused."""
    from src.server.repositories.base_repository import BaseRepository
    from src.server.schemas.settings import SchedulerConfig
    from src.server.services.settings_service import SettingsService
    from src.server.utils import get_supabase_client

    supabase = supabase_client or get_supabase_client()
    try:
        raw_settings = SettingsService(supabase).get_all_settings()
        retention_days = max(1, SchedulerConfig.model_validate(raw_settings).task_archive_retention_days)
    except Exception:
        retention_days = SchedulerConfig().task_archive_retention_days

    cutoff_iso = (datetime.now(UTC) - timedelta(days=retention_days)).isoformat()
    repo = BaseRepository(supabase)
    query = (
        supabase.table("archon_tasks")  # 合法
        .update({"archived": True})
        .eq("status", "done")
        .eq("archived", False)
        .lt("updated_at", cutoff_iso)
    )
    ok, res = repo.execute_query(query, "Auto-archive completed tasks")
    archived_rows = res.get("data", []) if ok and isinstance(res, dict) and isinstance(res.get("data"), list) else []
    archived_count = len(archived_rows)
    if archived_count:
        logger.info(f"📦 Clockwork: Archived {archived_count} completed task(s) older than {retention_days} days.")
    return archived_count


async def cleanup_system_probes() -> bool:
    """Retention Policy: Deletes Probe data older than 48h."""
    logger.info("🧹 Clockwork: Running System Probe Cleanup...")
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.utils import get_supabase_client

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)
        cutoff_time = (datetime.now(UTC) - timedelta(hours=48)).isoformat()

        # 1. Leads cleanup
        success, res = repo.execute_query(
            supabase.table("leads").delete().eq("company_name", "System Probe").lt("created_at", cutoff_time),
            "Cleanup leads"
        )
        deleted_leads = len(res.get("data", []) if success else [])

        # 2. Content pages cleanup
        success, res_pages = repo.execute_query(
            supabase.table("archon_crawled_pages") # 合法
            .delete()
            .like("source_id", "pitch-systemprobe-%")
            .lt("created_at", cutoff_time),
            "Cleanup crawled pages"
        )
        deleted_pages = len(res_pages.get("data", []) if success else [])

        # 3. Document versions cleanup
        success, res_versions = repo.execute_query(
            supabase.table("archon_document_versions") # 合法
            .delete()
            .eq("created_by", AgentUUIDs.LIBRARIAN)
            .like("change_summary", "%System Probe%")
            .lt("created_at", cutoff_time),
            "Cleanup document versions"
        )
        deleted_versions = len(res_versions.get("data", []) if success else [])

        # 4. Sources cleanup
        success, res_sources = repo.execute_query(
            supabase.table("archon_sources") # 合法
            .delete()
            .like("source_id", "pitch-systemprobe-%")
            .lt("created_at", cutoff_time),
            "Cleanup sources"
        )
        deleted_sources = len(res_sources.get("data", []) if success else [])

        # 5. Clean up any orphaned sources in the database (e.g. leftover test files with no vector index)
        deleted_orphans = 0
        try:
            s_succ, sources_res = repo.execute_query(supabase.table("archon_sources").select("source_id"), "Fetch sources") # 合法
            all_sources = {s["source_id"] for s in (sources_res.get("data", []) if s_succ else [])}

            p_succ, pages_res = repo.execute_query(supabase.table("archon_crawled_pages").select("source_id"), "Fetch crawled pages") # 合法
            indexed_sources = {p["source_id"] for p in (pages_res.get("data", []) if p_succ else [])}

            orphaned_sources = all_sources - indexed_sources
            if orphaned_sources:
                logger.info(f"🧹 Clockwork: Found {len(orphaned_sources)} orphaned RAG sources. Pruning...")
                for sid in orphaned_sources:
                    # Capturing sid in a closure to fix B023
                    def delete_task(s_id: str = sid) -> None:
                        repo.execute_query(supabase.table("archon_document_versions").delete().eq("document_id", s_id), "Delete versions") # 合法
                        repo.execute_query(supabase.table("archon_project_sources").delete().eq("source_id", s_id), "Delete project sources") # 合法
                        repo.execute_query(supabase.table("archon_sources").delete().eq("source_id", s_id), "Delete sources") # 合法
                    delete_task()
                deleted_orphans = len(orphaned_sources)
                logger.info(f"✅ Clockwork: Pruned {deleted_orphans} orphaned sources.")
        except Exception as prune_err:
            logger.warning(f"⚠️ Clockwork: Failed to prune orphaned RAG sources: {prune_err}")

        archived_tasks = await archive_completed_tasks(supabase)

        if any([deleted_leads, deleted_pages, deleted_versions, deleted_sources, deleted_orphans, archived_tasks]):
            logger.info(
                f"✅ Clockwork: Cleanup complete. Deleted {deleted_leads} leads, {deleted_pages} pages, "
                f"{deleted_versions} versions, {deleted_sources} sources, {deleted_orphans} orphans; archived {archived_tasks} tasks."
            )
        else:
            logger.info("✅ Clockwork: Cleanup complete. No expired probe data or RAG orphans found.")
        return True
    except Exception as e:
        logger.error(f"💥 Clockwork: System Probe Cleanup Failed: {e}")
        return False
