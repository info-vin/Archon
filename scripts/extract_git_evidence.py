#!/usr/bin/env python3
"""Read-only deterministic extractor turning git log history into Evidence Packs and monthly trends."""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
from pathlib import Path
from typing import Any

HIGH_SIGNAL_RE = re.compile(r"^(fix|perf|feat|refactor|hardening|security)\b", re.I)
NOISE_RE = re.compile(r"^(chore|docs|style|test)\b", re.I)
METRIC_RE = re.compile(r"(\d+\s*(?:ms|s|MB|KB|%|x|次|筆|檔|行|秒|分鐘|小時)|->|→)", re.I)
COST_RE = re.compile(r"(cost|token|budget|quota|429|roi|pricing|spend|usd)", re.I)
TOPOLOGY_RE = re.compile(
    r"(isolate|isolation|proxy|gateway|base_url|timeout|fallback|rollback|lock|dedup|idempot|loop|container|scheduler|worker|supabase|storage|middleware)",
    re.I,
)

DEFAULT_TOPIC_PATTERNS: dict[str, str] = {
    "deployment_isolation": r"docker|hf|port|mcp|compose|env|lock|timeout|client_manager",
    "harvest_resilience": r"harvest|crawl|104|pi4|mac mini|job_board|lead",
    "testing_contracts": r"test|mock|contract|twin|scenario|parity",
    "quality_gates": r"blog|guardrail|rubric|score|pitch|report|briefing",
    "security_auth": r"auth|rbac|password|token|secret|rls|init_db|security",
}


def _run_git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=cwd,
        text=True,
    )


def _load_topic_patterns(topics_file: Path | None) -> dict[str, str]:
    if topics_file is None:
        return DEFAULT_TOPIC_PATTERNS
    loaded = json.loads(topics_file.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in loaded.items()):
        raise ValueError("topics file must be a JSON object mapping topic names to regex strings")
    return loaded


def classify_data_shape(subject: str) -> list[str]:
    """Classify allowed data-driven visual shapes strictly from factual commit signals."""
    shapes: list[str] = []
    if TOPOLOGY_RE.search(subject):
        shapes.append("topology")
    if METRIC_RE.search(subject):
        shapes.append("metric")
    if COST_RE.search(subject):
        shapes.append("cost")
    if not shapes:
        shapes.append("text_only")
    return shapes


def compute_monthly_trends(
    repo: Path,
    months_since: str,
    topic_patterns: dict[str, str],
) -> dict[str, Any]:
    """Aggregate monthly commit, fix-ratio, and topic counts from real git history."""
    raw = _run_git(
        ["log", f"--since={months_since}", "--no-merges", "--format=%ad|%s", "--date=short"],
        repo,
    )
    compiled = {k: re.compile(v, re.I) for k, v in topic_patterns.items()}
    monthly: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    overall_topics: collections.Counter[str] = collections.Counter()
    total_commits = 0

    for line in raw.splitlines():
        if "|" not in line:
            continue
        dt, subj = line.split("|", 1)
        ym = dt[:7]
        total_commits += 1
        monthly[ym]["total"] += 1
        if re.match(r"^(fix|hardening)\b", subj, re.I):
            monthly[ym]["fix"] += 1
        elif re.match(r"^(feat|perf)\b", subj, re.I):
            monthly[ym]["feat"] += 1
        for name, pat in compiled.items():
            if pat.search(subj):
                monthly[ym][name] += 1
                overall_topics[name] += 1

    months_list: list[dict[str, Any]] = []
    for ym in sorted(monthly):
        c = monthly[ym]
        tot = c["total"]
        months_list.append(
            {
                "month": ym,
                "total": tot,
                "fix": c["fix"],
                "feat": c["feat"],
                "fix_ratio_pct": round((c["fix"] / tot) * 100.0, 1) if tot else 0.0,
                "topics": {name: c[name] for name in topic_patterns},
            }
        )

    return {
        "since": months_since,
        "total_commits": total_commits,
        "topic_totals": dict(overall_topics.most_common()),
        "months": months_list,
    }


def extract_evidence_packs(repo: Path, since: str, limit: int) -> tuple[int, list[dict[str, Any]]]:
    raw = _run_git(
        ["log", f"--since={since}", "--no-merges", "--format=%h|%ad|%s", "--date=short"],
        repo,
    )
    scanned = 0
    packs: list[dict[str, Any]] = []

    for line in raw.splitlines():
        if "|" not in line:
            continue
        sha, dt, subj = line.split("|", 2)
        scanned += 1
        if NOISE_RE.match(subj) or not HIGH_SIGNAL_RE.match(subj):
            continue
        shapes = classify_data_shape(subj)
        if shapes == ["text_only"]:
            continue

        stat_out = _run_git(["show", "--stat", "--format=", sha], repo).strip().splitlines()
        diff_stat = stat_out[-1].strip() if stat_out else ""
        touched = [ln.split("|")[0].strip() for ln in stat_out[:-1] if "|" in ln]

        packs.append(
            {
                "source_id": f"git-case-{sha}",
                "sha": sha,
                "date": dt,
                "summary": subj,
                "diff_stat": diff_stat,
                "touched_files": touched,
                "data_shape": shapes,
            }
        )
        if limit > 0 and len(packs) >= limit:
            break

    return scanned, packs


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract deterministic Evidence Packs and monthly trends from git log.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository root path")
    parser.add_argument("--since", default="14 days ago", help="git log --since filter for packs")
    parser.add_argument("--months-since", default="90 days ago", help="git log --since filter for monthly trends")
    parser.add_argument("--topics-file", type=Path, default=None, help="Optional JSON file overriding topic regex map")
    parser.add_argument("--limit", type=int, default=20, help="Max evidence packs (0 for unlimited)")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path")
    args = parser.parse_args()

    topic_patterns = _load_topic_patterns(args.topics_file)
    repo = args.repo.resolve()
    scanned, packs = extract_evidence_packs(repo, args.since, args.limit)
    monthly_trends = compute_monthly_trends(repo, args.months_since, topic_patterns)

    payload = {
        "since": args.since,
        "scanned_commits": scanned,
        "evidence_count": len(packs),
        "monthly_trends": monthly_trends,
        "packs": packs,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
