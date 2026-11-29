"""Patrol parsing for mypy --disallow-untyped-defs counts. Does not run mypy."""

import importlib.util
from pathlib import Path
from subprocess import CompletedProcess
from types import ModuleType

import pytest

from src.server.services.scheduler.jobs.architecture_patrol import (
    build_architecture_audit_text,
    format_type_health_headline,
    judge_error_delta,
    parse_type_health_output,
)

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


def test_patrol_parses_output_for_unchanged_and_increased_counts():
    module = _load_health()
    errors = {"src/server/services/c.py": 2, "src/mcp_server/a.py": 1}
    unchanged = module.assemble_report(_sample_files(), errors, _baseline(module, 3, mcp=1, services=2))
    unchanged_text = module.render_full_output(unchanged)
    parsed = parse_type_health_output(unchanged_text)
    assert parsed["total"]["errors"] == 3
    assert sum(item["errors"] for item in parsed["partitions"]) == parsed["total"]["errors"]
    assert judge_error_delta(parsed["total"]["errors"], parsed["total"]["baseline_errors"]) == "unchanged"
    unchanged_headline = format_type_health_headline(parsed)
    assert "持平" in unchanged_headline
    assert "健康度" not in unchanged_headline
    assert "%" not in unchanged_headline
    assert "clean_file_rate" not in unchanged_text

    increased = module.assemble_report(_sample_files(), errors, _baseline(module, 1, mcp=1))
    increased_text = module.render_full_output(increased)
    task_text, verdict = build_architecture_audit_text(increased_text)
    assert verdict == {"status": "increased", "errors": 3, "baseline_errors": 1}
    assert "增加 2" in task_text
    assert "健康度" not in task_text
    assert "%" not in format_type_health_headline(parse_type_health_output(increased_text))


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
