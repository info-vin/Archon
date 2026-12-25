#!/usr/bin/env python3
"""Read-only auditor for Codex CLI rollout JSONL token usage."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TZ_UTC8 = timezone(timedelta(hours=8))
DEFAULT_SESSIONS_DIR = Path.home() / ".codex" / "sessions"


def _fmt_ts(ts: str) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ_UTC8).strftime("%m/%d %H:%M")
    except ValueError:
        return ts


def _parse_day(ts: str) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ_UTC8).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _is_boilerplate_user_msg(text: str) -> bool:
    return text.startswith("<external_ide_context>") or text.startswith("# AGENTS.md")


def scan_rollouts(sessions_dir: Path, days: int | None) -> tuple[dict[str, dict[str, int]], list[dict[str, Any]], int]:
    cutoff_day: str | None = None
    if days is not None and days > 0:
        cutoff_day = (datetime.now(TZ_UTC8) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    daily: dict[str, dict[str, int]] = {}
    turns: list[dict[str, Any]] = []
    compact_total = 0

    for path in sorted(sessions_dir.rglob("*.jsonl")):
        cur_turn: dict[str, Any] | None = None
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue

                ts = str(obj.get("timestamp") or "")
                day = _parse_day(ts)
                in_range = cutoff_day is None or (day is not None and day >= cutoff_day)

                t = obj.get("type")
                payload = obj.get("payload")
                if not isinstance(payload, dict):
                    payload = {}

                if t == "compacted" and in_range:
                    compact_total += 1
                    if day:
                        bucket = daily.setdefault(day, _empty_bucket())
                        bucket["compact"] += 1
                elif t == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
                    content = payload.get("content") or []
                    text = "\n".join(
                        c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)
                    ).strip()
                    if text and not _is_boilerplate_user_msg(text):
                        if cur_turn is not None:
                            turns.append(cur_turn)
                        cur_turn = {
                            "ts": _fmt_ts(ts),
                            "day": day,
                            "file": path.name,
                            "calls": 0,
                            "inp": 0,
                            "cached": 0,
                            "out": 0,
                            "prompt": text.replace("\n", " ")[:72],
                        } if in_range else None
                elif t == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    lu = info.get("last_token_usage")
                    if not isinstance(lu, dict):
                        continue
                    inp = int(lu.get("input_tokens") or 0)
                    cached = int(lu.get("cached_input_tokens") or 0)
                    out = int(lu.get("output_tokens") or 0)

                    if in_range and day:
                        bucket = daily.setdefault(day, _empty_bucket())
                        bucket["calls"] += 1
                        bucket["inp"] += inp
                        bucket["cached"] += cached
                        bucket["out"] += out
                    if cur_turn is not None:
                        cur_turn["calls"] += 1
                        cur_turn["inp"] += inp
                        cur_turn["cached"] += cached
                        cur_turn["out"] += out

        if cur_turn is not None:
            turns.append(cur_turn)

    return daily, turns, compact_total


def _empty_bucket() -> dict[str, int]:
    return {"calls": 0, "inp": 0, "cached": 0, "out": 0, "compact": 0}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of Codex rollout JSONL token usage.")
    parser.add_argument("--sessions-dir", type=Path, default=DEFAULT_SESSIONS_DIR, help="Path to ~/.codex/sessions")
    parser.add_argument("--days", type=int, default=7, help="Include last N calendar days (0 for all)")
    parser.add_argument("--top", type=int, default=10, help="Show top N most expensive user turns")
    args = parser.parse_args()

    if not args.sessions_dir.exists():
        print(f"ERROR: sessions directory not found: {args.sessions_dir}")
        return 1

    days_arg = args.days if args.days > 0 else None
    daily, turns, compact_total = scan_rollouts(args.sessions_dir, days_arg)

    print("=== Codex Daily Token Usage (UTC+8) ===")
    total = _empty_bucket()
    for day in sorted(daily):
        b = daily[day]
        for k in total:
            total[k] += b[k]
        unc = b["inp"] - b["cached"]
        pct = (b["cached"] / b["inp"] * 100.0) if b["inp"] else 0.0
        print(
            f"  {day} | calls={b['calls']:4d} | inp={b['inp']:12,} | "
            f"cached={pct:4.1f}% | uncached={unc:9,} | out={b['out']:7,} | compact={b['compact']}"
        )

    t_unc = total["inp"] - total["cached"]
    t_pct = (total["cached"] / total["inp"] * 100.0) if total["inp"] else 0.0
    print(
        f"  {'TOTAL':10s} | calls={total['calls']:4d} | inp={total['inp']:12,} | "
        f"cached={t_pct:4.1f}% | uncached={t_unc:9,} | out={total['out']:7,} | compact={compact_total}"
    )

    if args.top > 0 and turns:
        turns.sort(key=lambda x: (x["inp"] - x["cached"]) + x["out"], reverse=True)
        print(f"\n=== Top {min(args.top, len(turns))} Turns (by uncached + output) ===")
        for item in turns[: args.top]:
            unc = item["inp"] - item["cached"]
            print(
                f"  {item['ts']} | calls={item['calls']:3d} | unc={unc:8,} | "
                f"out={item['out']:6,} | {item['prompt']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
