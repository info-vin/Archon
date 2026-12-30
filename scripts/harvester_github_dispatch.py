"""Correlated GitHub workflow_dispatch trigger helper for scheduled HF Space restarts."""

from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

import httpx

from scripts.harvester_client import ReceiptProbeAuthError, ReceiptProbeProtocolError
from scripts.harvester_schedule_ssot import parse_rate_limit_delay_headers

_GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "Archon-Harvester"}


def build_github_headers(dispatch_token: str | None = None) -> dict[str, str]:
    """Return GitHub API headers, attaching Bearer auth only when a dispatch token is configured."""
    headers = dict(_GITHUB_HEADERS)
    if dispatch_token:
        headers["Authorization"] = f"Bearer {dispatch_token}"
    return headers


def make_trigger_id(taipei_day: date) -> str:
    """Create a per-run correlation ID for hf-restart.yml workflow_dispatch runs."""
    return f"mini-{taipei_day.isoformat()}-{uuid4().hex[:8]}"


async def dispatch_hf_restart_workflow(
    gh_client: httpx.AsyncClient,
    *,
    repo: str,
    workflow: str,
    ref: str,
    trigger_id: str,
    dispatch_token: str,
    now_wall: datetime,
    default_poll_delay: float,
) -> tuple[bool, float, str, str]:
    """Trigger hf-restart.yml via workflow_dispatch with a correlation ID.

    Raises ReceiptProbeAuthError on 401/403 so invalid/revoked tokens fail fast without leaking secrets.
    Returns ``(dispatched, retry_delay_secs, category, reason)``.
    """
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"
    payload = {"ref": ref, "inputs": {"trigger_id": trigger_id}}
    try:
        resp = await gh_client.post(url, json=payload, headers=build_github_headers(dispatch_token), timeout=15.0)
    except httpx.HTTPError as exc:
        return False, default_poll_delay, "github_error", f"github dispatch error: {type(exc).__name__}"
    if resp.status_code in (401, 403):
        raise ReceiptProbeAuthError(f"GitHub workflow_dispatch denied (HTTP {resp.status_code})")
    if resp.status_code in (400, 404, 422):
        raise ReceiptProbeProtocolError(f"GitHub workflow_dispatch rejected (HTTP {resp.status_code})")
    if resp.status_code == 429:
        delay = parse_rate_limit_delay_headers(resp.headers, now_wall, default_poll_delay)
        return False, delay, "github_error", "github dispatch rate-limited (HTTP 429)"
    if resp.status_code != 204:
        return False, default_poll_delay, "github_error", f"github dispatch HTTP {resp.status_code}"
    return True, 0.0, "ok", "dispatched"
