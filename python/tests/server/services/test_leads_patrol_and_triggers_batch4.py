import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.admin_api import router as admin_router
from src.server.api_routes.internal_api import is_internal_request
from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.dependencies import get_current_user
from src.server.models.auth_models import UserProfileDTO
from src.server.services.scheduler.jobs import leads_patrol
from src.server.services.scheduler_service import SchedulerService


class TestLeadsPatrol:
    async def test_run_auto_fetch_leads_success_and_sanitized_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        events: list[tuple[tuple[object, ...], dict[str, object]]] = []
        monkeypatch.setattr(leads_patrol, "log_patrol_event", lambda *a, **kw: events.append((a, kw)))

        mock_jb = MagicMock()
        mock_jb.auto_fetch_daily_leads = AsyncMock(return_value=7)
        monkeypatch.setattr("src.server.services.job_board_service.JobBoardService", lambda: mock_jb)

        await leads_patrol.run_auto_fetch_leads()
        assert events[-1][0][1] == "completed"
        assert events[-1][1]["details"] == {"new_leads_count": 7}

        # Error path must NOT leak raw exception text into logs or patrol events
        mock_jb.auto_fetch_daily_leads = AsyncMock(side_effect=RuntimeError("SECRET_TOKEN_LEAK"))
        with caplog.at_level(logging.ERROR):
            await leads_patrol.run_auto_fetch_leads()
        assert "SECRET_TOKEN_LEAK" not in caplog.text
        assert events[-1][0][1] == "error"
        assert "SECRET_TOKEN_LEAK" not in str(events[-1])
        assert events[-1][1]["details"] == {"error_type": "RuntimeError"}

    async def test_run_prune_stale_leads_paths(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        events: list[tuple[tuple[object, ...], dict[str, object]]] = []
        monkeypatch.setattr(leads_patrol, "log_patrol_event", lambda *a, **kw: events.append((a, kw)))

        with patch("src.server.services.enrichment_service.EnrichmentService.prune_stale_leads", AsyncMock(return_value=3)):
            await leads_patrol.run_prune_stale_leads()
        assert events[-1][0][1] == "completed"
        assert events[-1][1]["details"] == {"pruned_count": 3}

        with patch("src.server.services.enrichment_service.EnrichmentService.prune_stale_leads", AsyncMock(return_value=0)):
            await leads_patrol.run_prune_stale_leads()
        assert events[-1][0][1] == "completed"
        assert events[-1][1]["details"] == {"pruned_count": 0}

        with (
            patch(
                "src.server.services.enrichment_service.EnrichmentService.prune_stale_leads",
                AsyncMock(side_effect=ValueError("SENSITIVE_ERR")),
            ),
            caplog.at_level(logging.ERROR),
        ):
            await leads_patrol.run_prune_stale_leads()
        assert "SENSITIVE_ERR" not in caplog.text
        assert events[-1][1]["details"] == {"error_type": "ValueError"}

    async def test_build_lead_outreach_draft(self) -> None:
        mock_pitch = AsyncMock(return_value={"content": "[結論] 建議協助自動化整合"})
        with patch("src.server.services.marketing.sales_pitch.SalesPitchGenerator.generate_pitch", mock_pitch):
            draft = await leads_patrol.build_lead_outreach_draft(
                {"company_name": "Acme", "job_title": "AI Eng", "identified_need": "ERP sync"},
                supabase_client=MagicMock(),
            )
        assert "Acme" in draft
        assert "[結論]" in draft

        with patch(
            "src.server.services.marketing.sales_pitch.SalesPitchGenerator.generate_pitch",
            new=AsyncMock(return_value={"error_code": 401, "message": "missing"}),
        ):
            fallback_draft = await leads_patrol.build_lead_outreach_draft({}, supabase_client=MagicMock())
        assert "破冰信模板" not in fallback_draft
        assert "待補充具體業務痛點分析" in fallback_draft

    async def test_run_market_report_success_and_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        events: list[tuple[tuple[object, ...], dict[str, object]]] = []
        monkeypatch.setattr(leads_patrol, "log_patrol_event", lambda *a, **kw: events.append((a, kw)))
        monkeypatch.setattr(leads_patrol, "get_supabase_client", lambda: MagicMock())
        monkeypatch.setattr(leads_patrol, "run_lead_followup_reminders", AsyncMock(return_value=0))

        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)

        scheduler_mock = MagicMock()
        scheduler_mock._get_last_run = AsyncMock(return_value=None)
        monkeypatch.setattr("src.server.services.scheduler_service.scheduler_service", scheduler_mock)

        prompt_mock = MagicMock()
        prompt_mock.get_prompt.return_value = "Count={lead_count}\n{lead_summary}"
        monkeypatch.setattr("src.server.services.prompt_service.prompt_service", prompt_mock)

        monkeypatch.setattr("src.server.services.scheduler.utils.get_default_project_id", lambda *_a, **_kw: "proj-1")

        task_svc_mock = MagicMock()
        task_svc_mock.create_task = AsyncMock(return_value=(True, {"task": {"id": "t-1"}}))
        monkeypatch.setattr("src.server.services.projects.task_service.task_service", task_svc_mock)

        agent_svc_mock = MagicMock()
        agent_svc_mock.run_agent_task = AsyncMock()
        monkeypatch.setattr("src.server.services.agent_service.agent_service", agent_svc_mock)

        tg_svc_mock = MagicMock()
        tg_svc_mock.send_message = AsyncMock()
        monkeypatch.setattr("src.server.services.system.telegram_service.telegram_service", tg_svc_mock)

        tg_gw_mock = MagicMock()
        tg_gw_mock.send_lead_action_card = AsyncMock(return_value=True)
        monkeypatch.setattr("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway", tg_gw_mock)

        lead_rows = [
            {
                "id": "lead-1",
                "company_name": "Beta Corp",
                "job_title": "Data Eng",
                "identified_need": "Automate ETL",
                "enrichment_score": 88,
                "source_job_url": "https://104.com.tw/job/1",
            }
        ]
        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": []}),
        ):
            ok_empty = await leads_patrol.run_market_report()
        assert ok_empty is False
        assert events[-1][0][:2] == ("bob_market_report", "completed")
        assert events[-1][1]["details"] == {"leads_count": 0, "task_created": False}

        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": lead_rows}),
        ):
            ok = await leads_patrol.run_market_report()
        assert ok is True
        assert events[-1][0][:2] == ("bob_market_report", "completed")
        assert events[-1][1]["details"] == {
            "leads_count": 1,
            "candidate_leads_count": 1,
            "task_created": True,
            "task_id": "t-1",
        }
        assert task_svc_mock.create_task.await_count == 1
        assert task_svc_mock.create_task.await_args.kwargs["metadata"]["candidate_leads"][0]["lead_id"] == "lead-1"
        agent_svc_mock.run_agent_task.assert_not_awaited()

        from src.server.services.scheduler.jobs import sales_radar_patrol

        monkeypatch.setattr(sales_radar_patrol, "log_patrol_event", lambda *a, **kw: events.append((a, kw)))
        monkeypatch.setattr(sales_radar_patrol, "get_supabase_client", lambda: MagicMock())
        monkeypatch.setattr(sales_radar_patrol, "run_lead_followup_reminders", AsyncMock(return_value=0))
        monkeypatch.setattr(sales_radar_patrol, "get_default_project_id", lambda *_a, **_kw: "proj-1")
        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": []}),
        ):
            ok_radar_empty = await sales_radar_patrol.run_alice_sales_radar()
        assert ok_radar_empty is False
        assert events[-1][0][:2] == ("alice_sales_radar", "completed")
        assert events[-1][1]["details"] == {"leads_count": 0}
        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": lead_rows}),
        ):
            ok_radar = await sales_radar_patrol.run_alice_sales_radar()
        assert ok_radar is True
        assert task_svc_mock.create_task.await_count == 2
        tg_svc_mock.send_message.assert_awaited_once()
        tg_gw_mock.send_lead_action_card.assert_awaited_once()

        # Error path does not leak raw exception string
        with (
            patch(
                "src.server.repositories.base_repository.BaseRepository.execute_query",
                side_effect=RuntimeError("RAW_SQL_LEAK"),
            ),
            caplog.at_level(logging.ERROR),
        ):
            ok_err = await leads_patrol.run_market_report()
        assert ok_err is False
        assert "RAW_SQL_LEAK" not in caplog.text
        assert events[-1][1]["details"] == {"error_type": "RuntimeError"}

    async def test_check_and_resume_dag_and_followup_reminders(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tz = ZoneInfo("Asia/Taipei")
        today_dt = datetime.now(tz)
        settings_inst = MagicMock()
        settings_inst.get_all_settings.return_value = {"system_timezone": "Asia/Taipei"}
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)

        sched = MagicMock()
        sched._get_last_run = AsyncMock(side_effect=[today_dt, today_dt, None])
        await leads_patrol.check_and_resume_dag(sched)
        sched._trigger_stateful_daily_event.assert_called_once()

        tg_gw = MagicMock()
        tg_gw.send_lead_action_card = AsyncMock(return_value=True)
        monkeypatch.setattr("src.server.services.system.telegram_bot_gateway.telegram_bot_gateway", tg_gw)
        with patch(
            "src.server.repositories.base_repository.BaseRepository.execute_query",
            return_value=(True, {"data": [{"id": "l1"}]}),
        ):
            sent = await leads_patrol.run_lead_followup_reminders(supabase_client=MagicMock())
        assert sent == 1


class TestSchedulerServiceAlicePaths:
    async def test_should_run_scheduled_job_skips_alice_in_cloud(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = SchedulerService()
        monkeypatch.setattr("src.server.config.config.get_config", lambda: SimpleNamespace(space_id="hf-space-1", archon_env="prod"))
        should_run, reason = await svc._should_run_scheduled_job("alice_auto_fetch")
        assert should_run is False
        assert "cloud" in reason.lower()

    async def test_last_run_roundtrip_and_daily_guard(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = SchedulerService()
        store: dict[str, str] = {}
        settings_inst = MagicMock()
        settings_inst.set_setting.side_effect = lambda k, v: store.__setitem__(k, v)
        settings_inst.get_setting.side_effect = lambda k: store.get(k)
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda _sb=None: settings_inst)
        monkeypatch.setattr("src.server.config.config.get_config", lambda: SimpleNamespace(archon_env="test"))

        await svc._update_last_run("alice_auto_fetch")
        dt = await svc._get_last_run("alice_auto_fetch")
        assert dt is not None

        ok, msg = await svc._should_run_daily("alice_auto_fetch")
        assert ok is False
        assert "Already run today" in msg


class TestInternalAndAdminApiRoutes:
    def _internal_client(self) -> TestClient:
        app = FastAPI()
        app.include_router(internal_router)
        return TestClient(app)

    def _admin_client(self, monkeypatch: pytest.MonkeyPatch, role: str = "admin") -> TestClient:
        app = FastAPI()
        app.include_router(admin_router)
        user = UserProfileDTO(id="u1", email="admin@x.com", role=role, department="sales")
        app.dependency_overrides[get_current_user] = lambda: user
        monkeypatch.setattr("src.server.auth.dependencies.get_current_user", lambda: user)
        return TestClient(app)

    def test_is_internal_request_variants(self, monkeypatch: pytest.MonkeyPatch) -> None:
        settings_inst = MagicMock()
        settings_inst.get_setting.return_value = "secret-key"
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)

        assert is_internal_request(SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})) is True  # type: ignore[arg-type]
        assert is_internal_request(SimpleNamespace(client=SimpleNamespace(host="172.17.0.2"), headers={})) is True  # type: ignore[arg-type]
        assert is_internal_request(SimpleNamespace(client=SimpleNamespace(host="8.8.8.8"), headers={"X-Internal-Key": "secret-key"})) is True  # type: ignore[arg-type]
        assert is_internal_request(SimpleNamespace(client=SimpleNamespace(host="8.8.8.8"), headers={})) is False  # type: ignore[arg-type]

    def test_internal_cron_and_credentials_endpoints(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._internal_client()
        settings_inst = MagicMock()
        settings_inst.get_setting.return_value = "cron-sec"
        monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda: settings_inst)
        monkeypatch.setattr("src.server.api_routes.internal_api.is_internal_request", lambda _req: True)

        sched_mock = MagicMock()
        sched_mock._run_auto_fetch_leads = AsyncMock()
        monkeypatch.setattr("src.server.services.scheduler_service.scheduler_service", sched_mock)

        res_single = client.post("/internal/cron/trigger?job_id=alice_auto_fetch")
        assert res_single.status_code == 200
        assert res_single.json() == {"status": "triggered", "jobs": 1, "job_id": "alice_auto_fetch"}

        res_bad = client.post("/internal/cron/trigger?job_id=no_such_job")
        assert res_bad.status_code == 400

        res_all = client.post("/internal/cron/trigger")
        assert res_all.status_code == 200
        assert res_all.json()["jobs"] >= 10

        with patch("src.server.services.credential_service.CredentialService.get_credential", AsyncMock(return_value="val")):
            assert client.get("/internal/credentials/mcp").status_code == 200

        monkeypatch.setattr("src.server.api_routes.internal_api.is_internal_request", lambda _req: False)
        assert client.post("/internal/cron/trigger").status_code == 403
        assert client.get("/internal/credentials/mcp").status_code == 403
        assert client.post(
            "/internal/stats/token-usage",
            json={"model": "m", "provider": "p", "input_tokens": 1, "output_tokens": 1},
        ).status_code == 403

    def test_admin_scheduler_and_management_routes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._admin_client(monkeypatch, role="admin")
        sched_mock = MagicMock()
        sched_mock._run_auto_fetch_leads = AsyncMock()
        monkeypatch.setattr("src.server.services.scheduler_service.scheduler_service", sched_mock)

        res_job = client.post("/api/admin/scheduler/job/alice_auto_fetch/run")
        assert res_job.status_code == 200
        assert res_job.json() == {"status": "triggered", "job_id": "alice_auto_fetch"}
        assert client.post("/api/admin/scheduler/job/unknown_job/run").status_code == 400

        assert client.get("/api/admin/david/read?path=../secret").status_code == 400

        admin_svc = MagicMock()
        admin_svc.get_all_users = AsyncMock(return_value=[{"id": "u1", "email": "a@x.com", "role": "admin"}])
        admin_svc.get_rbac_matrix = AsyncMock(return_value=[{"role": "admin", "permissions": ["task:create"], "description": None}])
        admin_svc.update_rbac_role = AsyncMock(return_value={"role": "sales", "permissions": ["task:create"], "description": "s"})
        admin_svc.list_crawler_targets = AsyncMock(return_value=[])
        admin_svc.create_crawler_target = AsyncMock(
            return_value={"id": "t1", "target_url": "https://104.com.tw", "max_depth": 3, "description": None, "department": "sales", "created_at": datetime.now(UTC).isoformat()}
        )
        admin_svc.delete_crawler_target = AsyncMock()
        admin_svc.get_admin_logs = AsyncMock(return_value=[{"id": "1", "message": "ok"}])
        monkeypatch.setattr("src.server.api_routes.admin_api.admin_service", admin_svc)

        assert client.get("/api/admin/users").status_code == 200
        assert client.get("/api/admin/rbac/matrix").status_code == 200
        assert client.post("/api/admin/rbac/role", json={"role": "sales", "permissions": ["task:create"]}).status_code == 200
        assert client.get("/api/admin/crawler-targets").status_code == 200
        assert client.post("/api/admin/crawler-targets", json={"target_url": "https://104.com.tw"}).status_code == 201
        assert client.delete("/api/admin/crawler-targets/t1").status_code == 200
        assert client.get("/api/admin/logs").status_code == 200
