"""
Worker Service for Archon (Phase 5.1.0)
Handles DB-based task queueing and background execution to replace synchronous blocking.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.services.agent_service import agent_service
from src.server.services.projects.task_service import task_service
from src.server.services.shared_constants import TaskStatusEnum
from src.server.services.system.rate_limiter import global_throttler
from src.server.services.system.worker_recovery import (
    build_worker_execution_metadata,
    build_worker_recovery_metadata,
    has_interrupted_execution_side_effect,
    hydrate_task_metadata,
    inspect_zombie_task_receipts,
)

logger = get_logger(__name__)


class WorkerService:
    """
    Background worker that polls for 'dispatched' tasks and executes them.
    """

    def __init__(self, max_concurrent_tasks: int = 3) -> None:
        from src.server.services.settings_service import SettingsService
        settings = SettingsService()
        self.poll_interval = float(settings.get_setting("WORKER_POLL_INTERVAL") or 5.0)
        self._running = False
        self._task: asyncio.Task[Any] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._active_task_ids: set[str] = set()
        # Phase 5.1.1 Milestone 3.2: Semaphore concurrency protection
        self._semaphore = asyncio.Semaphore(max_concurrent_tasks)

    async def start(self) -> None:
        """Start the background worker loop"""
        if self._running:
            return

        self._running = True

        # 0. Phase 5.10.5: Recover Zombie Tasks
        await self._recover_zombie_tasks()

        self._task = asyncio.create_task(self._run_loop())
        logger.info(
            f"🚀 Worker Service started (poll interval: {self.poll_interval}s, max concurrency: {self._semaphore._value})"
        )

    async def stop(self) -> None:
        """Stop the background worker loop and gracefully cancel/drain in-flight tasks."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        pending = [t for t in list(self._active_tasks) if not t.done()]
        if pending:
            for t in pending:
                t.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=10.0)
            except TimeoutError:
                logger.warning("Worker Service stop timed out waiting for %d active task(s) to cancel", len(pending))
        logger.info("🛑 Worker Service stopped")

    async def _run_loop(self) -> None:
        """Main polling loop"""
        while self._running:
            try:
                await self._process_queued_tasks()
            except Exception as e:
                logger.error(f"Error in worker loop: {e}", exc_info=True)

            await asyncio.sleep(self.poll_interval)

    async def _recover_zombie_tasks(self) -> None:
        """Find stuck tasks (processing/doing) from previous interrupted runs and apply DLQ logic."""
        logger.info("🧹 Scanning for zombie tasks...")

        # Fetch both 'processing' and 'doing' statuses
        tasks_to_recover = []
        for status in [TaskStatusEnum.PROCESSING, TaskStatusEnum.DOING]:
            success, result = await task_service.list_tasks(status=status)
            if success and result.get("tasks"):
                tasks_to_recover.extend(result["tasks"])

        if not tasks_to_recover:
            return

        logger.info(f"🧟 Found {len(tasks_to_recover)} zombie tasks. Applying Reaper/DLQ pattern...")

        from src.server.services.settings_service import SettingsService
        settings = SettingsService()
        max_retries = int(settings.get_setting("WORKER_MAX_RETRIES") or 3)

        for task in tasks_to_recover:
            task_id = task["id"]
            retry_count = task.get("retry_count") or 0
            prev_status = str(task.get("status") or TaskStatusEnum.PROCESSING.value)
            now_iso = datetime.now(UTC).isoformat()
            meta_ok, existing_meta = await hydrate_task_metadata(task_service, task)
            if not meta_ok:
                logger.error("🛑 Zombie task %s skipped because internal metadata could not be hydrated.", task_id)
                continue
            hydrated_task = {**task, "metadata": existing_meta}

            should_block, block_reason, receipt_summaries = inspect_zombie_task_receipts(
                getattr(task_service, "supabase_client", None), hydrated_task
            )
            if not should_block and has_interrupted_execution_side_effect(existing_meta):
                should_block = True
                block_reason = "interrupted_inflight_execution"
            if should_block:
                desc = task.get("description", "")
                append_msg = (
                    f"\n\n[系統紀錄] 偵測到未確認副作用或待核對回執 ({block_reason})，停止自動重派，請人工對帳或走安全檢查點恢復。"
                )
                recovery_meta = build_worker_recovery_metadata(
                    existing_meta,
                    action="blocked_unknown_side_effect",
                    previous_status=prev_status,
                    new_status=TaskStatusEnum.FAILED.value,
                    attempt=retry_count,
                    max_retries=max_retries,
                    detected_at=now_iso,
                    interrupted_at=task.get("updated_at"),
                    block_reason=block_reason,
                    receipt_summaries=receipt_summaries,
                )
                await task_service.update_task(
                    task_id,
                    {
                        "status": TaskStatusEnum.FAILED,
                        "description": desc + append_msg,
                        "metadata": recovery_meta,
                    },
                )
                logger.error(
                    "🛑 Zombie task %s blocked from re-dispatch (%s); receipts=%d",
                    task_id,
                    block_reason,
                    len(receipt_summaries),
                )
                continue

            if retry_count < max_retries:
                # Automatic Retry
                new_retry_count = retry_count + 1
                desc = task.get("description", "")
                append_msg = f"\n\n[系統紀錄] 理解問題: 系統意外中斷導致任務卡死 (Zombie). 嘗試重新執行 (Attempt {new_retry_count}/{max_retries})."
                recovery_meta = build_worker_recovery_metadata(
                    existing_meta,
                    action="redispatched",
                    previous_status=prev_status,
                    new_status=TaskStatusEnum.DISPATCHED.value,
                    attempt=new_retry_count,
                    max_retries=max_retries,
                    detected_at=now_iso,
                    interrupted_at=task.get("updated_at"),
                    receipt_summaries=receipt_summaries,
                )
                await task_service.update_task(task_id, {
                    "status": TaskStatusEnum.DISPATCHED,
                    "retry_count": new_retry_count,
                    "description": desc + append_msg,
                    "metadata": recovery_meta,
                })
                logger.warning(f"🔄 Recovered zombie task {task_id} -> dispatched (Attempt {new_retry_count}/{max_retries})")
            else:
                # Dead Letter Queue
                desc = task.get("description", "")
                append_msg = f"\n\n[系統紀錄] DLQ: 任務已連續失敗或中斷 {max_retries} 次，放棄自動重試。"
                recovery_meta = build_worker_recovery_metadata(
                    existing_meta,
                    action="dlq_failed",
                    previous_status=prev_status,
                    new_status=TaskStatusEnum.FAILED.value,
                    attempt=retry_count,
                    max_retries=max_retries,
                    detected_at=now_iso,
                    interrupted_at=task.get("updated_at"),
                    block_reason="max_retries_exceeded",
                    receipt_summaries=receipt_summaries,
                )
                await task_service.update_task(task_id, {
                    "status": TaskStatusEnum.FAILED,
                    "description": desc + append_msg,
                    "metadata": recovery_meta,
                })
                logger.error(f"💀 Zombie task {task_id} exceeded MAX_RETRIES ({max_retries}). Moved to DLQ (failed).")

    async def _process_queued_tasks(self) -> None:
        """Fetch and execute dispatched tasks"""
        # 1. Fetch tasks with status='dispatched'
        # We use task_service.list_tasks which internally calls query_logic
        success, result = await task_service.list_tasks(status="dispatched")
        if not success or not result.get("tasks"):
            return

        tasks = result["tasks"]
        logger.info(f"📥 Worker found {len(tasks)} dispatched tasks. Processing...")

        async def _execute_with_semaphore(
            task_id: str, agent_id: str, attempt_id: str, current_meta: dict[str, Any]
        ) -> None:
            stage = "semaphore_wait"
            try:
                async with self._semaphore:
                    stage = "rate_limit_wait"
                    from src.server.services.settings_service import SettingsService
                    settings = SettingsService()
                    tier = settings.get_setting("WORKER_RATE_LIMIT_TIER") or "lite"
                    # 3. Wait for rate limit capacity before executing
                    await global_throttler.wait_for_capacity(tier=tier)

                    # 4. Execute the task
                    stage = "executing_agent"
                    logger.info("⚙️ Worker executing task %s for agent %s (attempt=%s)", task_id, agent_id, attempt_id)
                    # We call run_agent_task with immediate=True to bypass enqueuing
                    await agent_service.run_agent_task(task_id=task_id, agent_id=agent_id, immediate=True)
            except asyncio.CancelledError:
                logger.warning("Worker task %s cancelled during shutdown (stage=%s attempt=%s)", task_id, stage, attempt_id)
                cancel_meta = build_worker_execution_metadata(
                    current_meta,
                    stage=stage,
                    attempt_id=attempt_id,
                    agent_id=agent_id,
                    status="cancelled",
                    timestamp=datetime.now(UTC).isoformat(),
                    error_type="CancelledError",
                )
                if stage == "executing_agent":
                    cancel_meta["blocked_unknown_side_effect"] = True
                try:
                    upd_res = await task_service.update_task(
                        task_id,
                        {"status": TaskStatusEnum.FAILED, "metadata": cancel_meta},
                    )
                    ok_upd = bool(upd_res[0]) if isinstance(upd_res, tuple) and len(upd_res) >= 1 else bool(upd_res)
                    if not ok_upd:
                        logger.error("Worker failed to persist cancellation status for task %s (attempt=%s)", task_id, attempt_id)
                except Exception:
                    logger.error("Worker error persisting cancellation diagnostic for task %s", task_id)
                raise
            except Exception as e:
                logger.error(f"Worker failed to execute task {task_id} at stage={stage}: {type(e).__name__}", exc_info=True)
                fail_meta = build_worker_execution_metadata(
                    current_meta,
                    stage=stage,
                    attempt_id=attempt_id,
                    agent_id=agent_id,
                    status="failed",
                    timestamp=datetime.now(UTC).isoformat(),
                    error_type=type(e).__name__,
                )
                if stage == "executing_agent":
                    fail_meta["blocked_unknown_side_effect"] = True
                try:
                    upd_res = await task_service.update_task(
                        task_id,
                        {"status": TaskStatusEnum.FAILED, "metadata": fail_meta},
                    )
                    ok_upd = bool(upd_res[0]) if isinstance(upd_res, tuple) and len(upd_res) >= 1 else bool(upd_res)
                    if not ok_upd:
                        logger.error("Worker failed to persist failure status for task %s (attempt=%s)", task_id, attempt_id)
                except Exception:
                    logger.error("Worker error persisting failure status for task %s", task_id)
            finally:
                self._active_task_ids.discard(task_id)

        from src.server.services.scheduler.utils import normalize_agent_identity

        for task in tasks:
            task_id = task["id"]
            if task_id in self._active_task_ids:
                logger.info("Worker skipping task %s already active in this worker instance", task_id)
                continue
            raw_agent = task.get("assignee_id") or task.get("assignee")

            if not raw_agent:
                logger.warning(f"Task {task_id} is dispatched but has no assignee. Skipping.")
                continue

            agent_id, _ = normalize_agent_identity(str(raw_agent))
            meta_ok, existing_meta = await hydrate_task_metadata(task_service, task)
            if not meta_ok:
                logger.error("Worker failed to hydrate metadata for task %s; refusing to execute agent.", task_id)
                continue
            attempt_id = f"att-{uuid.uuid4().hex[:10]}"
            claimed_patch = build_worker_execution_metadata(
                existing_meta,
                stage="claimed_processing",
                attempt_id=attempt_id,
                agent_id=agent_id,
                status="processing",
                timestamp=datetime.now(UTC).isoformat(),
            )

            # 2. Mark as processing synchronously; MUST verify update succeeded before executing agent
            claim_result = await task_service.update_task(
                task_id,
                {"status": TaskStatusEnum.PROCESSING, "metadata": claimed_patch},
            )
            claim_ok = bool(claim_result[0]) if isinstance(claim_result, tuple) and len(claim_result) >= 1 else bool(claim_result)
            if not claim_ok:
                logger.error("Worker failed to transition task %s to processing; refusing to execute agent.", task_id)
                continue

            claim_payload = claim_result[1] if isinstance(claim_result, tuple) and len(claim_result) >= 2 else None
            returned_task = claim_payload.get("task") if isinstance(claim_payload, dict) else None
            if isinstance(returned_task, dict) and isinstance(returned_task.get("metadata"), dict):
                current_meta = dict(returned_task["metadata"])
            else:
                current_meta = {**existing_meta, **claimed_patch}

            # Track concurrent execution bounded by the Semaphore so stop() can drain cleanly
            self._active_task_ids.add(task_id)
            bg_task = asyncio.create_task(_execute_with_semaphore(task_id, agent_id, attempt_id, current_meta))
            self._active_tasks.add(bg_task)

            def _release_task(done_task: asyncio.Task[Any], tid: str = task_id) -> None:
                self._active_tasks.discard(done_task)
                self._active_task_ids.discard(tid)

            bg_task.add_done_callback(_release_task)


worker_service = WorkerService()
