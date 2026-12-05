#!/usr/bin/env python3
"""Preflight check for cross-container import isolation and single-enqueue hygiene."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_SRC = ROOT / "python" / "src"
AGENTS_DIR = PY_SRC / "agents"
SERVER_ONLY_TOP_LEVEL: frozenset[str] = frozenset({"apscheduler"})


def _resolve_local_module(current_file: Path, module: str | None, level: int) -> Path | None:
    if level > 0:
        base = current_file.parent
        for _ in range(level - 1):
            base = base.parent
        target_dir = base / module.replace(".", "/") if module else base
    elif module and module.startswith("src."):
        target_dir = PY_SRC.parent / module.replace(".", "/")
    else:
        return None
    py_file = target_dir.with_suffix(".py")
    if py_file.is_file():
        return py_file
    init_file = target_dir / "__init__.py"
    return init_file if init_file.is_file() else None


def _extract_imports(file_path: Path, *, module_level_only: bool = False) -> tuple[list[tuple[str, int]], list[Path]]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    external_hits: list[tuple[str, int]] = []
    local_targets: list[Path] = []
    nodes: list[ast.AST] = []
    if module_level_only:
        nodes = list(tree.body)
    else:
        nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top in SERVER_ONLY_TOP_LEVEL:
                    external_hits.append((alias.name, node.lineno))
                resolved = _resolve_local_module(file_path, alias.name, 0)
                if resolved:
                    local_targets.append(resolved)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            top = mod.split(".", 1)[0] if node.level == 0 else ""
            if top in SERVER_ONLY_TOP_LEVEL:
                external_hits.append((mod, node.lineno))
            resolved = _resolve_local_module(file_path, node.module, node.level)
            if resolved:
                local_targets.append(resolved)
            for alias in node.names:
                sub = f"{mod}.{alias.name}" if mod else alias.name
                sub_resolved = _resolve_local_module(file_path, sub, node.level)
                if sub_resolved:
                    local_targets.append(sub_resolved)
    return external_hits, local_targets


def check_agents_import_isolation() -> list[str]:
    """Walk transitive imports from python/src/agents/ (full AST on agents & direct server deps, module-level beyond)."""
    violations: list[str] = []
    visited: set[tuple[Path, bool]] = set()
    stack: list[tuple[Path, list[str], int]] = [
        (p, [str(p.relative_to(ROOT))], 0) for p in sorted(AGENTS_DIR.rglob("*.py"))
    ]
    while stack:
        curr, chain, depth = stack.pop()
        is_agent_or_registry = curr.is_relative_to(AGENTS_DIR) or curr.name == "agent_registry.py"
        state_key = (curr, not is_agent_or_registry)
        if state_key in visited:
            continue
        visited.add(state_key)
        ext_hits, locals_ = _extract_imports(curr, module_level_only=not is_agent_or_registry)
        for mod, lineno in ext_hits:
            violations.append(f"{' -> '.join(chain)}:{lineno} imports server-only '{mod}'")
        for nxt in locals_:
            next_depth = 0 if nxt.is_relative_to(AGENTS_DIR) else depth + 1
            stack.append((nxt, [*chain, str(nxt.relative_to(ROOT))], next_depth))
    return violations


def check_duplicate_task_enqueue() -> list[str]:
    """Ensure functions calling task_service.create_task do not also call agent_service.run_agent_task(immediate=False)."""
    violations: list[str] = []
    for py_file in sorted((PY_SRC / "server" / "services").rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            has_task_service_create = False
            has_non_immediate_run = False
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
                    continue
                if sub.func.attr == "create_task" and isinstance(sub.func.value, ast.Name) and sub.func.value.id == "task_service":
                    has_task_service_create = True
                if sub.func.attr == "run_agent_task":
                    is_immediate = any(
                        kw.arg == "immediate" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                        for kw in sub.keywords
                    )
                    if not is_immediate:
                        has_non_immediate_run = True
            if has_task_service_create and has_non_immediate_run:
                rel = py_file.relative_to(ROOT)
                violations.append(
                    f"{rel}:{node.lineno} ({node.name}) calls both task_service.create_task and run_agent_task"
                )
    return violations


def main() -> int:
    import_issues = check_agents_import_isolation()
    enqueue_issues = check_duplicate_task_enqueue()
    all_issues = import_issues + enqueue_issues
    if all_issues:
        print("❌ Cross-container preflight FAILED:")
        for item in all_issues:
            print(f"  - {item}")
        return 1
    print("✅ Cross-container preflight passed (0 transitive server-only imports in agents, 0 duplicate task enqueues).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
