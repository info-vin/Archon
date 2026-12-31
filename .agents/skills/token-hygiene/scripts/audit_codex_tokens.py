#!/usr/bin/env python3
"""Read-only auditor for Codex CLI rollout JSONL token usage and rate limits."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TZ_UTC8 = timezone(timedelta(hours=8))
DEFAULT_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
AUTO_REVIEW_PREFIX = "The following is the Codex agent history"


def _fmt_ts(ts: str, fmt: str = "%m/%d %H:%M") -> str:
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ_UTC8).strftime(fmt)
    except ValueError:
        return ts


def _parse_dt(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ_UTC8)
    except ValueError:
        return None


def _is_boilerplate_user_msg(text: str) -> bool:
    return text.startswith("<external_ide_context>") or text.startswith("# AGENTS.md")


def _empty_bucket() -> dict[str, int]:
    return {"calls": 0, "inp": 0, "cached": 0, "out": 0, "compact": 0}


def _short_model(model: str) -> str:
    return model.replace("codex-auto-review", "auto-review").replace("gpt-6.3-astra", "6.3-astra")


def scan_rollouts(
    sessions_dir: Path,
    days: int | None,
) -> tuple[
    dict[str, dict[str, int]],
    dict[tuple[str, str], dict[str, int]],
    dict[str, list[tuple[datetime, float | None, float | None]]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    int,
]:
    cutoff_day: str | None = None
    if days is not None and days > 0:
        cutoff_day = (datetime.now(TZ_UTC8) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    daily: dict[str, dict[str, int]] = {}
    daily_by_model: dict[tuple[str, str], dict[str, int]] = {}
    rate_limits: dict[str, list[tuple[datetime, float | None, float | None]]] = {}
    turns: list[dict[str, Any]] = []
    sessions: list[dict[str, Any]] = []
    compact_total = 0

    for path in sorted(sessions_dir.rglob("*.jsonl")):
        model = "unknown"
        cur_turn: dict[str, Any] | None = None
        sess_calls = 0
        sess_user_turns = 0
        sess_inp = 0
        sess_cached = 0
        sess_compact = 0
        sess_first_ts = ""
        sess_last_ts = ""
        sess_in_range = False

        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue

                ts = str(obj.get("timestamp") or "")
                dt = _parse_dt(ts)
                day = dt.strftime("%Y-%m-%d") if dt else None
                in_range = cutoff_day is None or (day is not None and day >= cutoff_day)

                t = obj.get("type")
                payload = obj.get("payload")
                if not isinstance(payload, dict):
                    payload = {}

                if t == "session_meta" and payload.get("model"):
                    model = str(payload["model"])
                elif t == "turn_context" and payload.get("model"):
                    model = str(payload["model"])
                elif t == "compacted":
                    sess_compact += 1
                    if in_range:
                        compact_total += 1
                        if day:
                            daily.setdefault(day, _empty_bucket())["compact"] += 1
                            daily_by_model.setdefault((day, model), _empty_bucket())["compact"] += 1
                elif t == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
                    content = payload.get("content") or []
                    text = "\n".join(
                        c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)
                    ).strip()
                    if text and not _is_boilerplate_user_msg(text):
                        sess_user_turns += 1
                        if cur_turn is not None:
                            turns.append(cur_turn)
                        prompt = "[auto-review replay]" if text.startswith(AUTO_REVIEW_PREFIX) else text.replace("\n", " ")[:60]
                        cur_turn = (
                            {
                                "ts": _fmt_ts(ts),
                                "day": day,
                                "model": model,
                                "calls": 0,
                                "inp": 0,
                                "cached": 0,
                                "out": 0,
                                "prompt": prompt,
                            }
                            if in_range
                            else None
                        )
                elif t == "event_msg" and payload.get("type") == "token_count":
                    if ts:
                        if not sess_first_ts:
                            sess_first_ts = ts
                        sess_last_ts = ts
                    if in_range:
                        sess_in_range = True

                    rl = payload.get("rate_limits")
                    if in_range and day and dt and isinstance(rl, dict):
                        primary = rl.get("primary") if isinstance(rl.get("primary"), dict) else {}
                        secondary = rl.get("secondary") if isinstance(rl.get("secondary"), dict) else {}
                        p_pct = float(primary["used_percent"]) if primary.get("used_percent") is not None else None
                        s_pct = float(secondary["used_percent"]) if secondary.get("used_percent") is not None else None
                        rate_limits.setdefault(day, []).append((dt, p_pct, s_pct))

                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    lu = info.get("last_token_usage")
                    if not isinstance(lu, dict):
                        continue
                    inp = int(lu.get("input_tokens") or 0)
                    cached = int(lu.get("cached_input_tokens") or 0)
                    out = int(lu.get("output_tokens") or 0)

                    sess_calls += 1
                    sess_inp += inp
                    sess_cached += cached

                    if in_range and day:
                        for bucket in (
                            daily.setdefault(day, _empty_bucket()),
                            daily_by_model.setdefault((day, model), _empty_bucket()),
                        ):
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
        if sess_in_range and sess_calls > 0:
            sessions.append(
                {
                    "start": _fmt_ts(sess_first_ts),
                    "end": _fmt_ts(sess_last_ts, "%H:%M"),
                    "model": model,
                    "calls": sess_calls,
                    "user_turns": sess_user_turns,
                    "inp": sess_inp,
                    "cached": sess_cached,
                    "compact": sess_compact,
                    "file": path.name,
                }
            )

    return daily, daily_by_model, rate_limits, turns, sessions, compact_total


def _print_row(label: str, b: dict[str, int]) -> None:
    unc = b["inp"] - b["cached"]
    pct = (b["cached"] / b["inp"] * 100.0) if b["inp"] else 0.0
    print(
        f"  {label} | calls={b['calls']:4d} | inp={b['inp']:12,} | "
        f"cached={pct:4.1f}% | uncached={unc:9,} | out={b['out']:7,} | compact={b['compact']}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of Codex rollout JSONL token usage.")
    parser.add_argument("--sessions-dir", type=Path, default=DEFAULT_SESSIONS_DIR, help="Path to ~/.codex/sessions")
    parser.add_argument("--days", type=int, default=7, help="Include last N calendar days (0 for all)")
    parser.add_argument("--top", type=int, default=10, help="Show top N most expensive user turns")
    parser.add_argument("--warn-calls", type=int, default=150, help="Warn on sessions exceeding N calls")
    args = parser.parse_args()

    if not args.sessions_dir.exists():
        print(f"ERROR: sessions directory not found: {args.sessions_dir}")
        return 1

    days_arg = args.days if args.days > 0 else None
    daily, daily_by_model, rate_limits, turns, sessions, compact_total = scan_rollouts(args.sessions_dir, days_arg)

    print("=== Codex Daily Token Usage (UTC+8) ===")
    total = _empty_bucket()
    for day in sorted(daily):
        b = daily[day]
        for k in total:
            total[k] += b[k]
        _print_row(f"{day:10s}", b)
    t_unc = total["inp"] - total["cached"]
    t_pct = (total["cached"] / total["inp"] * 100.0) if total["inp"] else 0.0
    print(
        f"  {'TOTAL':10s} | calls={total['calls']:4d} | inp={total['inp']:12,} | "
        f"cached={t_pct:4.1f}% | uncached={t_unc:9,} | out={total['out']:7,} | compact={compact_total}"
    )

    if daily_by_model:
        print("\n=== Daily Usage by Model (with auto-review uncached share) ===")
        for day, model in sorted(daily_by_model):
            b = daily_by_model[(day, model)]
            day_tot_unc = daily[day]["inp"] - daily[day]["cached"]
            unc = b["inp"] - b["cached"]
            share = f" ({unc / day_tot_unc * 100.0:4.1f}%)" if model == "codex-auto-review" and day_tot_unc else ""
            _print_row(f"{day} | {model:18s}", b)
            if share:
                print(f"             -> codex-auto-review share of {day} uncached:{share}")

    if rate_limits:
        print("\n=== Daily Rate Limits (5h / 7d) ===")
        for day in sorted(rate_limits):
            recs = sorted(rate_limits[day], key=lambda item: item[0])
            p_vals = [p for _, p, _ in recs if p is not None]
            s_vals = [s for _, _, s in recs if s is not None]
            p_str = f"{min(p_vals):.0f}%->{max(p_vals):.0f}%" if p_vals else "n/a"
            s_str = f"{min(s_vals):.0f}%->{max(s_vals):.0f}%" if s_vals else "n/a"
            resets = sum(
                1
                for i in range(1, len(recs))
                if recs[i][1] is not None and recs[i - 1][1] is not None and recs[i][1] < recs[i - 1][1] - 5.0
            )
            hit_cap = " [HIT 100%]" if p_vals and max(p_vals) >= 100.0 else ""
            print(f"  {day} | 5h={p_str:9s} resets={resets}{hit_cap} | 7d={s_str}")

    long_sessions = [s for s in sessions if s["calls"] > args.warn_calls]
    if long_sessions:
        long_sessions.sort(key=lambda s: s["calls"], reverse=True)
        print(f"\n=== Long Sessions (calls > {args.warn_calls}) ===")
        for s in long_sessions:
            pct = (s["cached"] / s["inp"] * 100.0) if s["inp"] else 0.0
            print(
                f"  {s['start']}->{s['end']} | {_short_model(s['model']):11s} | "
                f"calls={s['calls']:3d} u={s['user_turns']:2d} | inp={s['inp']:11,} ({pct:4.1f}%) cmp={s['compact']}"
            )

    if args.top > 0 and turns:
        turns.sort(key=lambda x: (x["inp"] - x["cached"]) + x["out"], reverse=True)
        print(f"\n=== Top {min(args.top, len(turns))} Turns (by uncached + output) ===")
        for item in turns[: args.top]:
            unc = item["inp"] - item["cached"]
            print(
                f"  {item['ts']} | {_short_model(item['model']):11s} | calls={item['calls']:3d} | "
                f"unc={unc:8,} | out={item['out']:6,} | {item['prompt']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
