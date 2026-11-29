"""Unit tests for the in-process background task manager."""

import asyncio
from datetime import datetime, timedelta

import pytest

from src.server.services.background_task_manager import BackgroundTaskManager


@pytest.fixture
def settings_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    class Settings:
        def get_all_settings(self) -> dict[str, object]:
            return {}

    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda *_a, **_k: Settings())


@pytest.fixture
async def manager(settings_stub: None) -> BackgroundTaskManager:
    task_manager = BackgroundTaskManager(max_concurrent_tasks=2, metadata_retention_hours=1)
    yield task_manager
    await task_manager.cleanup()


async def _wait_for_status(task_manager: BackgroundTaskManager, task_id: str, expected: str) -> dict[str, object]:
    for _ in range(20):
        status = await task_manager.get_task_status(task_id)
        if status.get("status") == expected:
            return status
        await asyncio.sleep(0)
    raise AssertionError(f"task {task_id} did not reach {expected}")


async def test_submit_records_success_and_reuses_the_cleanup_task(manager: BackgroundTaskManager) -> None:
    async def work(value: str) -> str:
        return value

    callback = _Callback()
    task_id = await manager.submit_task(work, ("ok",), task_id="job-1", progress_callback=callback)
    assert task_id == "job-1"
    status = await _wait_for_status(manager, task_id, "complete")
    assert status["result"] == "ok"
    assert callback.payloads[-1]["percentage"] == 100
    cleanup = manager._cleanup_task
    assert cleanup is not None

    async def hold() -> str:
        await asyncio.Event().wait()
        return "held"

    second = await manager.submit_task(hold, (), task_id="job-2")
    assert second == "job-2"
    assert manager._cleanup_task is cleanup
    running = await manager.get_task_status("job-2")
    assert running["status"] == "running"


class _Callback:
    def __init__(self) -> None:
        self.payloads: list[dict[str, object]] = []

    async def __call__(self, task_id: str, payload: dict[str, object]) -> None:
        self.payloads.append(payload)


async def test_callback_errors_are_logged_for_success_and_failure(manager: BackgroundTaskManager) -> None:
    async def bad_callback(_task_id: str, _payload: dict[str, object]) -> None:
        raise RuntimeError("callback down")

    async def work() -> str:
        return "done"

    task_id = await manager.submit_task(work, (), progress_callback=bad_callback)
    status = await _wait_for_status(manager, task_id, "complete")
    assert status["result"] == "done"

    async def fail() -> None:
        raise RuntimeError("boom")

    failed_id = await manager.submit_task(fail, (), task_id="job-fail", progress_callback=bad_callback)
    failed_task = manager.active_tasks.get(failed_id)
    if failed_task is not None:
        with pytest.raises(RuntimeError, match="boom"):
            await failed_task
    status = await manager.get_task_status(failed_id)
    assert status["status"] == "error"
    assert status["error"] == "boom"


async def test_cancel_unknown_and_running_tasks(manager: BackgroundTaskManager) -> None:
    assert await manager.cancel_task("missing") is False

    release = asyncio.Event()

    async def hold() -> None:
        await release.wait()

    task_id = await manager.submit_task(hold, ())
    assert await manager.cancel_task(task_id) is True
    assert task_id not in manager.active_tasks
    assert manager.task_metadata[task_id]["status"] == "cancelled"
    release.set()


async def test_status_for_finished_injected_tasks_and_unknown_ids(manager: BackgroundTaskManager) -> None:
    async def ok() -> str:
        return "value"

    async def boom() -> None:
        raise RuntimeError("stored")

    done = asyncio.create_task(ok())
    failed = asyncio.create_task(boom())
    await asyncio.gather(done, failed, return_exceptions=True)
    manager.active_tasks["done"] = done
    manager.task_metadata["done"] = {"status": "running"}
    manager.active_tasks["failed"] = failed
    manager.task_metadata["failed"] = {"status": "running"}

    done_status = await manager.get_task_status("done")
    failed_status = await manager.get_task_status("failed")
    assert done_status["result"] == "value"
    assert failed_status["error"] == "stored"
    assert await manager.get_task_status("nobody") == {"error": "Task not found"}

    manager.active_tasks.clear()
    remembered = await manager.get_task_status("done")
    assert remembered["result"] == "value"


async def test_periodic_cleanup_drops_old_terminal_metadata(manager: BackgroundTaskManager) -> None:
    old = datetime.utcnow() - timedelta(hours=3)
    manager.task_metadata = {
        "old-done": {"status": "complete", "created_at": old},
        "old-error": {"status": "error", "created_at": old},
        "old-cancelled": {"status": "cancelled", "created_at": old},
        "fresh": {"status": "complete", "created_at": datetime.utcnow()},
        "running": {"status": "running", "created_at": old},
        "undated": {"status": "complete", "created_at": None},
    }
    sleeps = {"count": 0}

    async def fake_sleep(_seconds: float) -> None:
        sleeps["count"] += 1
        if sleeps["count"] > 1:
            raise asyncio.CancelledError()

    monkey_sleep = pytest.MonkeyPatch()
    monkey_sleep.setattr(asyncio, "sleep", fake_sleep)
    try:
        await manager._periodic_cleanup()
    finally:
        monkey_sleep.undo()
    assert "old-done" not in manager.task_metadata
    assert "old-error" not in manager.task_metadata
    assert "old-cancelled" not in manager.task_metadata
    assert "fresh" in manager.task_metadata
    assert "running" in manager.task_metadata
    assert "undated" in manager.task_metadata


async def test_periodic_cleanup_uses_defaults_and_retries_after_an_error(
    manager: BackgroundTaskManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenSettings:
        def get_all_settings(self) -> dict[str, object]:
            raise RuntimeError("settings down")

    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda *_a, **_k: BrokenSettings())
    manager.task_metadata = {"bad": {"status": "complete", "created_at": "not-a-date"}}
    sleeps = {"count": 0}

    async def fake_sleep(_seconds: float) -> None:
        sleeps["count"] += 1
        if sleeps["count"] > 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await manager._periodic_cleanup()
    assert sleeps["count"] == 3


async def test_cleanup_cancels_active_work_and_a_fresh_manager_is_a_no_op(settings_stub: None) -> None:
    idle = BackgroundTaskManager()
    idle.set_main_loop(asyncio.get_running_loop())
    await idle.cleanup()

    busy = BackgroundTaskManager()

    async def hold() -> None:
        await asyncio.Event().wait()

    await busy.submit_task(hold, ())
    await busy.cleanup()
    assert busy.active_tasks == {}
    assert busy.task_metadata == {}


async def test_global_manager_is_created_once_and_cleared(settings_stub: None, monkeypatch: pytest.MonkeyPatch) -> None:
    import src.server.services.background_task_manager as module

    monkeypatch.setattr(module, "_task_manager", None)
    first = module.get_task_manager()
    second = module.get_task_manager()
    assert first is second
    await module.cleanup_task_manager()
    assert module._task_manager is None
    await module.cleanup_task_manager()


async def test_submit_starts_a_new_cleanup_task_after_the_previous_one_finishes(
    manager: BackgroundTaskManager,
) -> None:
    async def work() -> str:
        return "ok"

    await manager.submit_task(work, ())
    cleanup = manager._cleanup_task
    assert cleanup is not None
    cleanup.cancel()
    await asyncio.gather(cleanup, return_exceptions=True)
    assert cleanup.done()
    await manager.submit_task(work, (), task_id="again")
    assert manager._cleanup_task is not cleanup
    await _wait_for_status(manager, "again", "complete")
