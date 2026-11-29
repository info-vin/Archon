import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agents.execution_engine import DEFAULT_SENSITIVE_TOOLS, AgentExecutionEngine


@pytest.mark.asyncio
async def test_execution_engine_normal_and_sensitive_steps():
    ckpt_mgr = MagicMock()
    ckpt_mgr.save_checkpoint = AsyncMock(return_value="ckpt-1")
    ckpt_mgr.load_latest_checkpoint = AsyncMock()

    appr_mgr = MagicMock()
    appr_mgr.create_approval_request = AsyncMock(return_value="appr-1")

    engine = AgentExecutionEngine(checkpoint_mgr=ckpt_mgr, approval_mgr=appr_mgr)

    # 1. Normal step -> RUNNING
    with patch.object(engine, "_get_sensitive_tools", return_value=DEFAULT_SENSITIVE_TOOLS):
        res_ok = await engine.execute_step(
            conversation_id="conv-1",
            step_index=1,
            agent_role="dev",
            state_snapshot={"step": 1},
            tool_name="read_file",
            tool_args={"path": "a.py"},
        )
    assert res_ok.status == "RUNNING"
    assert res_ok.checkpoint_id == "ckpt-1"
    appr_mgr.create_approval_request.assert_not_awaited()

    # 2. Sensitive tool -> SUSPENDED_WAITING_FOR_APPROVAL
    with patch.object(engine, "_get_sensitive_tools", return_value=DEFAULT_SENSITIVE_TOOLS):
        res_hitl = await engine.execute_step(
            conversation_id="conv-1",
            step_index=2,
            agent_role="dev",
            state_snapshot={"step": 2},
            tool_name="execute_shell_command",
            tool_args={"cmd": "rm -rf /tmp/x"},
        )
    assert res_hitl.status == "SUSPENDED_WAITING_FOR_APPROVAL"
    assert res_hitl.approval_id == "appr-1"
    appr_mgr.create_approval_request.assert_awaited_once()


@pytest.mark.asyncio
async def test_execution_engine_resume_and_settings_ssot():
    ckpt_mgr = MagicMock()
    appr_mgr = MagicMock()
    engine = AgentExecutionEngine(checkpoint_mgr=ckpt_mgr, approval_mgr=appr_mgr)

    # Custom sensitive tools from SettingsService
    fake_settings = MagicMock()
    fake_settings.get_setting.return_value = json.dumps(["custom_danger_tool"])
    with patch("src.server.services.settings_service.SettingsService", return_value=fake_settings):
        assert engine._get_sensitive_tools() == {"custom_danger_tool"}

    # Missing checkpoint -> ValueError
    ckpt_mgr.load_latest_checkpoint = AsyncMock(return_value=None)
    with pytest.raises(ValueError, match="No checkpoint found"):
        await engine.resume_execution("missing-conv")

    # Pending approval -> PENDING_APPROVAL
    ckpt_mgr.load_latest_checkpoint = AsyncMock(
        return_value=SimpleNamespace(status="PENDING_APPROVAL", step_index=2, state_snapshot={})
    )
    pending_res = await engine.resume_execution("conv-1")
    assert pending_res.status == "PENDING_APPROVAL"

    # Approved / running -> RESUMED
    ckpt_mgr.load_latest_checkpoint = AsyncMock(
        return_value=SimpleNamespace(
            status="RUNNING", step_index=3, agent_role="dev", state_snapshot={"ok": True}
        )
    )
    resumed = await engine.resume_execution("conv-1")
    assert resumed.status == "RESUMED"
    assert resumed.state_snapshot == {"ok": True}
