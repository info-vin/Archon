import argparse
import asyncio
import html
import importlib
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from dotenv import load_dotenv

# Load environment variables from host .env or python/.env
for p in [".env", "python/.env", "../.env", "../python/.env"]:
    if os.path.exists(p):
        load_dotenv(p)

# --- Physical Environment Realignment (Phase 4.6.39 / 5.1.7) ---
# Align PYTHONPATH dynamically for both Docker (/app) and Host (local workspace)
for p in ["/app", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "python")), os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))]:
    if p not in sys.path:
        sys.path.insert(0, p)

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402
from supabase import Client  # noqa: E402

# Reuse official services (No Reinventing Wheels)
from src.server.config.model_ssot import SYSTEM_MODELS  # noqa: E402
from src.server.schemas.settings import NetworkConfig  # noqa: E402
from src.server.services import credential_service  # noqa: E402
from src.server.services.client_manager import get_supabase_client  # noqa: E402
from src.server.services.prompt_service import prompt_service  # noqa: E402
from src.server.services.settings_service import load_settings_model  # noqa: E402

_PUBLIC_SMOKE_ROUTES: tuple[tuple[str, str], ...] = (
    ("/#/landing", "Archon"),
    ("/#/solutions", "Smart Manufacturing Solutions"),
    ("/#/blog", "Blog"),
    ("/#/game/card-battler", "Archon: AI 導入決策沙盤"),
)


def parse_args():
    parser = argparse.ArgumentParser(description="Digital Twin Scout v39.1 - 503 Resistant")
    parser.add_argument("--headless", type=str, default="true")
    parser.add_argument("--mode", type=str, default="audit", choices=["audit", "action", "fanout", "smoke"])
    parser.add_argument("--local-report", action="store_true", help="Audit only: skip database logging and Telegram")
    parser.add_argument("--public-only", action="store_true", help="Smoke without database or notifications")
    parser.add_argument("--record", type=str, default="false", choices=["true", "false"])
    parser.add_argument("--scenario", type=str, default="", help="Path to YAML scenario file")
    return parser.parse_args()

def limit_diagnostic_capacity(directory="./.twin/diagnostics", max_files=10):
    """Metabolism mechanism: prevent disk bloat while locking mismatch reports."""
    if not os.path.exists(directory):
        return
    all_files = [os.path.join(directory, f) for f in os.listdir(directory) if os.path.isfile(os.path.join(directory, f))]
    if len(all_files) <= max_files:
        return

    removable_files = []
    for f in all_files:
        try:
            with open(f) as content:
                text = content.read()
                if "PARITY_MISMATCH" in text or "WORKFLOW_FAILURE" in text:
                    continue
            removable_files.append(f)
        except Exception:
            removable_files.append(f)

    removable_files.sort(key=os.path.getmtime)
    excess = len(all_files) - max_files
    deleted = 0
    for f in removable_files:
        if deleted >= excess:
            break
        try:
            os.remove(f)
            deleted += 1
        except Exception:
            pass
    print(f"♻️ [Metabolism] Cleaned {deleted} old reports.")

async def initialize_services():
    """Ensure services are ready for standalone execution (Pattern 0413)."""
    try:
        await credential_service.initialize_credentials()
        await prompt_service.load_prompts()
        print("✅ [Scout] Core Services Initialized.")
        return True
    except Exception as e:
        print(f"❌ [Scout] Service Initialization Failed: {e}")
        return False

@dataclass(frozen=True)
class Verdict:
    passed: bool
    detail: str

    @property
    def status(self):
        return "WORKFLOW_SUCCESS" if self.passed else "WORKFLOW_FAILURE"


def aggregate(required, results):
    expected = set(required)
    missing = expected - results.keys()
    complete = bool(expected) and len(required) == len(expected) and expected == results.keys()
    detail = "\n".join(f"{name}: {r.status} {r.detail}" for name, r in results.items())
    if not complete:
        detail += f"\nIncomplete roster: missing={sorted(missing)}, unexpected={sorted(results.keys()-expected)}"
    return Verdict(complete and all(r.passed for r in results.values()), detail)


def verify_agent_account_non_interactive(
    email: str, *, db=None, expected_role: str = "system_admin"
) -> Verdict:
    """Verify an AI agent profile exists with expected role, stays excluded from Auth, and has valid tasks."""
    client = db if db is not None else get_supabase_client()
    try:
        rows = client.table("profiles").select("id, role").eq("email", email).execute().data or []
    except Exception as exc:
        return Verdict(False, f"role=AGENT stage=profile_lookup error={type(exc).__name__}: {_sanitize_error_text(str(exc), 120)}")
    if len(rows) != 1:
        return Verdict(False, f"role=AGENT stage=profile_lookup expected=1 observed={len(rows)}")
    profile_id = rows[0].get("id")
    if not profile_id:
        return Verdict(False, "role=AGENT stage=profile_lookup error=missing_profile_id")
    actual_role = str(rows[0].get("role") or "").strip().lower()
    if actual_role != expected_role.strip().lower():
        return Verdict(
            False,
            f"role=AGENT stage=role_check expected={expected_role} observed={actual_role or 'missing'}",
        )

    try:
        auth_res = client.auth.admin.get_user_by_id(profile_id)
        if getattr(auth_res, "user", None) is not None:
            return Verdict(
                False,
                "role=AGENT stage=auth_exclusion expected=absent_from_auth observed=present_in_auth",
            )
        return Verdict(False, "role=AGENT stage=auth_exclusion error=unexpected_empty_auth_response")
    except Exception as exc:
        msg = str(exc).lower()
        if "not found" not in msg:
            return Verdict(
                False,
                f"role=AGENT stage=auth_exclusion error={type(exc).__name__}: {_sanitize_error_text(str(exc), 120)}",
            )

    try:
        count = (
            client.table("archon_tasks")
            .select("id", count="exact")
            .eq("assignee_id", profile_id)
            .limit(1)
            .execute()
            .count
        )
    except Exception as exc:
        return Verdict(False, f"role=AGENT stage=tasks_reconcile error={type(exc).__name__}: {_sanitize_error_text(str(exc), 120)}")
    if type(count) is not int or count < 0:
        return Verdict(False, f"role=AGENT stage=tasks_reconcile error=invalid_count observed={count}")
    return Verdict(True, f"role=AGENT profile_exists=True profile_role={actual_role} auth_excluded=True tasks={count}")


_OVERVIEW_REQUIRED_FIELDS = ("status", "rag", "errors_24h", "active_agents", "cost_24h", "timestamp")


def reconcile_system_overview_response(
    status_code: int,
    payload: object,
    *,
    expected_agent_ids: set[str],
    dom_registered_text: str,
    dom_active_count: int | None = None,
) -> Verdict:
    """Reconcile browser /api/stats/system-overview response against Agent Registry SSOT and DOM."""
    import re

    if status_code != 200:
        return Verdict(False, f"stage=overview_http http_{status_code} expected=200")
    if not isinstance(payload, dict):
        return Verdict(False, "stage=overview_schema error=non_dict_payload")
    missing = [k for k in _OVERVIEW_REQUIRED_FIELDS if k not in payload]
    if missing:
        return Verdict(False, f"stage=overview_schema missing_fields={missing}")
    biz_status = str(payload.get("status") or "").strip().lower()
    if biz_status not in ("healthy", "degraded") or payload.get("error"):
        return Verdict(
            False,
            f"stage=overview_status invalid_status={biz_status or 'empty'} error={payload.get('error')}",
        )
    agents = payload.get("active_agents")
    if not isinstance(agents, list) or not all(
        isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"].strip() and isinstance(a.get("status"), str)
        for a in agents
    ):
        return Verdict(False, "stage=overview_schema error=invalid_active_agents")
    id_list = [str(a["id"]).strip() for a in agents]
    actual_ids = set(id_list)
    if len(id_list) != len(actual_ids):
        return Verdict(False, f"stage=overview_ids duplicate_agent_ids total={len(id_list)} unique={len(actual_ids)}")
    if actual_ids != set(expected_agent_ids):
        return Verdict(
            False,
            f"stage=overview_ids agent_id_mismatch expected={sorted(expected_agent_ids)} actual={sorted(actual_ids)}",
        )
    match = re.search(r"\b(\d+)\s+registered system entities\b", dom_registered_text.strip())
    if not match:
        return Verdict(False, f"stage=overview_dom error=unparsed_dom_text observed={dom_registered_text!r}")
    dom_count = int(match.group(1))
    if dom_count != len(actual_ids):
        return Verdict(
            False,
            f"stage=overview_dom dom_count_mismatch expected={len(actual_ids)} observed={dom_count}",
        )
    active_count = sum(1 for a in agents if str(a.get("status")).strip().lower() == "active")
    if dom_active_count is None or isinstance(dom_active_count, bool) or not isinstance(dom_active_count, int) or dom_active_count < 0:
        return Verdict(
            False,
            f"stage=overview_dom missing_dom_active_count expected={active_count} observed={dom_active_count}",
        )
    if dom_active_count != active_count:
        return Verdict(
            False,
            f"stage=overview_dom dom_active_mismatch expected={active_count} observed={dom_active_count}",
        )
    return Verdict(
        True,
        f"status={biz_status} registered={len(actual_ids)} active={active_count} ids_match=True",
    )


def reconcile_pipeline_response(
    status_code: int,
    payload: object,
    *,
    status_filter: str,
    db_expected_count: int,
    dom_count: int,
    role_scope_ok: bool,
    expected_ids: set[str] | None = None,
    expected_statuses: dict[str, str] | None = None,
) -> Verdict:
    """Reconcile browser /api/marketing/leads or /api/blogs response against DB and DOM."""
    if status_code != 200:
        return Verdict(False, f"stage=pipeline_http http_{status_code} expected=200")
    if not isinstance(payload, list):
        return Verdict(False, "stage=pipeline_schema error=non_list_payload")
    raw_ids: list[str] = []
    actual_statuses: dict[str, str] = {}
    for row in payload:
        if not isinstance(row, dict):
            return Verdict(False, "stage=pipeline_schema error=non_dict_row")
        rid = row.get("id")
        if not isinstance(rid, str) or not rid.strip():
            return Verdict(False, "stage=pipeline_schema error=missing_or_invalid_id")
        rid_clean = rid.strip()
        raw_ids.append(rid_clean)
        if expected_statuses is not None:
            rstatus = row.get("status")
            if not isinstance(rstatus, str) or not rstatus.strip():
                return Verdict(False, "stage=pipeline_schema error=missing_or_invalid_status")
            actual_statuses[rid_clean] = rstatus.strip().lower()
    unique_ids = set(raw_ids)
    if len(raw_ids) != len(unique_ids):
        return Verdict(
            False,
            f"stage=pipeline_ids duplicate_ids total={len(raw_ids)} unique={len(unique_ids)}",
        )
    if not role_scope_ok:
        return Verdict(False, "stage=pipeline_scope role_scope_mismatch")
    if expected_ids is not None and unique_ids != set(expected_ids):
        return Verdict(
            False,
            f"stage=pipeline_ids id_set_mismatch expected={sorted(expected_ids)} actual={sorted(unique_ids)}",
        )
    if expected_statuses is not None:
        norm_expected = {str(k).strip(): str(v).strip().lower() for k, v in expected_statuses.items()}
        if actual_statuses != norm_expected:
            return Verdict(
                False,
                f"stage=pipeline_status status_map_mismatch expected={norm_expected} actual={actual_statuses}",
            )
    if len(payload) == 0 and db_expected_count > 0:
        return Verdict(False, f"stage=pipeline_data api_empty_db_nonempty db={db_expected_count}")
    api_count = sum(
        1 for row in payload
        if str(row.get("status") or "").strip().lower() == status_filter.strip().lower()
    )
    if api_count != db_expected_count or dom_count != api_count:
        return Verdict(
            False,
            f"stage=pipeline_count count_mismatch api={api_count} db={db_expected_count} dom={dom_count}",
        )
    return Verdict(True, f"status={status_filter} count={api_count} scope_ok=True")


async def finish(result, filename, *, local_report=False):
    report = f"# {result.status}\n\n{result.detail}\n"
    path = Path(".twin/diagnostics") / f"{filename}_{datetime.now():%Y%m%d_%H%M%S_%f}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    print(path, report)
    if not local_report:
        await log_twin_diagnosis(report, result.status)
    if not result.passed:
        raise SystemExit(1)


TRACKED_AUDIT_PATHS: tuple[str, ...] = (
    "/api/stats/system-overview",
    "/api/marketing/leads",
    "/api/blogs",
)


def _classify_request_url(url: str) -> tuple[str, str, str] | None:
    """Classify Supabase Auth/REST, SSE, and Archon REST URLs with sanitized host and path."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "unknown").lower()
    path = parsed.path or "/"
    if path.startswith("/api/sse/"):
        return ("sse", host, path)
    if path.startswith("/auth/v1/"):
        return ("supabase_auth", host, path)
    if path.startswith("/rest/v1/"):
        return ("supabase_rest", host, path)
    if path.startswith("/api/"):
        return ("archon_api", host, path)
    return None


def _extract_timing(req) -> dict[str, int]:
    """Extract non-negative browser timing deltas (ms) from Playwright request.timing."""
    raw = getattr(req, "timing", None)
    if not isinstance(raw, dict):
        return {}
    result: dict[str, int] = {}

    def delta(key: str, start_k: str, end_k: str) -> None:
        s, e = raw.get(start_k, -1), raw.get(end_k, -1)
        if isinstance(s, (int, float)) and isinstance(e, (int, float)) and s >= 0 and e >= s:
            result[key] = int(e - s)

    delta("dns_ms", "domainLookupStart", "domainLookupEnd")
    delta("connect_ms", "connectStart", "connectEnd")
    delta("ssl_ms", "secureConnectionStart", "connectEnd")
    delta("wait_ms", "requestStart", "responseStart")
    delta("download_ms", "responseStart", "responseEnd")
    return result


def _sanitize_error_text(text: str, limit: int = 120) -> str:
    """Strip query strings, bearer tokens, and cookies from error diagnostics."""
    import re
    cleaned = re.sub(r"https?://\S+", lambda m: urlsplit(m.group(0)).path or "/", str(text))
    cleaned = re.sub(r"(?i)(bearer|token|password|apikey|cookie)\s*[:=]\s*\S+", r"\1=<redacted>", cleaned)
    return cleaned[:limit]


def _safe_route(url: str) -> str:
    parsed = urlsplit(url)
    return parsed.fragment or parsed.path or "/"


def _git_short_sha() -> str:
    import subprocess
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return out or "UNKNOWN"
    except Exception:
        return "UNKNOWN"


def _git_dirty_state() -> bool | None:
    import subprocess
    try:
        out = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return bool(out.strip())
    except Exception:
        return None


def _file_sha256_short(path: Path | None = None) -> str:
    import hashlib
    target = path or Path(__file__)
    try:
        return hashlib.sha256(target.read_bytes()).hexdigest()[:12]
    except Exception:
        return "UNKNOWN"


def _fetch_json_or_text(url: str, timeout: int = 8) -> tuple[int | None, str]:
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return None, ""


def probe_versions(
    frontend_url: str,
    api_url: str,
    *,
    expected_frontend_sha: str | None = None,
    expected_api_sha: str | None = None,
    fetcher=_fetch_json_or_text,
    scout_sha: str | None = None,
    git_dirty: bool | None = None,
    scout_digest: str | None = None,
    require_expected: bool = False,
) -> dict[str, object]:
    """Identify deployed frontend/API versions and local code digest without guessing."""
    import json
    import re

    scout = scout_sha if scout_sha is not None else _git_short_sha()
    dirty = _git_dirty_state() if git_dirty is None else git_dirty
    digest = scout_digest if scout_digest is not None else _file_sha256_short()
    fe_sha = "UNKNOWN"
    fe_status, fe_body = fetcher(f"{frontend_url.rstrip('/')}/version.json")
    if fe_status == 200 and fe_body:
        try:
            payload = json.loads(fe_body)
            if isinstance(payload, dict):
                fe_sha = str(payload.get("git_sha") or payload.get("commit_sha") or payload.get("sha") or "UNKNOWN").strip() or "UNKNOWN"
        except Exception:
            fe_sha = "UNKNOWN"
    if fe_sha == "UNKNOWN":
        html_status, html_body = fetcher(f"{frontend_url.rstrip('/')}/")
        if html_status == 200 and html_body:
            match = re.search(r'<meta[^>]+name=["\']archon-build-sha["\'][^>]+content=["\']([^"\']+)["\']', html_body)
            if match:
                fe_sha = match.group(1).strip() or "UNKNOWN"

    api_sha = "UNKNOWN"
    api_status, api_body = fetcher(f"{api_url.rstrip('/')}/health")
    if api_status == 200 and api_body:
        try:
            payload = json.loads(api_body)
            if isinstance(payload, dict):
                api_sha = str(
                    payload.get("git_sha")
                    or payload.get("commit_sha")
                    or payload.get("build_sha")
                    or "UNKNOWN"
                ).strip() or "UNKNOWN"
        except Exception:
            api_sha = "UNKNOWN"

    sha_pattern = re.compile(r"^[0-9a-fA-F]{7,40}$")

    def _validate_component_sha(label: str, actual: str, expected: str | None) -> None:
        actual_clean = actual.strip()
        expected_clean = expected.strip() if expected else None
        if expected_clean:
            if not sha_pattern.match(expected_clean):
                mismatches.append(f"{label}_expected_sha_invalid(expected={expected_clean})")
                return
            if actual_clean == "UNKNOWN":
                mismatches.append(f"{label}_sha_unknown")
                return
            if not sha_pattern.match(actual_clean):
                mismatches.append(f"{label}_sha_invalid(actual={actual_clean})")
                return
            if not actual_clean.lower().startswith(expected_clean.lower()) and not expected_clean.lower().startswith(actual_clean.lower()):
                mismatches.append(f"{label}_sha_mismatch(expected={expected_clean}, actual={actual_clean})")
            return
        if actual_clean == "UNKNOWN":
            mismatches.append(f"{label}_sha_unknown")
        elif not sha_pattern.match(actual_clean):
            mismatches.append(f"{label}_sha_invalid(actual={actual_clean})")
        elif require_expected:
            mismatches.append(f"expected_{label}_sha_missing")

    mismatches: list[str] = []
    _validate_component_sha("frontend", fe_sha, expected_frontend_sha)
    _validate_component_sha("api", api_sha, expected_api_sha)

    return {
        "scout_sha": scout,
        "git_dirty": dirty,
        "scout_digest": digest,
        "frontend_url": frontend_url.rstrip("/"),
        "frontend_sha": fe_sha,
        "expected_frontend_sha": expected_frontend_sha or "",
        "api_url": api_url.rstrip("/"),
        "api_sha": api_sha,
        "expected_api_sha": expected_api_sha or "",
        "version_ok": len(mismatches) == 0,
        "version_issues": mismatches,
    }


def format_version_header(version_info: dict[str, object]) -> str:
    issues = version_info.get("version_issues") or []
    dirty = version_info.get("git_dirty")
    dirty_label = "UNKNOWN" if dirty is None else str(bool(dirty)).lower()
    status = "VERIFIED" if version_info.get("version_ok") else f"UNVERIFIED ({', '.join(str(x) for x in issues)})"
    return (
        f"Versions: scout={version_info.get('scout_sha')} "
        f"dirty={dirty_label} digest={version_info.get('scout_digest')} "
        f"frontend={version_info.get('frontend_sha')} ({version_info.get('frontend_url')}) "
        f"api={version_info.get('api_sha')} ({version_info.get('api_url')}) "
        f"status={status}"
    )


class PageObserver:
    """Single listener tracking sanitized REST & SSE lifecycles with browser timings."""

    def __init__(self, page):
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.events: list[dict[str, object]] = []
        self.sse_events: list[dict[str, object]] = []
        self.sse_aborted: list[str] = []
        self.sse_welcome_seen: bool = False
        self.pending: dict[int, dict[str, object]] = {}
        self.sse_pending: dict[int, dict[str, object]] = {}
        self.api_errors: list[str] = []
        self.aborted_requests: list[str] = []
        self._last_by_path: dict[str, str] = {}

        page.on("console", self._on_console)
        page.on("pageerror", lambda exc: self.page_errors.append(_sanitize_error_text(str(exc), 160)))
        page.on("request", self._on_request)
        page.on("response", self._on_response)
        page.on("requestfinished", self._on_request_finished)
        page.on("requestfailed", self._on_request_failed)

    def _on_console(self, msg):
        text = getattr(msg, "text", None) or ""
        if "SSE Welcome" in str(text):
            self.sse_welcome_seen = True
        if msg.type == "error":
            self.console_errors.append(_sanitize_error_text(str(text or "console error"), 160))

    def _on_request(self, req):
        classified = _classify_request_url(getattr(req, "url", ""))
        if classified is None:
            return
        source, host, path = classified
        method = str(getattr(req, "method", "GET")).upper()
        rtype = str(getattr(req, "resource_type", "unknown"))
        entry = {
            "source": source,
            "host": host,
            "method": method,
            "path": path,
            "resource_type": rtype,
            "started_at": time.monotonic(),
            "headers_ms": None,
            "status": None,
        }
        if source == "sse":
            self.sse_pending[id(req)] = entry
            return
        self.pending[id(req)] = entry
        self._last_by_path[path] = "PENDING"

    def _lookup_entry(self, req_or_resp, *, is_response: bool, pop: bool):
        req = getattr(req_or_resp, "request", None) if is_response else req_or_resp
        key = id(req) if req is not None else -1
        url = getattr(req_or_resp, "url", "") or (getattr(req, "url", "") if req is not None else "")
        classified = _classify_request_url(url)
        if classified is None:
            return None, req, 0
        source, host, path = classified
        store = self.sse_pending if source == "sse" else self.pending
        entry = store.pop(key, None) if pop else store.get(key)
        if entry is not None:
            elapsed_ms = max(0, int((time.monotonic() - float(entry["started_at"])) * 1000))
            return entry, req, elapsed_ms
        method = str(getattr(req, "method", "GET")).upper() if req is not None else "GET"
        rtype = str(getattr(req, "resource_type", "unknown")) if req is not None else "unknown"
        fallback = {
            "source": source,
            "host": host,
            "method": method,
            "path": path,
            "resource_type": rtype,
            "headers_ms": None,
            "status": None,
        }
        return fallback, req, 0

    def _on_response(self, response):
        entry, raw_req, elapsed_ms = self._lookup_entry(response, is_response=True, pop=False)
        if entry is None:
            return
        status = int(getattr(response, "status", 0))
        entry["headers_ms"] = elapsed_ms
        entry["status"] = status
        if entry["source"] == "sse":
            self.sse_events.append({
                "host": entry["host"],
                "method": entry["method"],
                "path": entry["path"],
                "resource_type": entry["resource_type"],
                "status": status,
                "headers_ms": elapsed_ms,
                "state": "OPEN" if status < 400 else "FAILED",
            })
            if status >= 400:
                self.api_errors.append(f"sse@{entry['host']}:{entry['method']} {status} {entry['path']} ({elapsed_ms}ms)")
            return
        state = "FAILED" if status >= 400 else "SUCCEEDED"
        self._last_by_path[str(entry["path"])] = state
        event = {
            "req_key": id(raw_req) if raw_req is not None else -1,
            "source": entry["source"],
            "host": entry["host"],
            "method": entry["method"],
            "path": entry["path"],
            "resource_type": entry["resource_type"],
            "status": status,
            "duration_ms": elapsed_ms,
            "headers_ms": elapsed_ms,
            "state": state,
            "error_class": f"HTTP_{status}" if status >= 400 else "",
            "timing": {},
        }
        self.events.append(event)
        if status >= 400:
            self.api_errors.append(
                f"{entry['source']}@{entry['host']}:{entry['method']} {status} {entry['path']} ({elapsed_ms}ms)"
            )

    def _on_request_finished(self, req):
        entry, raw_req, elapsed_ms = self._lookup_entry(req, is_response=False, pop=True)
        if entry is None:
            return
        timing = _extract_timing(raw_req)
        if entry["source"] == "sse":
            self.sse_events.append({
                "host": entry["host"],
                "method": entry["method"],
                "path": entry["path"],
                "resource_type": entry["resource_type"],
                "status": entry.get("status"),
                "finished_ms": elapsed_ms,
                "state": "FINISHED",
                "timing": timing,
            })
            return
        raw_key = id(raw_req) if raw_req is not None else -1
        target = next(
            (ev for ev in reversed(self.events) if raw_key != -1 and ev.get("req_key") == raw_key and "finished_ms" not in ev),
            None,
        )
        if target is None:
            target = next(
                (
                    ev for ev in reversed(self.events)
                    if "finished_ms" not in ev
                    and ev["path"] == entry["path"]
                    and ev["host"] == entry["host"]
                    and ev["method"] == entry["method"]
                ),
                None,
            )
        if target is not None:
            target["duration_ms"] = elapsed_ms
            target["finished_ms"] = elapsed_ms
            target["timing"] = timing

    def _on_request_failed(self, req):
        entry, raw_req, elapsed_ms = self._lookup_entry(req, is_response=False, pop=True)
        if entry is None:
            return
        failure = str(getattr(raw_req, "failure", None) or "unknown")
        is_aborted = failure == "net::ERR_ABORTED" or "ABORTED" in failure.upper()
        state = "ABORTED" if is_aborted else "FAILED"
        timing = _extract_timing(raw_req)
        if entry["source"] == "sse":
            label = f"sse@{entry['host']}:{entry['method']} {state} {entry['path']} ({elapsed_ms}ms)"
            if is_aborted:
                self.sse_aborted.append(label)
            else:
                self.api_errors.append(f"{label} [{_sanitize_error_text(failure, 60)}]")
            self.sse_events.append({
                "host": entry["host"],
                "method": entry["method"],
                "path": entry["path"],
                "resource_type": entry["resource_type"],
                "status": entry.get("status"),
                "duration_ms": elapsed_ms,
                "state": state,
                "timing": timing,
            })
            return
        self._last_by_path[str(entry["path"])] = "FAILED"
        event = {
            "req_key": id(raw_req) if raw_req is not None else -1,
            "source": entry["source"],
            "host": entry["host"],
            "method": entry["method"],
            "path": entry["path"],
            "resource_type": entry["resource_type"],
            "status": None,
            "duration_ms": elapsed_ms,
            "state": state,
            "error_class": _sanitize_error_text(failure, 60),
            "timing": timing,
        }
        self.events.append(event)
        if is_aborted:
            self.aborted_requests.append(
                f"{entry['source']}@{entry['host']}:{entry['method']} ABORTED {entry['path']} ({elapsed_ms}ms)"
            )
        else:
            self.api_errors.append(
                f"{entry['source']}@{entry['host']}:{entry['method']} FAILED "
                f"{entry['path']} ({elapsed_ms}ms, {event['error_class']})"
            )

    def lifecycle_state(self, path: str, *, dom_rendered: bool | None = None) -> str:
        """Return one of NOT_SENT, PENDING, FAILED, SUCCEEDED, DOM_NOT_RENDERED."""
        state = self._last_by_path.get(path)
        if state is None:
            return "NOT_SENT"
        if state == "PENDING":
            return "PENDING"
        if state != "SUCCEEDED":
            return "FAILED"
        if dom_rendered is False:
            return "DOM_NOT_RENDERED"
        return "SUCCEEDED"

    def pending_summary(self) -> list[str]:
        now = time.monotonic()
        return [
            f"{item['source']}@{item['host']}:{item['method']}[{item['resource_type']}] "
            f"PENDING {item['path']} ({max(0, int((now - float(item['started_at'])) * 1000))}ms)"
            for item in self.pending.values()
        ]

    def sse_summary(self) -> str:
        now = time.monotonic()
        sse_pend = [
            f"{i['method']}@{i['host']} PENDING {i['path']} "
            f"({max(0, int((now - float(i['started_at'])) * 1000))}ms)"
            for i in self.sse_pending.values()
        ]
        sse_open = [
            f"{e['method']}@{e['host']} {e.get('status') or e['state']} {e['path']} "
            f"({e.get('headers_ms', e.get('duration_ms', 0))}ms)"
            for e in self.sse_events[-4:]
        ]
        return (
            f"welcome={self.sse_welcome_seen} pending={sse_pend} "
            f"aborted={len(self.sse_aborted)} recent={sse_open}"
        )

    def tracked_states(self, *, primary_path: str | None = None, dom_rendered: bool | None = None) -> dict[str, str]:
        return {
            path: self.lifecycle_state(path, dom_rendered=dom_rendered if path == primary_path else None)
            for path in TRACKED_AUDIT_PATHS
        }

    def all_errors(self) -> list[str]:
        return [*self.api_errors, *self.page_errors, *self.console_errors]

    def summary(self, *, primary_path: str | None = None, dom_rendered: bool | None = None) -> str:
        parts = [f"tracked={self.tracked_states(primary_path=primary_path, dom_rendered=dom_rendered)}"]
        pending_items = self.pending_summary()
        if pending_items:
            parts.append(f"pending={pending_items[:10]}")
        parts.append(f"sse=({self.sse_summary()})")
        if self.aborted_requests:
            parts.append(f"aborted={self.aborted_requests[:8]}")
        if self.api_errors:
            parts.append(f"api_errors={self.api_errors[:10]}")
        if self.events:
            compact = []
            for e in self.events[-12:]:
                t = e.get("timing") or {}
                t_str = f" timing={t}" if t else ""
                compact.append(
                    f"{e['source']}@{e['host']}:{e['method']}[{e['resource_type']}] "
                    f"{e['status'] if e['status'] is not None else e['state']} "
                    f"{e['path']} ({e['duration_ms']}ms){t_str}"
                )
            parts.append(f"events={compact}")
        else:
            parts.append("events=[]")
        if self.page_errors:
            parts.append(f"page_errors={self.page_errors[:5]}")
        if self.console_errors:
            parts.append(f"console_errors={self.console_errors[:5]}")
        return " | ".join(parts)


async def _observe_dom_hint(pg, metric) -> str:
    """Best-effort read of actual rendered text without throwing or guessing."""
    try:
        if metric == "agents":
            locator = pg.locator("text=registered system entities")
            if await locator.count() > 0:
                return (await locator.first.inner_text(timeout=1500)).strip()[:120]
            return "element_missing:registered_system_entities"
        testid = f"scout-{metric}"
        locator = pg.get_by_test_id(testid)
        if await locator.count() > 0:
            return (await locator.first.inner_text(timeout=1500)).strip()[:120]
        return f"element_missing:{testid}"
    except Exception as exc:
        return f"observe_error:{type(exc).__name__}"


async def verify_metric(locator, expected):
    if type(expected) is not int or expected < 0:
        raise ValueError("Missing or invalid count")
    from playwright.async_api import expect
    await expect(locator).to_be_visible()
    await expect(locator).to_have_text(str(expected))


async def log_twin_diagnosis(content: str, diagnosis_type="WORKFLOW_SUCCESS"):
    """Bridge findings to archon_logs and alert Telegram on failure/mismatch."""
    try:
        supabase: Client = get_supabase_client()
        level = "ALERT" if diagnosis_type != "WORKFLOW_SUCCESS" else "INFO"
        supabase.table("archon_logs").insert({
            "source": "twin_scout",
            "level": level,
            "message": f"Digital Twin Diagnosis: {diagnosis_type}",
            "details": {
                "category": "business",
                "type": "twin_diagnosis",
                "diagnosis": diagnosis_type,
                "summary": content[:500] + "..." if len(content) > 500 else content,
                "v": "v39.2",
            },
        }).execute()
        print(f"📡 [Scout] Diagnosis logged to archon_logs as {level}.")
        if diagnosis_type != "WORKFLOW_SUCCESS":
            from src.server.services.system.telegram_service import telegram_service

            await telegram_service.send_message(
                f"🚨 <b>Digital Twin 巡檢異常 ({diagnosis_type})</b>\n\n{html.escape(content[:600])}",
                parse_mode="HTML",
            )
    except Exception as e:
        raise RuntimeError(f"Failed to log diagnosis: {e}") from e


async def run_zero_token_smoke(is_headless: bool = True, *, public_only: bool = False) -> int:
    """Zero-token deterministic smoke patrol against public frontend & game API."""
    import urllib.request

    net_cfg = NetworkConfig() if public_only else load_settings_model(NetworkConfig, get_supabase_client())
    frontend_base = (os.getenv("ENDUSER_UI_URL") or net_cfg.frontend_url).rstrip("/")
    api_base = (
        os.getenv("ARCHON_PUBLIC_API_URL")
        or net_cfg.huggingface_endpoint
        or net_cfg.public_api_url
    ).rstrip("/")
    failures: list[str] = []

    endpoints = ("/health", "/api/game/public/daily-deck")
    for endpoint in endpoints:
        try:
            with urllib.request.urlopen(f"{api_base}{endpoint}", timeout=12) as resp:
                if resp.status >= 400:
                    failures.append(f"API {endpoint} returned HTTP {resp.status}")
        except Exception as exc:
            failures.append(f"API {endpoint} unreachable: {exc}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=is_headless)
        context = await browser.new_context(viewport={"width": 1280, "height": 720})
        page = await context.new_page()
        observer = PageObserver(page)
        failed_reqs: list[str] = []

        page.on(
            "response",
            lambda r: failed_reqs.append(f"{r.status} {r.url}")
            if ("/games/reigns/" in r.url or "/api/game/" in r.url) and r.status >= 400
            else None,
        )

        for route, expected_text in _PUBLIC_SMOKE_ROUTES:
            target = f"{frontend_base}{route}"
            try:
                await page.goto(target, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1500)
                try:
                    await page.wait_for_function(
                        "() => Array.from(document.images).every(i => i.complete)",
                        timeout=8000,
                    )
                except Exception:
                    pass
                body_text = await page.inner_text("body")
                if expected_text.lower() not in body_text.lower():
                    failures.append(f"{route}: missing expected '{expected_text}'")
                if route == "/#/blog" and "1970/" in body_text:
                    failures.append(f"{route}: contains invalid epoch date '1970/'")
                broken = await page.evaluate(
                    "Array.from(document.images).filter(i => !i.complete || i.naturalWidth === 0).map(i => i.src)"
                )
                if broken:
                    failures.append(f"{route}: broken images {broken[:3]}")
            except Exception as exc:
                failures.append(f"{route}: navigation error {exc}")

        page_errors = observer.all_errors()
        if page_errors:
            failures.append(f"pageerror: {page_errors[:2]}")
        if failed_reqs:
            failures.append(f"failed_assets: {failed_reqs[:3]}")
        await context.close()
        await browser.close()

    if failures:
        summary = "\n".join(f"- {item}" for item in failures)
        print(f"❌ [Smoke] Failed:\n{summary}")
        if not public_only:
            await log_twin_diagnosis(summary, "SMOKE_FAILURE")
        return 1

    print(f"✅ [Smoke] 0-Token check passed ({len(_PUBLIC_SMOKE_ROUTES)} routes + {len(endpoints)} APIs, 0 broken images).")
    return 0

async def analyze_with_retry(client, model, contents, system_prompt, retries=3):
    """503 Resistant Analysis Logic (Exponential Backoff + Fallback)."""
    backoff = 2
    current_model = model
    for i in range(retries):
        try:
            response = await client.aio.models.generate_content(
                model=current_model, contents=contents,
                config=types.GenerateContentConfig(system_instruction=system_prompt)
            )
            return response.text or "AI returned empty text."
        except Exception as e:
            err_str = str(e)
            if any(code in err_str for code in ["503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED"]):
                print(f"⏳ [Scout] API Strain ({err_str[:15]}). Retrying in {backoff}s... ({i+1}/{retries})")
                await asyncio.sleep(backoff)
                backoff *= 2
            else:
                return f"AI Error: {err_str}"
    return "AI Error: Continuous failure even with fallback."

async def inspect_and_analyze(pg, persona, *, role_label: str | None = None):
    email, route, metric = persona
    role = role_label or email
    url = os.environ["ENDUSER_UI_URL"].rstrip("/")
    observer = PageObserver(pg)
    stage = "init"
    expected = None
    observed = "not_checked"
    metric_name = metric if isinstance(metric, str) else metric[1]
    primary_path = (
        "/api/stats/system-overview"
        if metric == "agents"
        else "/api/marketing/leads"
        if isinstance(metric, tuple) and metric[0] == "leads"
        else "/api/blogs"
        if isinstance(metric, tuple) and metric[0] == "blog_posts"
        else None
    )
    dom_rendered = False
    try:
        stage = "login_page"
        await pg.goto(f"{url}/#/auth", wait_until="domcontentloaded")
        stage = "login_submit"
        await pg.fill('input[type="email"]', email)
        await pg.fill('input[type="password"]', os.environ["TWIN_SCOUT_PASSWORD"])
        await pg.click('button[type="submit"]')
        await pg.wait_for_function('window.location.hash !== "#/auth"')
        stage = "navigate_route"
        pipeline_responses: list[tuple[int, object, str]] = []
        if primary_path in ("/api/marketing/leads", "/api/blogs"):
            async def _capture_pipeline(resp) -> None:
                if primary_path and primary_path in resp.url and resp.request.method == "GET":
                    raw_headers = getattr(resp, "headers", None) or {}
                    req_id = str(raw_headers.get("x-request-id") or "UNKNOWN")
                    try:
                        body = await resp.json()
                    except Exception:
                        body = None
                    pipeline_responses.append((int(resp.status), body, req_id))

            pg.on("response", lambda r: asyncio.create_task(_capture_pipeline(r)))
        await pg.goto(f"{url}/#{route}", wait_until="domcontentloaded")
        if metric == "agents":
            from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG

            stage = "health_tab"
            overview_responses: list[tuple[int, object]] = []

            async def _capture_overview(resp) -> None:
                if "/api/stats/system-overview" in resp.url and resp.request.method == "GET":
                    try:
                        body = await resp.json()
                    except Exception:
                        body = None
                    overview_responses.append((int(resp.status), body))

            pg.on("response", lambda r: asyncio.create_task(_capture_overview(r)))
            await pg.get_by_role("button", name="System Health", exact=True).click()
            expected_ids = set(FALLBACK_AGENT_CONFIG.keys())
            expected = len(expected_ids)
            stage = "metric_check"
            from playwright.async_api import expect
            label = pg.get_by_text(f"{expected} registered system entities", exact=True)
            await expect(label).to_be_visible()
            active_el = pg.get_by_test_id("scout-active-agents")
            await expect(active_el).to_be_visible()
            active_raw = (await active_el.inner_text()).strip()
            dom_active_count: int | None = int(active_raw) if active_raw.isdigit() else None
            for _ in range(20):
                if overview_responses:
                    break
                await asyncio.sleep(0.05)
            dom_text = (await label.inner_text()).strip()
            observed = dom_text
            if not overview_responses:
                return Verdict(
                    False,
                    f"role={role} stage=overview_capture route={_safe_route(pg.url)} "
                    f"expected={expected} observed={observed} error=missing_overview_response | "
                    f"{observer.summary(primary_path=primary_path, dom_rendered=False)}",
                )
            ov_status, ov_payload = overview_responses[-1]
            reconcile = reconcile_system_overview_response(
                ov_status,
                ov_payload,
                expected_agent_ids=expected_ids,
                dom_registered_text=dom_text,
                dom_active_count=dom_active_count,
            )
            if not reconcile.passed:
                return Verdict(
                    False,
                    f"role={role} stage=overview_reconcile route={_safe_route(pg.url)} "
                    f"{reconcile.detail} | {observer.summary(primary_path=primary_path, dom_rendered=True)}",
                )
            observed = f"{dom_text} ({reconcile.detail})"
            dom_rendered = True
        else:
            db = get_supabase_client()
            scoped_ids: set[str] | None = None
            if metric == "tasks":
                profile = db.table("profiles").select("id").eq("email", email).single().execute()
                query = db.table("archon_tasks").select("id", count="exact").eq("assignee_id", profile.data["id"])
                expected = query.limit(1).execute().count
            else:
                table, status = metric
                metric_name = status
                if table == "leads" and role.upper() == "SALES":
                    profile = db.table("profiles").select("id").eq("email", email).single().execute()
                    sales_uid = profile.data["id"]
                    scoped_rows = (
                        db.table("leads")
                        .select("id, status")
                        .or_(f"assigned_sales_id.eq.{sales_uid},assigned_sales_id.is.null")
                        .execute()
                        .data
                        or []
                    )
                    scoped_ids = {str(r["id"]) for r in scoped_rows if isinstance(r, dict) and r.get("id")}
                    expected = sum(1 for r in scoped_rows if str(r.get("status") or "").strip().lower() == status.lower())
                else:
                    scoped_rows = db.table(table).select("id, status").execute().data or []
                    scoped_ids = {str(r["id"]) for r in scoped_rows if isinstance(r, dict) and r.get("id")}
                    expected = sum(1 for r in scoped_rows if str(r.get("status") or "").strip().lower() == status.lower())
            stage = "metric_check"
            metric_el = pg.get_by_test_id(f"scout-{metric_name}")
            await verify_metric(metric_el, expected)
            dom_raw = (await metric_el.inner_text()).strip()
            dom_count = int(dom_raw) if dom_raw.isdigit() else -1
            if primary_path in ("/api/marketing/leads", "/api/blogs"):
                for _ in range(20):
                    if pipeline_responses:
                        break
                    await asyncio.sleep(0.05)
                if not pipeline_responses:
                    return Verdict(
                        False,
                        f"role={role} stage=pipeline_capture route={_safe_route(pg.url)} "
                        f"expected={expected} observed={dom_raw} error=missing_pipeline_response | "
                        f"{observer.summary(primary_path=primary_path, dom_rendered=True)}",
                    )
                pl_status, pl_payload, pl_req_id = pipeline_responses[-1]
                scoped_status_map = (
                    {
                        str(r["id"]).strip(): str(r.get("status") or "").strip().lower()
                        for r in scoped_rows
                        if isinstance(r, dict) and r.get("id")
                    }
                    if metric != "tasks"
                    else None
                )
                role_scope_ok = False
                if isinstance(pl_payload, list) and scoped_ids is not None:
                    valid_ids = [
                        r["id"].strip()
                        for r in pl_payload
                        if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].strip()
                    ]
                    role_scope_ok = len(valid_ids) == len(pl_payload) and set(valid_ids) == scoped_ids
                pl_verdict = reconcile_pipeline_response(
                    pl_status,
                    pl_payload,
                    status_filter=metric_name,
                    db_expected_count=expected,
                    dom_count=dom_count,
                    role_scope_ok=role_scope_ok,
                    expected_ids=scoped_ids,
                    expected_statuses=scoped_status_map,
                )
                api_count = (
                    sum(1 for r in pl_payload if isinstance(r, dict) and str(r.get("status") or "").strip().lower() == metric_name.lower())
                    if isinstance(pl_payload, list)
                    else "invalid"
                )
                if not pl_verdict.passed:
                    return Verdict(
                        False,
                        f"role={role} stage=pipeline_reconcile route={_safe_route(pg.url)} "
                        f"api_count={api_count} db_count={expected} dom_count={dom_count} "
                        f"scope_check={role_scope_ok} x_request_id={pl_req_id} {pl_verdict.detail} | "
                        f"{observer.summary(primary_path=primary_path, dom_rendered=True)}",
                    )
                observed = (
                    f"{dom_count} (api_count={api_count} db_count={expected} dom_count={dom_count} "
                    f"scope_check={role_scope_ok} x_request_id={pl_req_id})"
                )
            else:
                observed = str(expected)
            dom_rendered = True
        stage = "complete"
    except Exception as exc:
        if stage in ("metric_check", "health_tab"):
            observed = await _observe_dom_hint(pg, metric_name)
        first_line = str(exc).splitlines()[0][:200] if str(exc) else ""
        return Verdict(
            False,
            f"role={role} stage={stage} route={_safe_route(pg.url)} "
            f"expected={expected} observed={observed} "
            f"error={type(exc).__name__}: {first_line} | "
            f"{observer.summary(primary_path=primary_path, dom_rendered=dom_rendered)}",
        )
    errors = observer.all_errors()
    final_route = _safe_route(pg.url)
    if final_route != route or errors:
        return Verdict(
            False,
            f"role={role} stage={stage} route={final_route} "
            f"expected={expected} observed={observed} | "
            f"{observer.summary(primary_path=primary_path, dom_rendered=dom_rendered)}",
        )
    return Verdict(
        True,
        f"role={role} {metric_name}={expected} route={final_route} | "
        f"{observer.summary(primary_path=primary_path, dom_rendered=dom_rendered)}",
    )


_MULTI_AGENT_WORKER_ROLES = frozenset({"marketbot", "devbot", "librarian", "summary", "david"})


def extract_created_task_id(payload: object) -> str:
    """Extract task ID strictly from CreateTaskResponse envelope (`task.id`)."""
    if not isinstance(payload, dict):
        raise ValueError("CreateTaskResponse payload must be a JSON object")
    task_obj = payload.get("task")
    if not isinstance(task_obj, dict):
        raise ValueError("CreateTaskResponse missing 'task' object (flat 'id' is not accepted)")
    task_id = str(task_obj.get("id") or "").strip()
    if not task_id:
        raise ValueError("CreateTaskResponse missing non-empty 'task.id'")
    return task_id


def _render_markdown_to_visible_text(raw_markdown: str) -> str:
    """Render raw CommonMark Markdown (matching ReactMarkdown) to collapsed visible text."""
    from bs4 import BeautifulSoup
    from markdown_it import MarkdownIt

    # ReactMarkdown escapes raw HTML by default (no rehype-raw); match with html=False.
    html_str = MarkdownIt("commonmark", {"html": False}).render(raw_markdown)
    soup = BeautifulSoup(html_str, "html.parser")
    for block in soup.find_all(["p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "pre", "blockquote"]):
        block.insert_after(" ")
    return " ".join(soup.get_text("").split())


def _collapse_dom_text(dom_text: str) -> str:
    """Collapse whitespace on already-rendered DOM textContent without re-parsing Markdown."""
    return " ".join(dom_text.split())


def extract_latest_agent_output_from_attachments(attachments: object) -> dict[str, Any] | None:
    """Mirror query_logic.py: select the latest attachment's `output` without falling back to older chats."""
    if not isinstance(attachments, list):
        return None
    latest_output: object = None
    for att in attachments:
        if isinstance(att, dict) and "output" in att:
            latest_output = att["output"]
    return latest_output if isinstance(latest_output, dict) else None


def validate_multi_agent_output(
    expected_task_id: str,
    actual_task_id: str,
    messages: object,
) -> None:
    """Validate deterministic DB/API/DOM multi-agent chat contract with strict type checks."""
    if not isinstance(expected_task_id, str) or not expected_task_id.strip():
        raise ValueError("expected_task_id is empty")
    if actual_task_id != expected_task_id:
        raise ValueError(f"task_id mismatch: expected={expected_task_id} actual={actual_task_id}")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages is empty")
    roles: list[str] = []
    for idx, m in enumerate(messages):
        if not isinstance(m, dict):
            raise ValueError(f"message[{idx}] must be an object")
        raw_role = m.get("role")
        raw_content = m.get("content")
        if not isinstance(raw_role, str) or not raw_role.strip():
            raise ValueError(f"message[{idx}] invalid or empty role")
        if not isinstance(raw_content, str) or not raw_content.strip():
            if raw_role.strip().lower() == "supervisor":
                raise ValueError("missing supervisor message")
            raise ValueError(f"message[{idx}] invalid or empty content")
        roles.append(raw_role.strip().lower())
    if "supervisor" not in roles:
        raise ValueError("missing supervisor message")
    if not any(r in _MULTI_AGENT_WORKER_ROLES for r in roles):
        raise ValueError("missing worker message")


def reconcile_multi_agent_chat(
    expected_task_id: str,
    db_row: dict[str, Any] | None,
    dom_task_id: str,
    dom_messages: list[dict[str, Any]],
) -> Verdict:
    """Reconcile newly created task_id across archon_tasks.attachments and rendered DOM bubbles."""
    if not isinstance(db_row, dict):
        return Verdict(False, f"multi_agent_db_missing expected_task_id={expected_task_id}")
    db_task_id = str(db_row.get("id") or "")
    latest_output = extract_latest_agent_output_from_attachments(db_row.get("attachments"))
    db_messages = latest_output.get("messages", []) if isinstance(latest_output, dict) else []
    try:
        validate_multi_agent_output(expected_task_id, db_task_id, db_messages)
    except ValueError as exc:
        return Verdict(False, f"multi_agent_db_invalid: {exc}")
    try:
        validate_multi_agent_output(expected_task_id, dom_task_id, dom_messages)
    except ValueError as exc:
        return Verdict(False, f"multi_agent_dom_invalid: {exc}")
    for idx, msg in enumerate(dom_messages):
        msg_tid = str(msg.get("task_id") or "").strip()
        if not msg_tid:
            return Verdict(
                False,
                f"multi_agent_dom_missing_bubble_task_id idx={idx} expected={expected_task_id}",
            )
        if msg_tid != expected_task_id:
            return Verdict(
                False,
                f"multi_agent_dom_foreign_bubble idx={idx} expected={expected_task_id} actual={msg_tid}",
            )
    if len(db_messages) != len(dom_messages):
        return Verdict(
            False,
            f"multi_agent_role_mismatch expected_task_id={expected_task_id} db_len={len(db_messages)} dom_len={len(dom_messages)}",
        )
    for idx, (db_m, dom_m) in enumerate(zip(db_messages, dom_messages, strict=True)):
        db_role = db_m["role"].strip().lower()
        dom_role = dom_m["role"].strip().lower()
        if db_role != dom_role:
            return Verdict(
                False,
                f"multi_agent_role_mismatch idx={idx} expected_task_id={expected_task_id} db_role={db_role} dom_role={dom_role}",
            )
        db_text = _render_markdown_to_visible_text(db_m["content"])
        dom_text = _collapse_dom_text(dom_m["content"])
        if db_text != dom_text:
            return Verdict(
                False,
                f"multi_agent_content_mismatch idx={idx} expected_task_id={expected_task_id} "
                f"db_len={len(db_text)} dom_len={len(dom_text)}",
            )
    dom_roles = sorted(m["role"].strip().lower() for m in dom_messages)
    return Verdict(
        True,
        f"multi_agent_verified task_id={expected_task_id} messages={len(dom_messages)} roles={dom_roles}",
    )


class YAMLScenarioRunner:
    def __init__(self, yaml_path, client, target_model, is_record, headless, enable_chaos=False):
        with open(yaml_path, encoding='utf-8') as f:
            self.config = yaml.safe_load(f)
        self.client = client
        self.target_model = target_model
        self.is_record = is_record
        self.headless = headless
        self.enable_chaos = enable_chaos
        self.current_step_index = 0
        self.screenshot_path = None
        self.created_task_ids: list[str] = []

    async def run(self):
        print(f"🚀 [Scout-Runner] Executing scenario: {self.config.get('name', 'Unknown')}")

        # Pre-hooks
        hooks = self.config.get("hooks", {})
        is_write_capable = (
            bool(hooks.get("before_auth"))
            or bool(self.config.get("auth"))
            or str(self.config.get("mode") or "").strip().lower() in ("scenario", "action")
        )
        if is_write_capable:
            try:
                from scripts.isolation_guard import check_isolation_targets
            except ModuleNotFoundError:
                from isolation_guard import check_isolation_targets  # type: ignore[import-not-found,no-redef]

            iso_issues = check_isolation_targets()
            if iso_issues:
                return Verdict(False, f"stage=isolation_guard blocked={iso_issues}"), None

        if "before_auth" in hooks:
            for hook in hooks["before_auth"]:
                if hook["type"] == "python_function":
                    mod = importlib.import_module(hook["module"])
                    func = mod
                    for part in str(hook["function"]).split("."):
                        func = getattr(func, part)
                    print(f"⏳ [Scout-Runner] Running pre-hook: {hook['module']}.{hook['function']}")
                    kwargs = hook.get("args", {})
                    if asyncio.iscoroutinefunction(func):
                        await func(**kwargs)
                    else:
                        func(**kwargs)

        url = os.getenv("ENDUSER_UI_URL", "http://localhost:5173")
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=self.headless)
            ctx = await browser.new_context(
                viewport=self.config.get("resolution", {"width": 1280, "height": 720}),
                record_video_dir="./.twin/videos/temp" if self.is_record else None,
                record_video_size=self.config.get("resolution") if self.is_record else None,
            )
            # Parse chaos config from YAML or command line
            chaos_cfg = self.config.get("chaos", {})
            chaos_enabled = getattr(self, "enable_chaos", False) or bool(chaos_cfg)

            if chaos_enabled:
                import random
                error_rate = chaos_cfg.get("error_rate", 0.05 if getattr(self, "enable_chaos", False) else 0.0)
                latency_ms = chaos_cfg.get("latency_ms", 1000 if getattr(self, "enable_chaos", False) else 0)
                offline_steps = chaos_cfg.get("offline_steps", [])

                async def chaos_handler(route):
                    current_step = getattr(self, "current_step_index", 0)
                    if current_step in offline_steps:
                        print(f"🔌 [Chaos Network Injection] Step {current_step} is OFFLINE. Aborting request!")
                        await route.abort("internetdisconnected")
                        return

                    if error_rate > 0 and random.random() < error_rate:
                        print(f"⚡ [Chaos Network Injection] Intercepted request and simulated HTTP 500 error! (Rate: {error_rate})")
                        await route.fulfill(
                            status=500,
                            content_type="application/json",
                            body='{"error": "Internal Chaos Server Error"}'
                        )
                    else:
                        if latency_ms > 0:
                            delay_s = latency_ms / 1000.0
                            jitter = random.uniform(0.8, 1.2)
                            final_delay = delay_s * jitter
                            print(f"⏳ [Chaos Network Injection] Introducing artificial delay of {final_delay:.2f}s...")
                            await asyncio.sleep(final_delay)
                        await route.continue_()

                # Intercept all API endpoints in chaos mode
                await ctx.route("**/api/**", lambda route: asyncio.create_task(chaos_handler(route)))

            pg = await ctx.new_page()

            dialogs = []
            async def handle_dialog(dialog):
                dialogs.append(dialog.message)
                await dialog.accept()
            pg.on("dialog", handle_dialog)

            observer = PageObserver(pg)
            self.created_task_ids = []

            # Auth
            auth = self.config.get("auth", {})
            if auth:
                try:
                    await pg.goto(f"{url}{auth.get('url', '/#/auth')}", wait_until="domcontentloaded", timeout=30000)
                    await pg.fill('input[type="email"]', auth["user"])
                    await pg.fill('input[type="password"]', os.environ[auth.get("password_env", "TWIN_SCOUT_PASSWORD")])
                    await pg.click('button[type="submit"]')
                    await pg.wait_for_function('window.location.hash !== "#/auth"', timeout=15000)
                except Exception as e:
                    print(f"❌ [Scout-Runner] Auth failed: {e}")
                    await ctx.close()
                    await browser.close()
                    return Verdict(False, f"Auth failed - {e}"), None

            # Generate a single session timestamp for consistent interpolation across steps
            session_timestamp = str(int(time.time()))

            # Execute steps
            steps = self.config.get("steps", [])
            verified = False
            for i, step in enumerate(steps):
                self.current_step_index = i + 1
                action = step.get("action")
                if action not in {"sleep", "scroll_into_view"}:
                    verified = False
                step_timeout = step.get("timeout", 30000)
                print(f"🔄 [Scout-Runner] Step {i+1}: {action}")
                try:
                    if action == "goto":
                        await pg.goto(f"{url}{step['url']}", wait_until=step.get("wait_until", "load"), timeout=step_timeout)
                    elif action == "scroll_into_view":
                        selector = step["selector"].replace("{TIMESTAMP}", session_timestamp)
                        await pg.locator(selector).first.scroll_into_view_if_needed(timeout=step_timeout)
                    elif action == "click":
                        selector = step["selector"].replace("{TIMESTAMP}", session_timestamp)
                        if "wait_selector" in step:
                            # The original logic waited for the element itself to appear before clicking
                            await pg.wait_for_selector(selector, timeout=step_timeout)
                        if step.get("capture_task_id"):
                            async with pg.expect_response(
                                lambda r: r.request.method == "POST"
                                and urlsplit(r.url).path.rstrip("/") == "/api/tasks",
                                timeout=step_timeout,
                            ) as resp_info:
                                await pg.locator(selector).first.click(timeout=step_timeout)
                            created_resp = await resp_info.value
                            if created_resp.status not in (200, 201):
                                raise ValueError(
                                    f"POST /api/tasks failed with status {created_resp.status}"
                                )
                            created_body = await created_resp.json()
                            self.created_task_ids.append(extract_created_task_id(created_body))
                        else:
                            await pg.locator(selector).first.click(timeout=step_timeout)
                        # If a specific wait_selector was provided, wait for it AFTER clicking
                        if "wait_selector" in step and step["wait_selector"] != step["selector"] and isinstance(step["wait_selector"], str):
                            ws = step["wait_selector"].replace("{TIMESTAMP}", session_timestamp)
                            await pg.wait_for_selector(ws, timeout=step_timeout)
                            verified = True
                    elif action == "fill":
                        val = step["value"].replace("{TIMESTAMP}", session_timestamp)
                        selector = step["selector"].replace("{TIMESTAMP}", session_timestamp)
                        await pg.fill(selector, val, timeout=step_timeout)
                    elif action == "select_option":
                        selector = step["selector"].replace("{TIMESTAMP}", session_timestamp)
                        await pg.select_option(selector, step["value"], timeout=step_timeout)
                    elif action == "sleep":
                        await asyncio.sleep(step["duration"] / 1000.0)
                    elif action == "wait_selector":
                        selector = step["selector"].replace("{TIMESTAMP}", session_timestamp)
                        await pg.wait_for_selector(selector, timeout=step_timeout)
                        verified = True
                    elif action == "assert_dialog":
                        if not dialogs or dialogs[-1] != step["message"]:
                            raise ValueError("Expected confirmation dialog missing")
                        verified = True
                    elif action == "assert_multi_agent_chat":
                        if not self.created_task_ids:
                            raise ValueError("No task_id captured from POST /api/tasks for multi-agent assertion")
                        expected_task_id = self.created_task_ids[-1]
                        chat_sel = f'[data-testid="task-group-chat"][data-task-id="{expected_task_id}"]'
                        await pg.wait_for_selector(chat_sel, timeout=step_timeout)
                        dom_payload = await pg.evaluate(
                            """(sel) => {
                                const root = document.querySelector(sel);
                                if (!root) return { taskId: "", messages: [] };
                                const bubbles = Array.from(root.querySelectorAll('[data-testid="task-chat-message"]'));
                                return {
                                    taskId: root.getAttribute("data-task-id") || "",
                                    messages: bubbles.map((b) => {
                                        const c = b.querySelector('[data-testid="task-chat-message-content"]');
                                        return {
                                            task_id: b.getAttribute("data-task-id") || "",
                                            role: b.getAttribute("data-role") || "",
                                            content: c ? (c.textContent || "") : "",
                                        };
                                    }),
                                };
                            }""",
                            chat_sel,
                        )
                        sb = get_supabase_client()
                        res = (
                            sb.table("archon_tasks")
                            .select("id,title,attachments")
                            .eq("id", expected_task_id)
                            .limit(1)
                            .execute()
                        )
                        db_row = res.data[0] if isinstance(res.data, list) and res.data else None
                        check = reconcile_multi_agent_chat(
                            expected_task_id,
                            db_row,
                            str(dom_payload.get("taskId") or ""),
                            list(dom_payload.get("messages") or []),
                        )
                        if not check.passed:
                            raise ValueError(check.detail)
                        verified = True
                    elif action == "reload":
                        await pg.reload(timeout=step_timeout)
                    else:
                        raise ValueError(f"Unsupported step: {action}")
                except Exception as e:
                    print(f"❌ [Scout-Runner] Step {i+1} failed: {e}")
                    await ctx.close()
                    await browser.close()
                    return Verdict(False, f"Step {i+1} ({action}) failed - {e}"), None

            # Analysis
            analysis_config = self.config.get("analysis", {})
            res_analysis = "Scenario assertions completed"

            if analysis_config:
                if analysis_config.get("type") == "static":
                    res_analysis = "Static assertions completed"
                else:
                    img_bytes = None
                    if analysis_config.get("screenshot", False):
                        print("📸 [Scout-Runner] Capturing screenshot for AI...")
                        img_bytes = await pg.screenshot(full_page=True)
                        self.screenshot_path = Path(".twin/diagnostics") / f"scenario_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
                        self.screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                        with self.screenshot_path.open("wb") as f:
                            f.write(img_bytes)

                    extract_len = analysis_config.get("dom_extract_length", 1000)
                    txt = await pg.evaluate(f"() => document.body.innerText.substring(0, {extract_len})")

                    sys_prompt = analysis_config.get("system_prompt", "Return [WORKFLOW_SUCCESS] if looks ok.")

                    contents = [f"[DOM Context]: {txt}"]
                    if img_bytes:
                        contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/png"))

                    if self.client is None:
                        res_analysis = "Visual review unavailable"
                    else:
                        res_analysis = await analyze_with_retry(self.client, self.target_model, contents, sys_prompt)


            video_path = None
            if self.is_record and pg.video:
                video_path = await pg.video.path()
                print(f"📹 [Scout-Runner] WebM Video recorded at: {video_path}")

            await ctx.close()
            await browser.close()

            errors = observer.all_errors()
            if not verified:
                errors.append("Missing explicit scenario assertion")
            if analysis_config and analysis_config.get("type") != "static":
                if res_analysis.strip() not in ("WORKFLOW_SUCCESS", "[WORKFLOW_SUCCESS]"):
                    errors.append("Visual review did not explicitly pass")
            return Verdict(not errors, f"{errors} | {observer.summary()}" if errors else res_analysis), video_path


async def run_scout_session():
    args = parse_args()
    is_headless = args.headless.lower() == "true"
    mode = args.mode.lower()

    # If scenario is provided, override mode so we don't run the hardcoded audit loop
    if args.scenario:
        mode = "scenario"

    if args.local_report and mode != "audit":
        raise ValueError("--local-report requires audit mode")
    if args.public_only and mode != "smoke":
        raise ValueError("--public-only requires smoke mode")
    if mode == "smoke":
        code = await run_zero_token_smoke(is_headless=is_headless, public_only=args.public_only)
        if code != 0:
            sys.exit(code)
        return

    # Phase 4.6.46 Hardening: Wait for backend hot-reload stability
    if mode == "audit":
        print("⏳ [Scout] Cooling down 15s for backend stability (Anti-503)...")
        await asyncio.sleep(15)

    if mode == "scenario":
        with open(args.scenario, encoding="utf-8") as _f:
            _sc_cfg = yaml.safe_load(_f) or {}
        _sc_hooks = _sc_cfg.get("hooks") or {}
        _sc_write = (
            bool(_sc_hooks.get("before_auth"))
            or bool(_sc_cfg.get("auth"))
            or str(_sc_cfg.get("mode") or "").strip().lower() in ("scenario", "action")
        )
        if _sc_write:
            try:
                from scripts.isolation_guard import check_isolation_targets
            except ModuleNotFoundError:
                from isolation_guard import check_isolation_targets  # type: ignore[import-not-found,no-redef]
            _iso_issues = check_isolation_targets()
            if _iso_issues:
                await finish(
                    Verdict(False, f"stage=isolation_guard blocked={_iso_issues}"),
                    "report_scenario",
                    local_report=True,
                )
                return

    if mode == "scenario" and not await initialize_services():
        raise RuntimeError("Scout initialization failed")
    if not args.local_report:
        limit_diagnostic_capacity()
    if mode in ("audit", "action"):
        roles = [
            ("MANAGER", "/admin", "agents"),
            ("ADMIN", "/admin", "agents"),
            ("SALES", "/dashboard", ("leads", "qualified")),
            ("MARKETING", "/dashboard", ("blog_posts", "published")),
            ("AGENT", "/dashboard", "tasks"),
        ]
        required = ["ENDUSER_UI_URL", "TWIN_SCOUT_PASSWORD", *(f"TWIN_SCOUT_{role}_EMAIL" for role, _, _ in roles)]
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            raise RuntimeError(f"Missing audit settings: {', '.join(missing)}")
        personas = [(role, os.environ[f"TWIN_SCOUT_{role}_EMAIL"], route, metric) for role, route, metric in roles]
        if len({email.casefold() for _, email, _, _ in personas}) != len(roles):
            raise ValueError("Audit roles must have distinct accounts")
        net_cfg = load_settings_model(NetworkConfig, get_supabase_client())
        api_base = (
            os.getenv("ARCHON_PUBLIC_API_URL")
            or net_cfg.huggingface_endpoint
            or net_cfg.public_api_url
        ).rstrip("/")
        version_info = probe_versions(
            os.environ["ENDUSER_UI_URL"],
            api_base,
            expected_frontend_sha=os.getenv("EXPECTED_FRONTEND_SHA") or None,
            expected_api_sha=os.getenv("EXPECTED_API_SHA") or None,
            require_expected=not args.local_report,
        )
        version_header = format_version_header(version_info)
        results = {}
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=is_headless)
            for role, email, route, metric in personas:
                if role == "AGENT":
                    results[role] = verify_agent_account_non_interactive(email)
                    continue
                ctx = await browser.new_context()
                try:
                    results[role] = await inspect_and_analyze(
                        await ctx.new_page(),
                        (email, route, metric),
                        role_label=role,
                    )
                except Exception as exc:
                    results[role] = Verdict(False, f"role={role} stage=context error={type(exc).__name__}: {exc}")
                finally:
                    await ctx.close()
            await browser.close()
        aggregated = aggregate([role for role, _, _, _ in personas], results)
        final_passed = aggregated.passed and bool(version_info["version_ok"])
        await finish(Verdict(final_passed, f"{version_header}\n\n{aggregated.detail}"), "report", local_report=args.local_report)
        return
    if not args.scenario:
        raise ValueError("A YAML scenario is required")
    target_model = (await credential_service.get_credential("MARKETING_MODEL") or SYSTEM_MODELS["DEFAULT_TEXT"]).split("/")[-1]
    api_key = await credential_service.get_credential("GEMINI_API_KEY")
    client = genai.Client(api_key=api_key) if api_key else None

    if args.scenario:
        print(f"🚀 [Scout] Entering SCENARIO mode using {args.scenario}...")
        is_record = args.record.lower() == "true"
        runner = YAMLScenarioRunner(args.scenario, client, target_model, is_record, is_headless)
        try:
            res_analysis, video_path = await runner.run()
        except Exception as exc:
            res_analysis, video_path = Verdict(False, f"{type(exc).__name__}: {exc}"), None

        # Post-processing video
        if is_record and video_path:
            is_success = res_analysis.passed
            if is_success:
                print("🎉 Workflow success! Processing recorded video...")
                import subprocess
                try:
                    proc_script = os.path.abspath(os.path.join(os.path.dirname(__file__), "process_marketing_video.py"))
                    scenario_name = os.path.basename(args.scenario).replace('.yaml', '')
                    subprocess.run(
                        [sys.executable, proc_script, "--video", video_path, "--scenario", scenario_name],
                        check=True
                    )
                    print("📹 [Scout] Video post-processing executed successfully.")
                except Exception as ve:
                    res_analysis = Verdict(False, f"Video post-processing failed: {ve}")
            else:
                print("❌ Workflow failed! Deleting temp recording video...")
                if os.path.exists(video_path):
                    try:
                        os.remove(video_path)
                        print("🗑️ Removed failed recording video.")
                    except Exception:
                        pass

        await finish(res_analysis, "report_scenario")


if __name__ == "__main__":
    asyncio.run(run_scout_session())
