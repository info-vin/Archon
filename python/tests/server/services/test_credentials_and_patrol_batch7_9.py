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
            ],
        ) as exec_mock:
            await cleanup_patrol.cleanup_system_probes()
        assert exec_mock.call_count == 9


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
                # Reclaim zombie tasks
                (True, {"data": [{"id": "z1", "title": "Stuck Task"}]}),
                (True, {"data": []}),  # insert archon_logs
                # Recurring tasks query
                (True, {"data": []}),
            ],
        ):
            await task_dispatcher.run_task_dispatcher()

        assert tg_mock.send_message.await_count >= 1
