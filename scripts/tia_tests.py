"""Lightweight AST-based Test Impact Analysis (TIA) & Test-Weakening Audit for Python."""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIR = ROOT / "python"
SRC_DIR = PYTHON_DIR / "src"
TESTS_DIR = PYTHON_DIR / "tests"

DEFAULT_MAX_HOPS = int(os.environ.get("TIA_MAX_HOPS", "2"))
MAX_NET_ASSERTION_DROP = int(os.environ.get("TIA_MAX_ASSERTION_DROP", "2"))


def _path_to_module(path: Path) -> str:
    """Convert a python/src or python/tests file path to a dotted module name."""
    rel = path.resolve().relative_to(PYTHON_DIR.resolve())
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _extract_imports(py_file: Path, own_module: str) -> set[str]:
    """Extract normalized dotted module imports from a Python file using AST."""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    except (SyntaxError, UnicodeDecodeError):
        return set()

    imported: set[str] = set()
    own_parts = own_module.split(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level > 0:
                prefix = own_parts[: max(0, len(own_parts) - node.level)]
                full_base = ".".join([*prefix, base] if base else prefix)
            else:
                full_base = base
            if full_base:
                imported.add(full_base)
                for alias in node.names:
                    imported.add(f"{full_base}.{alias.name}")
    return imported


def build_reverse_graph() -> tuple[dict[str, set[str]], dict[str, Path]]:
    """Build reverse import graph {imported_module -> set[dependent_modules]} across src & tests."""
    rev_graph: dict[str, set[str]] = defaultdict(set)
    test_modules: dict[str, Path] = {}

    for base_dir in (SRC_DIR, TESTS_DIR):
        for py_file in base_dir.rglob("*.py"):
            mod = _path_to_module(py_file)
            if base_dir == TESTS_DIR and py_file.name.startswith("test_"):
                test_modules[mod] = py_file.relative_to(PYTHON_DIR)
            for target in _extract_imports(py_file, mod):
                rev_graph[target].add(mod)
                # Also index parent package for `from pkg import submod`
                if "." in target:
                    rev_graph[target.rsplit(".", 1)[0]].add(mod)
    return rev_graph, test_modules


def find_affected_tests(changed_paths: list[str], max_hops: int = DEFAULT_MAX_HOPS) -> list[str]:
    """Return sorted relative test paths (under python/) impacted by changed_paths."""
    rev_graph, test_modules = build_reverse_graph()
    direct_tests: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    visited: set[str] = set()

    for raw in changed_paths:
        p = (ROOT / raw).resolve()
        if not p.exists() or p.suffix != ".py":
            continue
        if p.is_relative_to(TESTS_DIR.resolve()) and p.name.startswith("test_"):
            direct_tests.add(str(p.relative_to(PYTHON_DIR.resolve())))
            continue
        if p.is_relative_to(SRC_DIR.resolve()):
            mod = _path_to_module(p)
            queue.append((mod, 0))
            visited.add(mod)

    impacted_tests: set[str] = set(direct_tests)
    while queue:
        curr_mod, depth = queue.popleft()
        for dep in rev_graph.get(curr_mod, set()):
            if dep in test_modules:
                impacted_tests.add(str(test_modules[dep]))
            elif depth + 1 <= max_hops and dep not in visited and dep.startswith("src."):
                visited.add(dep)
                queue.append((dep, depth + 1))
    return sorted(impacted_tests)


def check_test_weakening(base_ref: str = "HEAD", fallback_prev_if_clean: bool = False) -> list[str]:
    """Detect newly added @pytest.mark.skip markers or net-deleted assertions in git diff."""
    res = subprocess.run(
        ["git", "diff", base_ref, "--", "python/tests/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if not res.stdout.strip() and fallback_prev_if_clean and base_ref == "HEAD":
        res = subprocess.run(
            ["git", "diff", "HEAD~1", "HEAD", "--", "python/tests/"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    warnings: list[str] = []
    added_asserts = 0
    removed_asserts = 0
    for line in res.stdout.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            body = line[1:].strip()
            if "@pytest.mark.skip" in body:
                warnings.append(f"added skip: {body}")
            if body.startswith("assert ") or ".assert_" in body:
                added_asserts += 1
        elif line.startswith("-"):
            body = line[1:].strip()
            if body.startswith("assert ") or ".assert_" in body:
                removed_asserts += 1
    if removed_asserts > added_asserts + MAX_NET_ASSERTION_DROP:
        warnings.append(f"net assertion drop: -{removed_asserts} vs +{added_asserts}")
    return warnings


def _git_changed_files(base_ref: str) -> list[str]:
    res = subprocess.run(
        ["git", "diff", "--name-only", base_ref],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "python/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    files = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    files.extend(line.strip() for line in untracked.stdout.splitlines() if line.strip())
    return sorted(set(files))


def main() -> int:
    parser = argparse.ArgumentParser(description="AST-based Test Impact Analysis (TIA) for python/src & python/tests.")
    parser.add_argument("files", nargs="*", help="Changed file paths (relative to repo root). Defaults to git diff.")
    parser.add_argument("--base", default="HEAD", help="Git ref to diff against when no files are passed.")
    parser.add_argument(
        "--hops",
        type=int,
        default=DEFAULT_MAX_HOPS,
        help=f"Max reverse-import hops through src/ (default: {DEFAULT_MAX_HOPS}).",
    )
    parser.add_argument("--run", action="store_true", help="Execute pytest on the discovered affected tests.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if test-weakening signals are detected.")
    args = parser.parse_args()

    changed = args.files or _git_changed_files(args.base)
    weakened = check_test_weakening(args.base)
    if weakened:
        print(f"⚠️  Test-Weakening Check: found {len(weakened)} suspicious change(s):")
        for w in weakened:
            print(f"   - {w}")
        if args.strict:
            return 1

    affected = find_affected_tests(changed, max_hops=args.hops)
    if not affected:
        print("ℹ️  TIA: No affected backend tests found for current changes.")
        return 0

    print(f"🎯 TIA discovered {len(affected)} affected test file(s):")
    for t in affected:
        print(f"   - {t}")

    if args.run:
        pytest_bin = PYTHON_DIR / ".venv" / "bin" / "pytest"
        cmd = [str(pytest_bin), *affected, "-v"]
        return subprocess.run(cmd, cwd=PYTHON_DIR, check=False).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
