"""Patrol parsing for mypy --disallow-untyped-defs counts. Does not run mypy."""

import importlib.util
import json
import tomllib
from pathlib import Path
from subprocess import CompletedProcess
from types import ModuleType

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[4] / "scripts" / "backend_type_health.py"


def _load_health() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backend_type_health_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample_files() -> list[tuple[str, int]]:
    return [
        ("src/mcp_server/a.py", 3),
        ("src/agents/b.py", 4),
        ("src/server/services/c.py", 5),
        ("src/server/api_routes/d.py", 6),
        ("src/server/main.py", 7),
        ("src/check_vercel.py", 1),
    ]


def _baseline(module: ModuleType, total: int, **overrides: int) -> dict[str, object]:
    partitions = {partition_id: 0 for partition_id, _name, _prefix in module.PARTITIONS}
    partitions.update(overrides)
    return {"total_errors": total, "partitions": partitions}


def test_parse_mypy_stdout_counts_errors_and_ignores_notes():
    module = _load_health()
    stdout = "\n".join(
        [
            "src/mcp_server/a.py:1: error: Function is missing a return type annotation  [no-untyped-def]",
            'src/mcp_server/a.py:1: note: Use "-> None" if function does not return a value',
            "src/server/services/c.py:4: error: Function is missing a type annotation  [no-untyped-def]",
            "Found 2 errors in 2 files (checked 6 source files)",
        ]
    )
    counts, summary = module.parse_mypy_stdout(stdout, Path("/work/python"))
    assert summary == 2
    assert counts == {"src/mcp_server/a.py": 1, "src/server/services/c.py": 1}


def test_partitions_are_mutually_exclusive():
    module = _load_health()
    paths = [rel for rel, _lines in _sample_files()]
    assigned = [module.partition_for(path) for path in paths]
    assert assigned == ["mcp", "agents", "services", "api_routes", "other_server", "other_src"]
    assert len(assigned) == len(set(paths))


def test_real_src_tree_assigns_every_file_once():
    module = _load_health()
    python_root = module.find_python_root()
    rows = module.iter_python_files(python_root / "src")
    rels = [rel for rel, _lines in rows]
    assert rels
    assert len(rels) == len(set(rels))
    partition_ids = {partition_id for partition_id, _name, _prefix in module.PARTITIONS}
    assert {module.partition_for(rel) for rel in rels} <= partition_ids


def test_mypy_crash_does_not_report_zero(monkeypatch: pytest.MonkeyPatch):
    module = _load_health()

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 2, stdout="", stderr="mypy: internal error")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    with pytest.raises(module.MypyInvocationError, match="exit code 2"):
        module.collect_type_health()


def test_missing_mypy_does_not_report_zero(monkeypatch: pytest.MonkeyPatch):
    module = _load_health()

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 1, stdout="", stderr="No module named mypy")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    with pytest.raises(module.MypyInvocationError, match="mypy is not installed"):
        module.collect_type_health()


def test_summary_mismatch_does_not_report_parsed_subset(monkeypatch: pytest.MonkeyPatch):
    module = _load_health()
    stdout = "\n".join(
        [
            "src/check_vercel.py:1: error: Function is missing a type annotation  [no-untyped-def]",
            "Found 2 errors in 1 file (checked 402 source files)",
        ]
    )

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 1, stdout=stdout, stderr="")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    with pytest.raises(module.MypyInvocationError, match="summary says 2"):
        module.collect_type_health()


def test_coverage_key_does_not_change_the_type_health_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    health = _load_health()
    data: dict[str, object] = {
        "schema_version": 1,
        "metric": "mypy_disallow_untyped_defs_errors",
        "command": "mypy src --disallow-untyped-defs",
        "source_commit": "87ad04e509f6e16f4b76c0d6b506d066a3e484e3",
        "measured_at": "2026-11-29",
        "generated_by": "uv run python ../scripts/backend_type_health.py",
        "total_errors": 85,
        "partitions": {
            "mcp": 1,
            "agents": 17,
            "services": 17,
            "api_routes": 10,
            "other_server": 39,
            "other_src": 1,
        },
    }
    data["coverage"] = {
        "backend": {
            "source_commit": "abc123",
            "measured_at": "2026-11-29",
            "generated_by": "uv run pytest --cov=src --cov-branch",
        },
        "enduser_ui_fe": {
            "source_commit": "abc123",
            "measured_at": "2026-11-29",
            "generated_by": "pnpm exec vitest run --coverage",
        },
    }
    baseline_path = tmp_path / "health_baseline.json"
    baseline_path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(health, "BASELINE_PATH", baseline_path)
    loaded = health.load_production_baseline()
    assert loaded["total_errors"] == 85
    assert loaded["coverage"]["backend"]["source_commit"] == "abc123"
    text, verdict = health.describe_production_baseline(loaded)
    assert verdict["status"] == "baseline"
    assert verdict["errors"] == 85
    assert "沒有執行 mypy" in text
    assert "87ad04e509f6e16f4b76c0d6b506d066a3e484e3" in text
    assert "abc123" not in text


def test_gate_fails_on_increase_and_warns_on_decrease():
    module = _load_health()
    increased = module.assemble_report(
        _sample_files(),
        {"src/mcp_server/a.py": 2},
        _baseline(module, 1, mcp=1),
    )
    code, messages = module.gate_messages(increased)
    assert code == 1
    assert "increased" in messages[0]

    decreased = module.assemble_report(_sample_files(), {}, _baseline(module, 1, mcp=1))
    code, messages = module.gate_messages(decreased)
    assert code == 0
    assert messages[0].startswith("::warning::")


def _one_mypy_error_stdout() -> str:
    return "\n".join(
        [
            "src/mcp_server/a.py:1: error: Function is missing a return type annotation  [no-untyped-def]",
            "Found 1 error in 1 file (checked 403 source files)",
        ]
    )


def test_uv_fallback_uses_pr_check_groups(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    module = _load_health()
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        calls.append(list(cmd))
        if "-m" in cmd:
            return CompletedProcess(cmd, 1, stdout="", stderr="No module named mypy")
        return CompletedProcess(cmd, 1, stdout=_one_mypy_error_stdout(), stderr="")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    counts, incomplete = module.run_mypy(tmp_path)
    assert incomplete is False
    assert counts == {"src/mcp_server/a.py": 1}
    fallback = calls[-1]
    assert fallback[:4] == ["/usr/bin/uv", "run", "--directory", str(tmp_path)]
    assert "--frozen" in fallback
    groups = [fallback[index + 1] for index, arg in enumerate(fallback) if arg == "--group"]
    assert groups == ["dev", "mcp", "agents", "server"]
    assert fallback[fallback.index("mypy") + 1] == "src"


def test_direct_mypy_skips_uv_when_groups_are_present(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    module = _load_health()
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        calls.append(list(cmd))
        if "-c" in cmd:
            return CompletedProcess(cmd, 0, stdout="", stderr="")
        return CompletedProcess(cmd, 0, stdout="Success: no issues found in 403 source files", stderr="")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "which", lambda _name: "/usr/bin/uv")
    counts, incomplete = module.run_mypy(tmp_path)
    assert counts == {}
    assert incomplete is False
    assert len(calls) == 2
    assert all(cmd[0] != "/usr/bin/uv" for cmd in calls)


def test_incomplete_groups_without_uv_warns_when_count_differs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    module = _load_health()

    def fake_run(cmd: list[str], **_kwargs: object) -> CompletedProcess[str]:
        if "-c" in cmd:
            return CompletedProcess(cmd, 1, stdout="", stderr="ModuleNotFoundError: No module named 'fastapi'")
        return CompletedProcess(cmd, 1, stdout=_one_mypy_error_stdout(), stderr="")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    report = module.collect_type_health()
    total = report["total"]
    assert isinstance(total, dict)
    assert total["errors"] == 1
    assert total["status"] == ("increased" if total["baseline_errors"] == 0 else "decreased")
    assert "make phase-audit" in capsys.readouterr().err


def test_pr_check_groups_match_workflow_and_makefile():
    repo = Path(__file__).resolve().parents[4]
    module = _load_health()
    flags = " ".join(f"--group {name}" for name in module.PR_CHECK_GROUPS)
    workflow = (repo / ".github/workflows/dev-twins-pr-checks.yml").read_text(encoding="utf-8")
    weekly = (repo / ".github/workflows/weekly-tech-debt-audit.yml").read_text(encoding="utf-8")
    makefile = (repo / "Makefile").read_text(encoding="utf-8")
    assert f"uv sync --frozen {flags}" in workflow
    assert f"UV_BACKEND_GROUPS := {flags}" in makefile
    assert "--frozen $(UV_BACKEND_GROUPS)" in makefile
    assert "make phase-audit" in weekly
    assert "uv run --with requests python scripts/phase_audit.py" not in weekly
    pyproject = tomllib.loads((repo / "python" / "pyproject.toml").read_text(encoding="utf-8"))
    assert all("fastapi" not in item for item in pyproject["project"]["dependencies"])
    assert all("fastapi" not in item for item in pyproject["dependency-groups"]["dev"])
    for group in ("server", "mcp", "agents"):
        assert any(item.startswith("fastapi") for item in pyproject["dependency-groups"][group])
