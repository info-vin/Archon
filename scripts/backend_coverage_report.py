"""Print backend line and branch coverage for the six type-health partitions.

Reads a coverage.py JSON report (``pytest --cov=src --cov-branch --cov-report=json``).
Partition ids come from ``backend_type_health.partition_for``. This script only
prints. It does not apply a fail-under threshold.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _load_partitions():
    """Import partition_for from the type-health script. That function is the only partition rule."""
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from backend_type_health import PARTITIONS, partition_for

    return PARTITIONS, partition_for


PARTITIONS, partition_for = _load_partitions()


class CoverageReportError(RuntimeError):
    """The coverage JSON is missing or does not add up."""


def normalize_coverage_path(raw_path: str) -> str:
    """Return a python-root relative path (``src/...``) for ``partition_for``."""
    rel = raw_path.replace("\\", "/")
    marker = "/src/"
    if marker in rel:
        return "src/" + rel.split(marker, 1)[1]
    if rel.startswith("./"):
        rel = rel[2:]
    return rel


def _percent(covered: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(100.0 * covered / total, 2)


def _file_counts(payload: dict[str, object]) -> tuple[int, int, int, int]:
    summary = payload.get("summary")
    if isinstance(summary, dict):
        statements = int(summary.get("num_statements", 0))
        covered_lines = int(summary.get("covered_lines", 0))
        branches = int(summary.get("num_branches", 0))
        covered_branches = int(summary.get("covered_branches", 0))
        return statements, covered_lines, branches, covered_branches
    executed = payload.get("executed_lines")
    missing = payload.get("missing_lines")
    if isinstance(executed, list) and isinstance(missing, list):
        return len(executed) + len(missing), len(executed), 0, 0
    raise CoverageReportError("coverage file entry is missing summary and line lists")


def build_coverage_report(data: dict[str, object]) -> dict[str, object]:
    files = data.get("files")
    if not isinstance(files, dict):
        raise CoverageReportError("coverage JSON is missing the files object")

    buckets: dict[str, dict[str, int]] = {
        partition_id: {
            "files": 0,
            "statements": 0,
            "covered_lines": 0,
            "branches": 0,
            "covered_branches": 0,
        }
        for partition_id, _name, _prefix in PARTITIONS
    }
    for raw_path, payload in files.items():
        if not isinstance(payload, dict):
            raise CoverageReportError(f"coverage entry for {raw_path} is not an object")
        rel = normalize_coverage_path(str(raw_path))
        partition_id = partition_for(rel)
        statements, covered_lines, branches, covered_branches = _file_counts(payload)
        bucket = buckets[partition_id]
        bucket["files"] += 1
        bucket["statements"] += statements
        bucket["covered_lines"] += covered_lines
        bucket["branches"] += branches
        bucket["covered_branches"] += covered_branches

    partitions: list[dict[str, object]] = []
    for partition_id, name, _prefix in PARTITIONS:
        info = buckets[partition_id]
        partitions.append(
            {
                "id": partition_id,
                "name": name,
                "files": info["files"],
                "line_covered": info["covered_lines"],
                "line_statements": info["statements"],
                "line_percent": _percent(info["covered_lines"], info["statements"]),
                "branch_covered": info["covered_branches"],
                "branch_total": info["branches"],
                "branch_percent": _percent(info["covered_branches"], info["branches"]),
            }
        )

    files_measured = sum(int(item["files"]) for item in partitions)
    line_covered = sum(int(item["line_covered"]) for item in partitions)
    line_statements = sum(int(item["line_statements"]) for item in partitions)
    branch_covered = sum(int(item["branch_covered"]) for item in partitions)
    branch_total = sum(int(item["branch_total"]) for item in partitions)
    if files_measured != len(files):
        raise CoverageReportError(
            f"partition file counts {files_measured} do not match {len(files)} coverage files"
        )

    totals = data.get("totals")
    if isinstance(totals, dict):
        reported_statements = totals.get("num_statements")
        reported_branches = totals.get("num_branches")
        if isinstance(reported_statements, int) and reported_statements != line_statements:
            raise CoverageReportError(
                f"partition statements {line_statements} do not match coverage totals {reported_statements}"
            )
        if isinstance(reported_branches, int) and reported_branches != branch_total:
            raise CoverageReportError(
                f"partition branches {branch_total} do not match coverage totals {reported_branches}"
            )

    return {
        "files_measured": files_measured,
        "line_covered": line_covered,
        "line_statements": line_statements,
        "line_percent": _percent(line_covered, line_statements),
        "branch_covered": branch_covered,
        "branch_total": branch_total,
        "branch_percent": _percent(branch_covered, branch_total),
        "partitions": partitions,
    }


def render_coverage_report(report: dict[str, object]) -> str:
    lines = [
        "### Backend coverage (`pytest --cov=src --cov-branch`)",
        "",
        (
            f"行覆蓋：{report['line_percent']}% "
            f"({report['line_covered']}/{report['line_statements']})"
        ),
        (
            f"分支覆蓋：{report['branch_percent']}% "
            f"({report['branch_covered']}/{report['branch_total']})"
        ),
        f"測量檔數：{report['files_measured']}",
        "",
        "| 分區 | 檔數 | 行覆蓋 | 行數 | 分支覆蓋 | 分支數 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    partitions = report["partitions"]
    if not isinstance(partitions, list):
        raise CoverageReportError("report partitions must be a list")
    for item in partitions:
        if not isinstance(item, dict):
            raise CoverageReportError("report partition must be an object")
        lines.append(
            f"| {item['name']} | {item['files']} | {item['line_percent']}% | "
            f"{item['line_covered']}/{item['line_statements']} | {item['branch_percent']}% | "
            f"{item['branch_covered']}/{item['branch_total']} |"
        )
    lines.append(
        f"| 合計 | {report['files_measured']} | {report['line_percent']}% | "
        f"{report['line_covered']}/{report['line_statements']} | {report['branch_percent']}% | "
        f"{report['branch_covered']}/{report['branch_total']} |"
    )
    lines.append("")
    lines.append("顯示用，未設定 fail-under。")
    return "\n".join(lines)


def load_coverage_json(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise CoverageReportError(f"coverage JSON is missing: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CoverageReportError(f"coverage JSON is invalid: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CoverageReportError(f"coverage JSON must be an object: {path}")
    return data


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--coverage-json":
        json_path = Path(args[1])
    elif len(args) == 1 and not args[0].startswith("-"):
        json_path = Path(args[0])
    elif not args:
        json_path = Path("coverage.json")
    else:
        raise CoverageReportError("usage: backend_coverage_report.py [--coverage-json] coverage.json")
    report = build_coverage_report(load_coverage_json(json_path))
    sys.stdout.write(render_coverage_report(report) + "\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CoverageReportError as exc:
        print(f"backend_coverage_report failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
