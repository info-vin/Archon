"""The coverage printer reuses partition_for and does not enforce a threshold."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "backend_coverage_report.py"
WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "dev-twins-pr-checks.yml"


def _load():
    spec = importlib.util.spec_from_file_location("backend_coverage_report_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entry(statements: int, covered: int, branches: int = 0, covered_branches: int = 0) -> dict[str, object]:
    return {
        "summary": {
            "num_statements": statements,
            "covered_lines": covered,
            "num_branches": branches,
            "covered_branches": covered_branches,
        }
    }


def test_partitions_sum_to_the_total_and_low_coverage_still_prints() -> None:
    module = _load()
    data = {
        "files": {
            "/work/python/src/mcp_server/a.py": _entry(10, 1, 4, 1),
            "src/agents/b.py": _entry(10, 2, 4, 1),
            "src/server/services/c.py": _entry(10, 3, 4, 1),
            "src/server/api_routes/d.py": _entry(10, 4, 4, 1),
            "src/server/main.py": _entry(10, 5, 4, 1),
            "src/check_vercel.py": _entry(10, 6, 0, 0),
        },
        "totals": {"num_statements": 60, "num_branches": 20},
    }
    report = module.build_coverage_report(data)
    assert report["files_measured"] == 6
    assert report["line_covered"] == 21
    assert report["line_statements"] == 60
    assert report["branch_covered"] == 5
    assert report["branch_total"] == 20
    names = [item["name"] for item in report["partitions"]]
    assert names == ["MCP", "Agents", "Services", "API Routes", "其他 server/*", "其他 src"]
    rendered = module.render_coverage_report(report)
    assert "fail-under" in rendered
    assert "未設定 fail-under" in rendered
    assert module.main is not None
    assert module.partition_for("src/server/services/c.py") == "services"


def test_lines_without_a_summary_are_counted_and_a_mismatch_is_rejected(tmp_path: Path) -> None:
    module = _load()
    counted = module.build_coverage_report(
        {"files": {"src/check_vercel.py": {"executed_lines": [1, 2], "missing_lines": [3]}}}
    )
    assert counted["line_covered"] == 2
    assert counted["line_statements"] == 3

    with pytest.raises(module.CoverageReportError, match="do not match coverage totals"):
        module.build_coverage_report(
            {
                "files": {"src/check_vercel.py": _entry(3, 1)},
                "totals": {"num_statements": 9, "num_branches": 0},
            }
        )

    missing = tmp_path / "missing.json"
    with pytest.raises(module.CoverageReportError, match="missing"):
        module.load_coverage_json(missing)
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(module.CoverageReportError, match="invalid"):
        module.load_coverage_json(broken)


def test_cli_prints_low_coverage_and_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _load()
    path = tmp_path / "coverage.json"
    path.write_text(
        json.dumps({"files": {"src/check_vercel.py": _entry(100, 1)}, "totals": {"num_statements": 100, "num_branches": 0}}),
        encoding="utf-8",
    )
    assert module.main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "1.0%" in output or "1.00%" in output
    assert "1/100" in output

    with pytest.raises(module.CoverageReportError, match="usage"):
        module.main(["--nope"])


def test_workflow_enables_branch_coverage_without_a_threshold() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "--cov=src" in text
    assert "--cov-branch" in text
    assert "backend_coverage_report.py" in text
    assert "fail-under" not in text
    assert "fail_under" not in text
