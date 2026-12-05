from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.credentials.manager import CredentialManager
from src.server.services.credentials.repository import CredentialRepository
from src.server.services.scheduler.jobs import cleanup_patrol, task_dispatcher


class TestCredentialRepository:
    def test_fetch_all_retry_and_crud(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("time.sleep", lambda _s: None)
        repo = CredentialRepository(supabase_client=MagicMock())
        repo.execute_query = MagicMock(  # type: ignore[method-assign]
            side_effect=[
                RuntimeError("ConnectionTerminated"),
                (True, {"data": [{"key": "K1", "value": "V1"}]}),
                RuntimeError("RemoteProtocolError"),
                (True, {"data": [{"key": "K2", "value": "V2"}]}),
                (False, {}),
                (True, {"data": [{"key": "K3", "value": "V3"}]}),
                (True, {"data": []}),
                (True, {"data": []}),
            ]
        )

        assert repo.fetch_all() == [{"key": "K1", "value": "V1"}]
        assert repo.fetch_by_category("ai") == [{"key": "K2", "value": "V2"}]
        assert repo.fetch_non_system_protected() == [{"key": "K3", "value": "V3"}]
        repo.upsert({"key": "K1", "value": "V1"})
        repo.delete("K1")


class TestCredentialManager:
    async def test_load_all_and_tier_management(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mgr = CredentialManager()
        assert mgr.get_active_tier() == 1
        mgr.set_active_tier(2)
        assert mgr.get_active_tier() == 2

        repo = MagicMock()
        repo.fetch_all.return_value = [
            {"key": "PLAIN_KEY", "is_encrypted": False, "value": "plain-val", "category": "general", "description": ""},
            {
                "key": "ENC_KEY",
                "is_encrypted": True,
                "encrypted_value": "cipher",
                "category": "secrets",
                "description": "d",
            },
        ]
        mgr._repository = repo
        loaded = await mgr.load_all_credentials()
        assert loaded["PLAIN_KEY"] == "plain-val"
        assert loaded["ENC_KEY"]["is_encrypted"] is True

        repo.fetch_all.side_effect = RuntimeError("db err")
        with pytest.raises(RuntimeError, match="db err"):
            await mgr.load_all_credentials()

    def test_get_supabase_client_missing_env_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mgr = CredentialManager()
        monkeypatch.delenv("SUPABASE_URL", raising=False)
        monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
        with pytest.raises(ValueError, match="SUPABASE_URL"):
            mgr._get_supabase_client()


class TestCleanupPatrol:
    async def test_cleanup_system_probes_deletes_and_prunes_orphans(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.server.utils.get_supabase_client", lambda: MagicMock())
        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {"TASK_ARCHIVE_RETENTION_DAYS": "14"}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)

        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            side_effect=[
                (True, {"data": [{"id": "l1"}]}),
                (True, {"data": [{"id": "p1"}]}),
                (True, {"data": []}),
                (True, {"data": [{"source_id": "s-old"}]}),
                (True, {"data": [{"source_id": "s-keep"}, {"source_id": "s-orphan"}]}),
                (True, {"data": [{"source_id": "s-keep"}]}),
                (True, {"data": []}),
                (True, {"data": []}),
                (True, {"data": []}),
                (True, {"data": [{"id": "t-arch-1"}]}),
            ],
        ) as exec_mock:
            await cleanup_patrol.cleanup_system_probes()
        assert exec_mock.call_count == 10

    async def test_archive_completed_tasks_uses_ssot_retention(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sb = MagicMock()
        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {"TASK_ARCHIVE_RETENTION_DAYS": "7"}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)

        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": [{"id": "t1"}, {"id": "t2"}]}),
        ):
            archived = await cleanup_patrol.archive_completed_tasks(supabase_client=sb)
        assert archived == 2
        lt_call = sb.table.return_value.update.return_value.eq.return_value.eq.return_value.lt.call_args
        assert lt_call.args[0] == "updated_at"


class TestTaskDispatcher:
    async def test_run_task_dispatcher_flushes_alerts_and_reclaims_zombies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(task_dispatcher, "get_supabase_client", lambda: MagicMock())
        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {"task_reclaim_timeout": 15, "zombie_task_alert_threshold": 0}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)

        tg_mock = MagicMock()
        tg_mock.send_message = AsyncMock(return_value=True)
        monkeypatch.setattr("src.server.services.system.telegram_service.telegram_service", tg_mock)

        agent_mock = MagicMock()
        agent_mock.run_agent_task = AsyncMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_mock)

        old_iso = (datetime.now(UTC) - timedelta(hours=30)).isoformat()
        fresh_iso = datetime.now(UTC).isoformat()

        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            side_effect=[
                # Pending telegram alerts (one expired, one fresh)
                (
                    True,
                    {
                        "data": [
                            {"id": "tg-old", "description": '{"text":"old"}', "created_at": old_iso},
                            {"id": "tg-new", "description": '{"text":"hello","parse_mode":""}', "created_at": fresh_iso},
                        ]
                    },
                ),
                (True, {"data": []}),  # mark expired errored
                (True, {"data": []}),  # mark sent done
                # Reclaim zombie tasks (z1 retryable, z2 exceeded max_reclaim_retries=2)
                (
                    True,
                    {
                        "data": [
                            {"id": "z1", "title": "Stuck Task", "metadata": {"reclaim_count": 0}},
                            {"id": "z2", "title": "Exhausted Task", "metadata": {"reclaim_count": 2}},
                        ]
                    },
                ),
                (True, {"data": []}),  # update z1 metadata for retry
                (True, {"data": []}),  # mark z2 errored
                (True, {"data": []}),  # insert archon_logs
                # Recurring / reclaimed retry tasks query
                (True, {"data": [{"id": "z1", "title": "Stuck Task", "assignee_id": "ai-dev-bot"}]}),
                (True, {"data": []}),  # log dispatched task
            ],
        ):
            await task_dispatcher.run_task_dispatcher()

        assert tg_mock.send_message.await_count >= 1
        agent_mock.run_agent_task.assert_awaited_once_with(task_id="z1", agent_id="ai-dev-bot")


class TestPatrolSentinelAndTechDebtBatch9:
    async def test_patrol_log_patrol_and_model_verification(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.server.services.scheduler.jobs import patrol

        monkeypatch.setattr("src.server.utils.get_supabase_client", lambda: MagicMock())
        monkeypatch.setattr("src.server.services.prompt_service.prompt_service.get_prompt", lambda _k: "Err:\n{error_summary}")
        monkeypatch.setattr("src.server.services.scheduler.utils.get_default_project_id", lambda *_a: "p1")

        task_svc = MagicMock()
        task_svc.create_task = AsyncMock(return_value=(True, {"task": {"id": "t1", "assignee_id": "ai-dev-bot"}}))
        monkeypatch.setattr("src.server.services.projects.task_service.task_service", task_svc)

        agent_svc = MagicMock()
        agent_svc.run_agent_task = AsyncMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_svc)

        from src.server.schemas.settings import SchedulerConfig

        monkeypatch.setattr(
            patrol,
            "load_scheduler_config",
            lambda *_a: SchedulerConfig.model_validate({"AUTO_REPAIR_DISPATCH_ENABLED": False}),
        )
        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            side_effect=[
                (True, {"data": []}),
                (True, {"data": [{"source": "api", "message": "boom"}]}),
                (True, {"data": [{"source": "api", "message": "boom"}]}),
                (True, {"data": []}),
                (True, {"data": [{"source": "api", "message": "boom again"}]}),
                (True, {"data": [{"id": "t1", "created_at": "2026-12-02T01:00:00Z"}]}),
            ],
        ):
            await patrol.run_log_patrol()
            agent_svc.run_agent_task.assert_not_awaited()
            # Default SSOT auto_repair_dispatch_enabled=False skips dispatch even on errors
            await patrol.run_log_patrol()
            agent_svc.run_agent_task.assert_not_awaited()

            monkeypatch.setattr(
                patrol,
                "load_scheduler_config",
                lambda *_a: SchedulerConfig.model_validate({"AUTO_REPAIR_DISPATCH_ENABLED": True}),
            )
            await patrol.run_log_patrol()
            assert task_svc.create_task.await_count == 1
            agent_svc.run_agent_task.assert_not_awaited()
            # During active cooldown window, subsequent error logs must NOT create duplicate repair tasks
            await patrol.run_log_patrol()
            assert task_svc.create_task.await_count == 1
            agent_svc.run_agent_task.assert_not_awaited()

    async def test_sentinel_api_deprecation_scan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.server.services.scheduler.jobs import sentinel_patrol

        monkeypatch.setattr(sentinel_patrol, "get_supabase_client", lambda: MagicMock())
        monkeypatch.setattr("src.server.services.prompt_service.prompt_service.get_prompt", lambda _k: "Scan docs")
        monkeypatch.setattr("src.server.services.scheduler.utils.get_default_project_id", lambda *_a: "p1")
        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)

        task_svc = MagicMock()
        task_svc.create_task = AsyncMock(return_value=(True, {"task": {"id": "t-scan", "assignee_id": "lib-1"}}))
        monkeypatch.setattr("src.server.services.projects.task_service.task_service", task_svc)

        agent_svc = MagicMock()
        agent_svc.run_agent_task = AsyncMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_svc)

        with patch("src.server.repositories.base_repository.BaseRepository.execute_query", return_value=(True, {"data": []})) as ex_mock:
            await sentinel_patrol.run_api_deprecation_scan()

        task_svc.create_task.assert_awaited_once()
        agent_svc.run_agent_task.assert_not_awaited()
        assert ex_mock.call_count == 1

    async def test_tech_debt_audit_ssot_audit_and_retrospective(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        from src.server.services.scheduler.jobs import tech_debt_patrol

        monkeypatch.setattr("src.server.utils.get_supabase_client", lambda: MagicMock())
        monkeypatch.setattr("src.server.services.scheduler.utils.get_default_project_id", lambda *_a: "p1")
        monkeypatch.setattr("src.server.services.prompt_service.prompt_service.get_prompt", lambda _k, default="": default or "{warnings_str}")

        task_svc = MagicMock()
        task_svc.create_task = AsyncMock(return_value=(True, {"task": {"id": "t-td", "assignee_id": "dev-1"}}))
        monkeypatch.setattr("src.server.services.projects.task_service.task_service", task_svc)

        agent_svc = MagicMock()
        agent_svc.run_agent_task = AsyncMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_svc)

        prps_dir = tmp_path / "PRPs"
        prps_dir.mkdir()
        for i in range(5):
            (prps_dir / f"Phase_{i}.md").write_text("done")

        monkeypatch.setattr("src.server.services.scheduler.utils.resolve_project_root", lambda _hint: tmp_path)
        monkeypatch.setattr(
            "src.server.services.scheduler.jobs.script_audit_helper.find_unreferenced_scripts",
            lambda _root: (["scripts/old.py"], ["scripts/archive/old2.py"]),
        )
        await tech_debt_patrol.run_tech_debt_audit()
        assert task_svc.create_task.await_count == 1

        # SSOT audit finds hardcoded host in python/src/sample.py
        src_dir = tmp_path / "python" / "src"
        src_dir.mkdir(parents=True)
        (src_dir / "sample.py").write_text('URL = "http://archon-mcp:8051"\n')
        await tech_debt_patrol.run_ssot_audit()
        assert task_svc.create_task.await_count == 2

        # Engineering retrospective with DB fallback
        beta_mock = MagicMock()
        beta_mock.run = AsyncMock(return_value=MagicMock(output="Retro summary"))
        monkeypatch.setattr("src.agents.workflow.engine_beta_graph.beta_graph", beta_mock)
        monkeypatch.setattr("src.server.config.config.get_config", lambda: MagicMock(weekly_engineering_retro_lookback_days=7))

        with (
            patch("subprocess.check_output", side_effect=RuntimeError("no git")),
            patch(
                "src.server.repositories.base_repository.BaseRepository.execute_query",
                side_effect=[
                    (True, {"data": [{"updated_at": "2026-12-01", "status": "done", "title": "Fix", "assignee": "dev"}]}),
                    (True, {"data": [{"created_at": "2026-12-01", "level": "INFO", "source": "api", "message": "ok"}]}),
                ],
            ),
        ):
            await tech_debt_patrol.run_engineering_retrospective()
        assert task_svc.create_task.await_count == 3

