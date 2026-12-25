#!/usr/bin/env python3
"""Read-only deterministic extractor turning high-signal git commits into Evidence Packs."""

from __future__ import annotations

import argparse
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


def _run_git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=cwd,
        text=True,
    )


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
        if NOISE_RE.match(subj):
            continue
        if not HIGH_SIGNAL_RE.match(subj):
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
    parser = argparse.ArgumentParser(description="Extract deterministic Evidence Packs from git log (0 LLM tokens).")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository root path")
    parser.add_argument("--since", default="14 days ago", help="git log --since filter")
    parser.add_argument("--limit", type=int, default=20, help="Max evidence packs (0 for unlimited)")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path")
    args = parser.parse_args()

    scanned, packs = extract_evidence_packs(args.repo.resolve(), args.since, args.limit)
    payload = {
        "since": args.since,
        "scanned_commits": scanned,
        "evidence_count": len(packs),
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
