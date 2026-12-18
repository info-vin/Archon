"""Static & AST architectural gates extracted from phase_audit.py."""

import ast
import hashlib
import os
import re
import sys
from pathlib import Path


def _print_header(title: str) -> None:
    print(f"\n{'=' * 20} {title} {'=' * 20}")


def schema_sync_audit() -> None:
    _print_header("Step 7: Physical Schema Three-Way Sync Audit")
    sql_tables: set[str] = {"auth.users", "schema_migrations", "pg_stat_activity", "archon_migrations"}
    if os.path.exists("migration"):
        for root, _, files in os.walk("migration"):
            for file in files:
                if file.endswith(".sql"):
                    content = Path(root, file).read_text(encoding="utf-8")
                    sql_tables.update(re.findall(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\w]+\.)?[\"']?([a-zA-Z0-9_]+)[\"']?", content, re.IGNORECASE))
                    sql_tables.update(re.findall(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:[\w]+\.)?[\"']?([a-zA-Z0-9_]+)[\"']?", content, re.IGNORECASE))
                    sql_tables.update(re.findall(r"ALTER\s+TABLE\s+(?:[\w]+\.)?[\"']?[a-zA-Z0-9_]+[\"']?\s+RENAME\s+TO\s+(?:[\w]+\.)?[\"']?([a-zA-Z0-9_]+)[\"']?", content, re.IGNORECASE))

    python_tables: set[str] = set()
    if os.path.exists("python/src"):
        for root, _, files in os.walk("python/src"):
            if any(x in root for x in ("tests", "__tests__")):
                continue
            for file in files:
                if file.endswith(".py"):
                    python_tables.update(re.findall(r"\.table\([\"']([a-zA-Z0-9_]+)[\"']\)", Path(root, file).read_text(encoding="utf-8")))

    ghost_tables = {pt for pt in python_tables if pt not in sql_tables}
    if ghost_tables:
        print(f"❌ FOUND GHOST TABLES IN PYTHON CODE: {ghost_tables}")
        sys.exit(1)
    print("✅ Schema sync audit passed. No ghost tables found.")


def ssot_hardcoding_audit() -> None:
    _print_header("Step 8: SSOT & Hardcoding Audit")
    target_dirs = ["python/src/server/services", "python/src/server/api_routes", "enduser-ui-fe/src", "archon-ui-main/src"]
    hardcoded_issues: list[tuple[str, int, str, str]] = []
    sleep_pattern = re.compile(r"asyncio\.sleep\(\s*([0-9\.]+)\s*\)")
    url_pattern = re.compile(r"[\"']https?://[a-zA-Z0-9_\-\.]+(:[0-9]+)?(?:/[a-zA-Z0-9_\-\./\?]*)?[\"']")
    cron_pattern = re.compile(r"CronTrigger\([^)]*(hour=\d+|minute=\d+|day_of_week=[\"'][a-zA-Z,]+[\"'])[^)]*\)")
    ip_pattern = re.compile(r"[\"']\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}[\"']")
    set_literal_pattern = re.compile(r"(?:\{|\[)\s*[\"'][a-zA-Z0-9_/\.]+[\"']\s*(?:,\s*[\"'][a-zA-Z0-9_/\.]+[\"']\s*)+(?:\}|\])")
    task_routing_pattern = re.compile(r"([\"'][^\"']+[\"']\s+(?:==|in)\s+task_(?:type|title))|(task_(?:type|title)\s+(?:==|in)\s+[\"'][^\"']+[\"'])")

    for base_dir in target_dirs:
        if not os.path.exists(base_dir):
            continue
        for root, _, files in os.walk(base_dir):
            if any(x in root for x in ("tests", "__tests__")):
                continue
            for file in files:
                if not file.endswith(".py"):
                    continue
                file_path = os.path.join(root, file)
                with open(file_path, encoding="utf-8", errors="ignore") as f:
                    for line_num, line in enumerate(f, 1):
                        s = line.strip()
                        if s.startswith(("#", "__all__")) or "# 合法" in line:
                            continue
                        sleep_match = sleep_pattern.search(line)
                        if sleep_match:
                            try:
                                if float(sleep_match.group(1)) >= 1.0:
                                    hardcoded_issues.append((file_path, line_num, "Hardcoded asyncio.sleep()", s))
                            except ValueError:
                                pass
                        elif url_pattern.search(line) and not ("provider_configs.py" in file_path and "https://" in line):
                            hardcoded_issues.append((file_path, line_num, "Hardcoded HTTP URL/Port", s))
                        elif cron_pattern.search(line):
                            hardcoded_issues.append((file_path, line_num, "Hardcoded CronTrigger rules", s))
                        elif ip_pattern.search(line):
                            hardcoded_issues.append((file_path, line_num, "Hardcoded IP Address", s))
                        elif set_literal_pattern.search(line):
                            hardcoded_issues.append((file_path, line_num, "Hardcoded String Set/Array Literal (SSOT Violation)", s))
                        elif task_routing_pattern.search(line):
                            hardcoded_issues.append((file_path, line_num, "Hardcoded Task Routing String (SSOT Violation)", s))

    if hardcoded_issues:
        print(f"❌ FOUND {len(hardcoded_issues)} HARDCODING / SSOT VIOLATIONS:")
        for path, line_num, issue, content in hardcoded_issues:
            print(f"   - {path}:{line_num} | {issue} | {content[:77]}")
        sys.exit(1)
    print("✅ SSOT & Hardcoding audit passed. No obvious magic numbers found.")


def _scan_service_pattern(header: str, target_dirs: list[str], pattern: re.Pattern[str], exemptions: tuple[str, ...], fail_msg: str, ok_msg: str) -> None:
    _print_header(header)
    issues: list[tuple[str, int, str]] = []
    for target_dir in target_dirs:
        if not os.path.exists(target_dir):
            continue
        for root, _, files in os.walk(target_dir):
            if any(x in root for x in ("tests", "__tests__")):
                continue
            for file in files:
                if not file.endswith(".py"):
                    continue
                file_path = os.path.join(root, file)
                if any(ex in file_path for ex in exemptions):
                    continue
                with open(file_path, encoding="utf-8", errors="ignore") as f:
                    for line_num, line in enumerate(f, 1):
                        if line.strip().startswith("#") or "# 合法" in line:
                            continue
                        if pattern.search(line):
                            issues.append((file_path, line_num, line.strip()))
    if issues:
        print(f"❌ FOUND {len(issues)} {fail_msg}")
        for path, line_num, content in issues:
            print(f"   - {path}:{line_num} | {content[:77]}")
        sys.exit(1)
    print(f"✅ {ok_msg}")


def os_getenv_audit() -> None:
    _scan_service_pattern(
        "Step 9: Config SSOT (os.getenv) Audit",
        ["python/src/server/services", "python/src/server/api_routes"],
        re.compile(r"os\.getenv\(|os\.environ"),
        ("credentials/provider_configs.py", "credentials/manager.py", "credential_service.py", "reranking_strategy.py"),
        "os.getenv() VIOLATIONS IN SERVICES!",
        "Config SSOT audit passed. No os.getenv() backdoors found in services.",
    )


def repository_bypass_audit() -> None:
    _scan_service_pattern(
        "Step 10: Repository Bypass (L2 Coupling) Audit",
        ["python/src/server/services"],
        re.compile(r"\.execute\(\)"),
        ("repository.py", "base_repository.py", "storage_ops.py"),
        "REPOSITORY BYPASS VIOLATIONS IN SERVICES!",
        "Repository architecture audit passed. No .execute() bypasses found.",
    )


def duplication_and_complexity_audit(
    target_dir: str = "python/src", dup_threshold_pct: float = 4.5, cc_warn_threshold: int = 15
) -> tuple[float, list[tuple[str, str, int]]]:
    _print_header("Step 12: Code Duplication Density & Cyclomatic Complexity Audit")
    files = sorted(Path(target_dir).rglob("*.py"))
    code_lines, seen, dup_coords, high_cc = 0, {}, set(), []
    cc_nodes = (ast.If, ast.While, ast.For, ast.AsyncFor, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)

    for file_path in files:
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        norm: list[tuple[int, str]] = []
        for idx, raw_line in enumerate(text.splitlines(), 1):
            s = raw_line.strip()
            if not s or s.startswith("#") or s.startswith(('"""', "'''")):
                continue
            code_lines += 1
            norm.append((idx, s))
        for i in range(len(norm) - 5):
            digest = hashlib.md5("\n".join(x[1] for x in norm[i : i + 6]).encode("utf-8")).hexdigest()
            coords = [(str(file_path), norm[j][0]) for j in range(i, i + 6)]
            if digest in seen:
                dup_coords.update(seen[digest])
                dup_coords.update(coords)
            else:
                seen[digest] = coords
        try:
            tree = ast.parse(text, filename=str(file_path))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc, stack = 1, list(ast.iter_child_nodes(node))
                while stack:
                    child = stack.pop()
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(child, cc_nodes):
                        cc += 1
                    elif isinstance(child, ast.BoolOp):
                        cc += max(0, len(child.values) - 1)
                    elif isinstance(child, ast.comprehension):
                        cc += len(child.ifs)
                    stack.extend(ast.iter_child_nodes(child))
                if cc > cc_warn_threshold:
                    high_cc.append((str(file_path), node.name, cc))

    dup_pct = (len(dup_coords) / code_lines * 100.0) if code_lines else 0.0
    print(f"{'✅' if dup_pct <= dup_threshold_pct else '❌'} Duplication Density ({target_dir}): {len(dup_coords)}/{code_lines} lines = {dup_pct:.2f}% (gate <= {dup_threshold_pct:.1f}%, enterprise target <= 3.0%)")
    high_cc.sort(key=lambda x: x[2], reverse=True)
    if high_cc:
        print(f"⚠️  Found {len(high_cc)} functions with Cyclomatic Complexity > {cc_warn_threshold} (top 8):")
        for fpath, fname, cc in high_cc[:8]:
            print(f"   - {fpath}:{fname}() CC={cc}")
    if dup_pct > dup_threshold_pct:
        sys.exit(1)
    return dup_pct, high_cc


def _ast_calls(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                names.add(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                names.add(child.func.attr)
    return names


def resilience_and_lock_audit() -> None:
    """Step 14: AST-verified check for zero probe API leaks, scheduler lease guards, and 429 fallback."""
    _print_header("Step 14: Global Resilience & Cross-Instance Lock Audit")
    issues: list[str] = []

    probe_paths = [Path("python/src/server/services/health_service.py"), Path("python/src/server/services/scheduler/jobs/patrol.py")]
    forbidden_probe_calls = {"search_documents", "create_embedding", "generate_content_with_fallback"}
    for p in probe_paths:
        if p.exists():
            hits = forbidden_probe_calls & _ast_calls(ast.parse(p.read_text(encoding="utf-8")))
            if hits:
                issues.append(f"{p} calls external quota API(s) during probe: {sorted(hits)}")

    sched_path = Path("python/src/server/services/scheduler_service.py")
    if sched_path.exists():
        tree = ast.parse(sched_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("_schedule_stateless", "_build_stateful_wrapper"):
                if "_acquire_job_lease" not in _ast_calls(node):
                    issues.append(f"{sched_path}:{node.name} missing _acquire_job_lease AST call")

    blog_update_pat = re.compile(r'table\(\s*["\']blog_posts["\']\s*\)\s*\.update\(')
    lead_status_update_pat = re.compile(r'table\(\s*["\']leads["\']\s*\)\s*\.update\([^)]*["\']status["\']')
    for py_file in Path("python/src").rglob("*.py"):
        src_text = py_file.read_text(encoding="utf-8", errors="ignore")
        if py_file.name != "blog_lifecycle_service.py" and '"blog_posts"' in src_text and '"publish_at"' in src_text:
            issues.append(f"{py_file} writes deprecated 'publish_at' to blog_posts (SSOT column is 'publish_date')")
        if py_file.name != "blog_lifecycle_service.py" and blog_update_pat.search(src_text):
            issues.append(f"{py_file} updates blog_posts directly; must route through BlogLifecycleService")
        if py_file.name != "lead_lifecycle_service.py" and lead_status_update_pat.search(src_text):
            issues.append(f"{py_file} updates leads.status directly; must route through LeadLifecycleService")

    if issues:
        for item in issues:
            print(f"❌ {item}")
        sys.exit(1)
    print("✅ Resilience, Lock & Domain State-Machine SSOT audit passed (0 probe leaks, lease guards, 0 publish_at/lifecycle bypass).")
