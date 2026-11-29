"""
Backend type health for python/src.

The metric is the raw error count from `mypy src --disallow-untyped-defs`.
Counts are grouped into MCP, Agents, Services, API Routes, other server/*,
and any remaining src files. Partition error counts sum to mypy's total.

Human output is a markdown table. Machine output follows the marker line
`--- backend-type-health-json ---` and is one JSON object.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BASELINE_PATH = SCRIPT_DIR / "baselines" / "health_baseline.json"
JSON_MARKER = "--- backend-type-health-json ---"
MYPY_TIMEOUT_SECONDS = 300

PARTITIONS: tuple[tuple[str, str, str], ...] = (
    ("mcp", "MCP", "src/mcp_server/"),
    ("agents", "Agents", "src/agents/"),
    ("services", "Services", "src/server/services/"),
    ("api_routes", "API Routes", "src/server/api_routes/"),
    ("other_server", "其他 server/*", "src/server/"),
    ("other_src", "其他 src", ""),
)

ERROR_RE = re.compile(r"^(?P<path>.+?):(?P<line>\d+):(?:\d+:)? error: .+$")
SUMMARY_RE = re.compile(r"Found (?P<errors>\d+) errors? in \d+ files? \(checked \d+ source files?\)")
SUCCESS_RE = re.compile(r"Success: no issues found in \d+ source files?")


class MypyInvocationError(RuntimeError):
    """mypy is missing, crashed, or its output cannot be trusted."""


def judge_error_delta(current_errors: int, baseline_errors: int | None) -> str:
    if baseline_errors is None:
        return "no_baseline"
    if current_errors > baseline_errors:
        return "increased"
    if current_errors < baseline_errors:
        return "decreased"
    return "unchanged"


def partition_for(rel_path: str) -> str:
    """Return the single partition id for a path relative to the python root."""
    rel = rel_path.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    for partition_id, _name, prefix in PARTITIONS:
        if prefix and (rel.startswith(prefix) or f"{rel}/" == prefix):
            return partition_id
    return "other_src"


def find_python_root() -> Path:
    candidates = [Path.cwd(), Path.cwd() / "python", SCRIPT_DIR.parent / "python", Path("/app")]
    found: list[tuple[int, Path]] = []
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen or not (resolved / "src").is_dir():
            continue
        seen.add(resolved)
        score = 2 if (resolved / "pyproject.toml").is_file() else 1
        found.append((score, resolved))
    if not found:
        raise MypyInvocationError(
            "Could not find python/src. Run backend_type_health.py from the repo root or from python/."
        )
    found.sort(key=lambda item: item[0], reverse=True)
    return found[0][1]


def iter_python_files(src_root: Path) -> list[tuple[str, int]]:
    python_root = src_root.parent
    rows: list[tuple[str, int]] = []
    for path in sorted(src_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.resolve().relative_to(python_root.resolve()).as_posix()
        rows.append((rel, len(path.read_text(encoding="utf-8", errors="replace").splitlines())))
    return rows


def normalize_mypy_path(raw_path: str, python_root: Path) -> str:
    raw = raw_path.strip().replace("\\", "/")
    if raw.startswith("./"):
        raw = raw[2:]
    path = Path(raw)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(python_root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
    return raw


def parse_mypy_stdout(stdout: str, python_root: Path) -> tuple[dict[str, int], int | None]:
    counts: dict[str, int] = {}
    summary: int | None = None
    for line in stdout.splitlines():
        stripped = line.strip()
        error_match = ERROR_RE.match(stripped)
        if error_match:
            rel = normalize_mypy_path(error_match.group("path"), python_root)
            counts[rel] = counts.get(rel, 0) + 1
            continue
        summary_match = SUMMARY_RE.search(stripped)
        if summary_match:
            summary = int(summary_match.group("errors"))
            continue
        if SUCCESS_RE.search(stripped):
            summary = 0
    return counts, summary


def _mypy_args() -> list[str]:
    return [
        "src",
        "--disallow-untyped-defs",
        "--no-color-output",
        "--no-pretty",
        "--hide-error-context",
        "--show-error-codes",
    ]


def _is_module_missing(completed: subprocess.CompletedProcess[str]) -> bool:
    blob = f"{completed.stderr or ''}\n{completed.stdout or ''}"
    return "No module named mypy" in blob


def _run_command(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=MYPY_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise MypyInvocationError(f"Could not execute {cmd[0]}: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MypyInvocationError(f"mypy timed out after {MYPY_TIMEOUT_SECONDS}s") from exc


def _validated_error_counts(
    completed: subprocess.CompletedProcess[str], python_root: Path
) -> dict[str, int]:
    if _is_module_missing(completed):
        detail = (completed.stderr or completed.stdout or "").strip()
        raise MypyInvocationError(f"mypy is not installed for this interpreter: {detail}")
    counts, summary = parse_mypy_stdout(completed.stdout or "", python_root)
    parsed_total = sum(counts.values())
    if completed.returncode == 0:
        if summary != 0 or parsed_total != 0:
            raise MypyInvocationError(
                "mypy exited 0 but the output was not a clean success "
                f"(summary={summary}, parsed_errors={parsed_total})."
            )
        return counts
    if completed.returncode == 1:
        if summary is None:
            raise MypyInvocationError("mypy exited 1 without a 'Found N errors' summary.")
        if summary != parsed_total or parsed_total == 0:
            raise MypyInvocationError(
                f"mypy summary says {summary} errors but {parsed_total} 'file:line: error:' lines were parsed."
            )
        return counts
    detail = (completed.stderr or completed.stdout or "").strip()
    raise MypyInvocationError(f"mypy failed with exit code {completed.returncode}: {detail[:800]}")


def run_mypy(python_root: Path) -> dict[str, int]:
    completed = _run_command([sys.executable, "-m", "mypy", *_mypy_args()], python_root)
    if _is_module_missing(completed):
        uv_bin = shutil.which("uv")
        if uv_bin is None:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise MypyInvocationError(
                "mypy is not installed in this interpreter and uv is not on PATH. " + detail
            )
        completed = _run_command([uv_bin, "run", "--directory", str(python_root), "mypy", *_mypy_args()], python_root)
    return _validated_error_counts(completed, python_root)


def load_baseline() -> dict[str, object] | None:
    if not BASELINE_PATH.exists():
        return None
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MypyInvocationError(f"Baseline JSON is invalid: {BASELINE_PATH}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("total_errors"), int):
        raise MypyInvocationError(f"Baseline JSON must contain integer total_errors: {BASELINE_PATH}")
    partitions = data.get("partitions")
    if not isinstance(partitions, dict):
        raise MypyInvocationError(f"Baseline JSON must contain a partitions object: {BASELINE_PATH}")
    return data


def assemble_report(
    file_rows: list[tuple[str, int]],
    error_counts: dict[str, int],
    baseline: dict[str, object] | None,
) -> dict[str, object]:
    buckets = {partition_id: {"files": 0, "lines": 0, "errors": 0} for partition_id, _name, _prefix in PARTITIONS}
    seen: set[str] = set()
    for rel, line_count in file_rows:
        if rel in seen:
            raise MypyInvocationError(f"Source file was counted twice: {rel}")
        seen.add(rel)
        buckets[partition_for(rel)]["files"] += 1
        buckets[partition_for(rel)]["lines"] += line_count

    for rel, count in error_counts.items():
        buckets[partition_for(rel)]["errors"] += count

    baseline_total: int | None = None
    baseline_parts: dict[str, int | None] = {partition_id: None for partition_id, _name, _prefix in PARTITIONS}
    if baseline is not None:
        total_errors = baseline.get("total_errors")
        if not isinstance(total_errors, int):
            raise MypyInvocationError("baseline total_errors must be an int")
        baseline_total = total_errors
        raw_parts = baseline.get("partitions")
        if not isinstance(raw_parts, dict):
            raise MypyInvocationError("baseline partitions must be an object")
        for partition_id, _name, _prefix in PARTITIONS:
            value = raw_parts.get(partition_id)
            if not isinstance(value, int):
                raise MypyInvocationError(f"baseline errors for {partition_id} must be an int")
            baseline_parts[partition_id] = value
        part_sum = sum(value for value in baseline_parts.values() if isinstance(value, int))
        if part_sum != baseline_total:
            raise MypyInvocationError(
                f"baseline partitions sum to {part_sum}, but total_errors is {baseline_total}"
            )

    partitions: list[dict[str, object]] = []
    for partition_id, name, _prefix in PARTITIONS:
        info = buckets[partition_id]
        base = baseline_parts[partition_id]
        delta = None if base is None else info["errors"] - base
        partitions.append(
            {
                "id": partition_id,
                "name": name,
                "files": info["files"],
                "lines": info["lines"],
                "errors": info["errors"],
                "baseline_errors": base,
                "delta": delta,
                "status": judge_error_delta(info["errors"], base),
            }
        )

    total_errors = sum(int(item["errors"]) for item in partitions)
    parsed_total = sum(error_counts.values())
    if total_errors != parsed_total:
        raise MypyInvocationError(
            f"partition errors {total_errors} do not match the mypy total {parsed_total}"
        )
    total_files = sum(int(item["files"]) for item in partitions)
    if total_files != len(file_rows):
        raise MypyInvocationError(f"partition file counts {total_files} do not match {len(file_rows)} source files")
    total_lines = sum(int(item["lines"]) for item in partitions)
    total_delta = None if baseline_total is None else total_errors - baseline_total
    return {
        "schema_version": 1,
        "metric": "mypy_disallow_untyped_defs_errors",
        "command": "mypy src --disallow-untyped-defs",
        "partitions": partitions,
        "total": {
            "files": total_files,
            "lines": total_lines,
            "errors": total_errors,
            "baseline_errors": baseline_total,
            "delta": total_delta,
            "status": judge_error_delta(total_errors, baseline_total),
        },
    }


def collect_type_health() -> dict[str, object]:
    python_root = find_python_root()
    file_rows = iter_python_files(python_root / "src")
    if not file_rows:
        raise MypyInvocationError(f"No Python files found under {python_root / 'src'}")
    error_counts = run_mypy(python_root)
    return assemble_report(file_rows, error_counts, load_baseline())


def _cell(value: object) -> str:
    if value is None:
        return "--"
    return str(value)


def render_markdown(report: dict[str, object]) -> str:
    lines = [
        "### Backend Type Health (`mypy src --disallow-untyped-defs`)",
        "",
        "| 分區 | 檔數 | 行數 | mypy errors | 基準 errors | 差值 | 狀態 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    partitions = report["partitions"]
    if not isinstance(partitions, list):
        raise MypyInvocationError("report partitions must be a list")
    for item in partitions:
        if not isinstance(item, dict):
            raise MypyInvocationError("report partition must be an object")
        lines.append(
            f"| {item['name']} | {item['files']} | {item['lines']} | {item['errors']} | "
            f"{_cell(item['baseline_errors'])} | {_cell(item['delta'])} | {item['status']} |"
        )
    total = report["total"]
    if not isinstance(total, dict):
        raise MypyInvocationError("report total must be an object")
    lines.append(
        f"| 合計 | {total['files']} | {total['lines']} | {total['errors']} | "
        f"{_cell(total['baseline_errors'])} | {_cell(total['delta'])} | {total['status']} |"
    )
    return "\n".join(lines)


def render_json(report: dict[str, object]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)


def render_full_output(report: dict[str, object]) -> str:
    return f"{render_markdown(report)}\n\n{JSON_MARKER}\n{render_json(report)}\n"


def generate_health_report_markdown() -> str:
    return render_markdown(collect_type_health())


def main() -> None:
    sys.stdout.write(render_full_output(collect_type_health()))


if __name__ == "__main__":
    main()
