import os
import subprocess
import requests
import sys

LINE_MAX_THRESHOLD = 400
LINE_WARN_THRESHOLD = 360

def print_header(title):
    print(f"\n{'='*20} {title} {'='*20}")

def scan_prps():
    print_header("Step 1: Scanning PRPs for pending tasks")
    prp_dir = "PRPs"
    if not os.path.exists(prp_dir):
        print(f"❌ PRPs directory '{prp_dir}' not found.")
        return
    
    pending_tasks = []
    for entry in os.listdir(prp_dir):
        full_path = os.path.join(prp_dir, entry)
        if os.path.isfile(full_path) and entry.endswith(".md"):
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                for line_num, line in enumerate(f, 1):
                    if "- [ ]" in line:
                        pending_tasks.append((entry, line_num, line.strip()))
                        
    if pending_tasks:
        print(f"⚠️  Found {len(pending_tasks)} pending tasks:")
        for file, line_num, content in pending_tasks:
            print(f"   - {file}:{line_num}: {content}")
    else:
        print("✅ No pending tasks found in active PRPs!")

def git_sync_check(offline: bool = False):
    print_header("Step 3: Git Sync & Tech Debt Scan")
    try:
        if offline:
            print("ℹ️  --offline mode: skipping git fetch origin.")
        else:
            print("🔗 Fetching from origin...")
            subprocess.run(["git", "fetch", "origin"], check=True)
        
        print("🔍 Checking status...")
        res = subprocess.run(["git", "status", "--short"], capture_output=True, text=True, check=True)
        if res.stdout.strip():
            print("⚠️  Working directory has changes:")
            print(res.stdout.strip())
        else:
            print("✅ Working directory clean.")
            
        print("📝 Last 5 commits:")
        subprocess.run(["git", "--no-pager", "log", "-n", "5", "--oneline"], check=True)
        
    except Exception as e:
        print(f"❌ Git check failed: {e}")

def monolith_check():
    print_header(f"Monolith Check (> {LINE_MAX_THRESHOLD} lines & Warnings > {LINE_WARN_THRESHOLD} lines)")
    target_dirs = ["python/src", "enduser-ui-fe/src", "archon-ui-main/src"]
    large_files = []
    warning_files = []
    
    for base_dir in target_dirs:
        if not os.path.exists(base_dir):
            continue
        for root, _, files in os.walk(base_dir):
            for file in files:
                if file.endswith((".py", ".ts", ".tsx")) and not any(x in root for x in ["tests", "__tests__", "node_modules"]):
                    file_path = os.path.join(root, file)
                    try:
                        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                            lines = sum(1 for _ in f)
                        if lines > LINE_MAX_THRESHOLD:
                            large_files.append((file_path, lines))
                        elif lines > LINE_WARN_THRESHOLD:
                            warning_files.append((file_path, lines))
                    except Exception:
                        pass
                        
    def print_separated(files_list, label_icon, label_text):
        if not files_list:
            return False
            
        backend_files = [x for x in files_list if x[0].startswith("python/")]
        frontend_files = [x for x in files_list if not x[0].startswith("python/")]
        
        print(f"{label_icon} Found {len(files_list)} {label_text}:")
        
        if backend_files:
            print("   [Backend]")
            for path, count in sorted(backend_files, key=lambda x: x[1], reverse=True):
                print(f"     - {path}: {count} lines")
        if frontend_files:
            print("   [Frontend]")
            for path, count in sorted(frontend_files, key=lambda x: x[1], reverse=True):
                print(f"     - {path}: {count} lines")
        return True
                        
    has_large = print_separated(large_files, "❌", f"monoliths (>{LINE_MAX_THRESHOLD} lines)")
    if not has_large:
        print(f"✅ No monolith files (>{LINE_MAX_THRESHOLD} lines) found!")
        
    print_separated(warning_files, "⚠️ ", f"files nearing monolith status (>{LINE_WARN_THRESHOLD} lines)")

def cloud_audit(offline: bool = False):
    print_header("Step 5: Cloud & Scheduler Audit (Hugging Face)")
    if offline:
        print("ℹ️  --offline mode: skipping remote Hugging Face Cloud Audit.")
        return

    hf_token = os.getenv("HF_TOKEN")
    if not hf_token:
        print("ℹ️  HF_TOKEN not set, skipping Cloud Audit.")
        return

    space_id = os.getenv("HF_SPACE_ID", "chiawei6/myrmidon")
    username, _, space_name = space_id.partition("/")
    url = f"https://huggingface.co/api/spaces/{space_id}"
    
    try:
        headers = {"Authorization": f"Bearer {hf_token}"}
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        runtime = data.get("runtime", {})
        stage = runtime.get("stage", "UNKNOWN")
        error_msg = runtime.get("errorMessage")
        
        if stage == "RUNNING":
            print(f"✅ Space {username}/{space_name} is currently: RUNNING")
        elif stage in ["SLEEPING", "PAUSED"]:
            print(f"ℹ️  Space {username}/{space_name} is currently: {stage} (Scheduled sleep/pause)")
        else:
            print(f"❌ Space {username}/{space_name} is in failure state: {stage}!")
            if error_msg:
                print(f"   Error details: {error_msg.strip()[:300]}")
            
    except Exception as e:
        print(f"❌ Cloud audit failed: {e}")

def docker_deploy_sync_audit():
    import re
    print_header("Step 5.5: Dockerfile & Deploy Script Sync Audit")
    dockerfile_path = "Dockerfile.server"
    deploy_script_path = "scripts/deploy_to_hf.sh"
    
    if not os.path.exists(dockerfile_path) or not os.path.exists(deploy_script_path):
        return
        
    with open(dockerfile_path, "r", encoding="utf-8") as f:
        df_content = f.read()
    with open(deploy_script_path, "r", encoding="utf-8") as f:
        deploy_content = f.read()
        
    copy_lines = re.findall(r"^COPY\s+(?:--[^\s]+\s+)?([^\s]+)", df_content, re.MULTILINE)
    
    issues = []
    for src in copy_lines:
        if src.startswith("--from"):
            continue
        top_level = src.split("/")[0] if "/" in src else src
        if f"-- {top_level}" not in deploy_content and f"-- .{top_level}" not in deploy_content:
            issues.append(f"Source '{src}' (top-level '{top_level}') copied in {dockerfile_path} is NOT checked out in {deploy_script_path}")
        if top_level not in deploy_content:
            issues.append(f"Top-level '{top_level}' is NOT staged (git add) in {deploy_script_path}")
            
    if issues:
        print(f"❌ FOUND {len(issues)} DEPLOYMENT SYNC VIOLATIONS!")
        for issue in issues:
            print(f"   - {issue}")
        sys.exit(1)
    else:
        print("✅ Dockerfile.server and deploy_to_hf.sh are 100% in sync.")

def architecture_health_audit():
    print_header("Step 6: Backend Type Health (mypy --disallow-untyped-defs errors)")
    sys.path.insert(0, os.path.dirname(__file__))
    from backend_type_health import generate_health_report_markdown
    print(generate_health_report_markdown())

sys.path.insert(0, os.path.dirname(__file__))
from audit_static_rules import (
    duplication_and_complexity_audit,
    os_getenv_audit,
    repository_bypass_audit,
    resilience_and_lock_audit,
    schema_sync_audit,
    ssot_hardcoding_audit,
)

def agent_rules_audit():
    import re
    print_header("Step 11: Agent Rules (.agents/rules/*.md) Compaction Audit")

    rules_dir = ".agents/rules" if os.path.exists(".agents/rules") else ".jules"
    if not os.path.exists(rules_dir):
        print("✅ Rules directory (.agents/rules or .jules) not found, skipping.")
        return

    date_pattern = re.compile(r"^##\s+\d{4}-\d{2}-\d{2}")
    max_entries = 5
    issues = []

    for entry in sorted(os.listdir(rules_dir)):
        if not entry.endswith(".md"):
            continue
        file_path = os.path.join(rules_dir, entry)
        if not os.path.isfile(file_path):
            continue

        section_count = 0
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            for line_num, line in enumerate(f, 1):
                if line.startswith("## "):
                    section_count += 1
                    if date_pattern.search(line):
                        issues.append(f"{file_path}:{line_num} | Hallucinated date prefix in heading: {line.strip()}")
        if section_count > max_entries:
            issues.append(f"{file_path} | Exceeds max {max_entries} rules per file (found {section_count})")

    if issues:
        print(f"❌ FOUND {len(issues)} AGENT RULE COMPACTION VIOLATIONS!")
        for issue in issues:
            print(f"   - {issue}")
        sys.exit(1)
    else:
        print(f"✅ Agent rules audit passed (<= {max_entries} core rules per file, 0 date hallucinations).")

jules_guidelines_audit = agent_rules_audit


def _classify_src_partition(rel_path: str) -> str:
    if rel_path.startswith("mcp_server/"):
        return "MCP"
    if rel_path.startswith("agents/"):
        return "Agents"
    if rel_path.startswith("server/services/"):
        return "Services"
    if rel_path.startswith("server/api_routes/"):
        return "API Routes"
    if rel_path.startswith("server/"):
        return "其他 server/*"
    return "其他 src"


def fragmentation_check():
    print_header("Step 4.5: All-Partition Anti-Fragmentation Check (Empty __init__.py & <50L Shards)")
    src_root = "python/src"
    partition_stats: dict[str, dict[str, list]] = {
        name: {"empty_inits": [], "micro_files": []}
        for name in ("MCP", "Agents", "Services", "API Routes", "其他 server/*", "其他 src")
    }

    for root, _, files in os.walk(src_root):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, src_root).replace("\\", "/")
            part = _classify_src_partition(rel_path)
            with open(fpath, encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
            if fname == "__init__.py":
                if not any(line.strip() for line in lines):
                    partition_stats[part]["empty_inits"].append(fpath)
            elif len(lines) < 50:
                partition_stats[part]["micro_files"].append((len(lines), fpath))

    all_empty = [
        (part, p)
        for part, stats in partition_stats.items()
        for p in sorted(stats["empty_inits"])
    ]
    if all_empty:
        print(f"❌ FOUND {len(all_empty)} EMPTY __init__.py IN python/src/!")
        for part, p in all_empty:
            print(f"   - [{part}] {p}")
        sys.exit(1)

    print("| 分區 | 空 `__init__.py` | `<50L` 碎檔 |")
    print("| --- | ---: | ---: |")
    for part, stats in partition_stats.items():
        e_cnt = len(stats["empty_inits"])
        m_cnt = len(stats["micro_files"])
        if e_cnt or m_cnt or part != "其他 src":
            print(f"| {part} | {e_cnt} | {m_cnt} |")

    for part in partition_stats:
        micros = sorted(partition_stats[part]["micro_files"])
        if micros:
            print(f"\n⚠️  [{part}] {len(micros)} micro-files (<50 lines) — top candidates:")
            for cnt, p in micros[:8]:
                print(f"   - {p}: {cnt} lines")


GIT_LOOKBACK_DAYS = 14
GIT_FIX_RATIO_WARN = 0.25
GIT_FIX_RATIO_TARGET = 0.20
GIT_HOTSPOT_LINES_THRESHOLD = LINE_WARN_THRESHOLD


def git_behavioral_health_audit() -> None:
    """Step 13: Audit 14-day git fix ratio (Change Bursts) and cross-reference hotspots with near-monolith files."""
    print_header("Step 13: Git Behavioral Health (14-Day Fix Ratio & Change Bursts)")
    if not os.path.isdir(".git"):
        print("ℹ️  No .git directory found; skipping git behavioral audit.")
        return

    res = subprocess.run(
        ["git", "log", f"--since={GIT_LOOKBACK_DAYS} days ago", "--format=%H|%s", "--name-only"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        print("ℹ️  Git history unavailable for behavioral audit.")
        return

    from collections import Counter

    total_commits = 0
    fix_commits = 0
    file_hits: Counter[str] = Counter()
    for line in res.stdout.splitlines():
        if "|" in line and len(line.split("|", 1)[0]) == 40:
            total_commits += 1
            subj = line.split("|", 1)[1].strip().lower()
            if subj.startswith("fix:") or subj.startswith("fix("):
                fix_commits += 1
        elif line.strip() and (line.startswith("python/src/") or line.startswith("enduser-ui-fe/src/")):
            file_hits[line.strip()] += 1

    if total_commits == 0:
        print("ℹ️  No commits in the lookback window.")
        return

    fix_ratio = fix_commits / total_commits
    icon = "✅" if fix_ratio <= GIT_FIX_RATIO_TARGET else ("⚠️ " if fix_ratio <= GIT_FIX_RATIO_WARN else "❌")
    print(
        f"{icon} {GIT_LOOKBACK_DAYS}-day fix ratio: {fix_commits}/{total_commits} = {fix_ratio * 100:.1f}% "
        f"(target <= {GIT_FIX_RATIO_TARGET * 100:.0f}%, warn > {GIT_FIX_RATIO_WARN * 100:.0f}%)"
    )
    print(f"📌 Top 5 {GIT_LOOKBACK_DAYS}-day source hotspots:")
    for path, hits in file_hits.most_common(5):
        line_note = ""
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="ignore") as f:
                loc = sum(1 for _ in f)
            if loc > GIT_HOTSPOT_LINES_THRESHOLD:
                line_note = f" ⚠️ ({loc}L > {GIT_HOTSPOT_LINES_THRESHOLD}L)"
            else:
                line_note = f" ({loc}L)"
        print(f"   - {hits:2d} commits | {path}{line_note}")

    try:
        from tia_tests import check_test_weakening

        weakened = check_test_weakening("HEAD", fallback_prev_if_clean=True)
        if weakened:
            print(f"⚠️  Test-Weakening Signals ({len(weakened)}): {'; '.join(weakened)}")
        else:
            print("✅ Test-Weakening Audit passed (0 added skips / net assertion drops).")
    except Exception as exc:
        print(f"ℹ️  Test-Weakening Audit skipped: {exc}")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Archon Phase Integrity & Architecture Audit")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip remote network calls (git fetch and Hugging Face API checks).",
    )
    args = parser.parse_args()
    if not os.path.isdir("python/src") or not os.path.isdir(".git"):
        print("❌ phase_audit.py must be run from the repository root (missing 'python/src' or '.git').")
        sys.exit(1)

    scan_prps()
    git_sync_check(offline=args.offline)
    monolith_check()
    fragmentation_check()
    cloud_audit(offline=args.offline)
    docker_deploy_sync_audit()
    architecture_health_audit()
    schema_sync_audit()
    ssot_hardcoding_audit()
    os_getenv_audit()
    repository_bypass_audit()
    agent_rules_audit()
    duplication_and_complexity_audit()
    git_behavioral_health_audit()
    resilience_and_lock_audit()
    print_header("Audit Complete")


if __name__ == "__main__":
    main()

