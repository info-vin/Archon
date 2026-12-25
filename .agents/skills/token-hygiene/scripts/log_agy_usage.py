#!/usr/bin/env python3
"""Extract explicit usage/token metadata from `agy --output-format stream-json` into a JSONL log."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_OUT = Path.home() / ".gemini" / "antigravity-cli" / "usage_log.jsonl"
USAGE_KEYS = ("usage", "token_usage", "tokenUsage", "usageMetadata", "usage_metadata")


def _find_usage(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    for key in USAGE_KEYS:
        val = obj.get(key)
        if isinstance(val, dict) and val:
            return val
    for val in obj.values():
        found = _find_usage(val)
        if found is not None:
            return found
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Append agy stream-json usage metadata to a JSONL log.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output JSONL path")
    parser.add_argument("--label", default="", help="Optional task label (e.g. P2.1-B)")
    parser.add_argument("--input", type=Path, default=None, help="Read from file instead of stdin")
    parser.add_argument("--passthrough", action="store_true", help="Echo input lines to stdout")
    args = parser.parse_args()

    stream = args.input.open("r", encoding="utf-8") if args.input else sys.stdin
    conversation_id: str | None = None
    model: str | None = None
    status: str | None = None
    last_usage: dict[str, Any] | None = None
    events = 0

    try:
        for line in stream:
            if args.passthrough:
                sys.stdout.write(line)
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            events += 1
            cid = obj.get("conversation_id") or obj.get("conversationId")
            if isinstance(cid, str) and cid:
                conversation_id = cid
            mdl = obj.get("model")
            if isinstance(mdl, str) and mdl:
                model = mdl
            st = obj.get("status")
            if isinstance(st, str) and st:
                status = st
            found = _find_usage(obj)
            if found is not None:
                last_usage = found
    finally:
        if args.input:
            stream.close()

    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "label": args.label,
        "conversation_id": conversation_id,
        "model": model,
        "status": status,
        "json_events": events,
        "usage_present": last_usage is not None,
        "usage": last_usage,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a", encoding="utf-8") as out_fh:
        out_fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(json.dumps(record, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
