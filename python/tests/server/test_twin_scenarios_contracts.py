"""Auto-discovered contract checks for all Twin Scout YAML scenarios (zero write execution)."""

import importlib
import inspect
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENARIOS_DIR = REPO_ROOT / "scripts" / "twin_scenarios"
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "python"))

from scripts import twin_scout as scout  # noqa: E402


def _discover_yaml_scenarios() -> list[Path]:
    paths = sorted(SCENARIOS_DIR.rglob("*.yaml"))
    assert paths, f"No scenario YAML files found under {SCENARIOS_DIR}"
    return paths


@pytest.mark.parametrize("yaml_path", _discover_yaml_scenarios(), ids=lambda p: str(p.relative_to(SCENARIOS_DIR)))
def test_yaml_scenario_schema_and_hook_contracts(yaml_path: Path) -> None:
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{yaml_path} must be a YAML mapping"
    for field in ("name", "mode", "steps"):
        assert field in data, f"{yaml_path} missing required field '{field}'"

    hooks = data.get("hooks") or {}
    for hook in hooks.get("before_auth") or []:
        if hook.get("type") != "python_function":
            continue
        mod_name = hook["module"]
        fn_name = hook["function"]
        mod = importlib.import_module(mod_name)
        func: object = mod
        for part in str(fn_name).split("."):
            func = getattr(func, part)
        assert callable(func), f"{mod_name}.{fn_name} must be callable"
        kwargs = hook.get("args") or {}
        inspect.signature(func).bind(**kwargs)


@pytest.mark.asyncio
async def test_write_scenario_blocks_before_initialize_services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = tmp_path / "write_guard.yaml"
    scenario.write_text(
        "name: Write Guard Test\n"
        "mode: scenario\n"
        "hooks:\n"
        "  before_auth:\n"
        "    - type: python_function\n"
        "      module: fake_hook_mod\n"
        "      function: seed\n"
        "steps: []\n",
        encoding="utf-8",
    )
    init_spy = AsyncMock(return_value=True)
    log_spy = AsyncMock()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPABASE_URL", "https://prod.supabase.co")
    monkeypatch.delenv("SUPABASE_DB_SESSION_URL", raising=False)
    monkeypatch.setattr(scout, "initialize_services", init_spy)
    monkeypatch.setattr(scout, "log_twin_diagnosis", log_spy)
    monkeypatch.setattr(sys, "argv", ["scout", "--scenario", str(scenario)])

    with pytest.raises(SystemExit) as exc:
        await scout.run_scout_session()

    assert exc.value.code == 1
    init_spy.assert_not_awaited()
    log_spy.assert_not_awaited()
    reports = list(tmp_path.glob(".twin/diagnostics/report_scenario_*.md"))
    assert len(reports) == 1
    assert "stage=isolation_guard" in reports[0].read_text(encoding="utf-8")


def test_marketing_chat_scenario_binds_task_id_and_drops_global_bubble_selectors() -> None:
    path = SCENARIOS_DIR / "02_stateful_daily" / "marketing_chat.yaml"
    raw = path.read_text(encoding="utf-8")
    assert "chat-bubble-agent" not in raw
    assert "chat-bubble-supervisor" not in raw
    data = yaml.safe_load(raw)
    steps = data.get("steps", [])
    actions = [step.get("action") for step in steps]
    assert "assert_multi_agent_chat" in actions
    assert any(step.get("capture_task_id") is True for step in steps)

    scout_src = (REPO_ROOT / "scripts" / "twin_scout.py").read_text(encoding="utf-8")
    assert 'sb.table("tasks")' not in scout_src
    assert 'sb.table("archon_tasks")' in scout_src
    assert 'db_row.get("agent_output")' not in scout_src
