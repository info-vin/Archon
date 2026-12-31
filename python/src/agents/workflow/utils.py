import logging
import os
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pydantic_ai
from pydantic_ai import Agent

from src.server.utils.retry_utils import retry_with_backoff

from .state import SharedState

logger = logging.getLogger(__name__)

PAI_V1 = not pydantic_ai.__version__.startswith("0.")

UsageReporterFn = Callable[[dict[str, Any]], Awaitable[None]]


def _mark_unconfirmed(ctx_state: SharedState, reason: str) -> None:
    if reason not in ctx_state.usage_unconfirmed_reasons:
        ctx_state.usage_unconfirmed_reasons.append(reason)


# --- Resilience Helpers (Phase 5.4.4) ---
async def _run_agent_with_retry(
    agent: Agent[Any, Any], prompt: str, ctx_state: SharedState, model_name: str, deps: Any = None
) -> Any:
    """
    Executes an agent run with exponential backoff for 503/429 errors.
    Supports Google API Key rotation (GEMINI_API_KEY -> GOOGLE_API_KEY) and tracks actual executed model.
    """

    @retry_with_backoff(max_retries=5, initial_delay=2.0)
    async def _execute(override_key: str | None = None, override_model: str | None = None) -> Any:
        target_model = override_model or model_name
        if override_key or override_model:
            if PAI_V1:
                from pydantic_ai.models.google import GoogleModel as ModelClass
                from pydantic_ai.providers.google import GoogleProvider as ProviderClass
            else:
                from pydantic_ai.models.gemini import GeminiModel as ModelClass  # type: ignore[assignment]
                from pydantic_ai.providers.google_gla import GoogleGLAProvider as ProviderClass  # type: ignore

            provider = ProviderClass(api_key=override_key) if override_key else ProviderClass()
            backup_model: Any = ModelClass(target_model, provider=provider)
            res = await agent.run(prompt, model=backup_model, deps=deps)
        else:
            res = await agent.run(prompt, deps=deps)
        ctx_state.last_call_model = target_model
        return res

    try:
        return await _execute()
    except Exception as e:
        err_msg = str(e)
        if "429" in err_msg and ("Quota exceeded" in err_msg or "RESOURCE_EXHAUSTED" in err_msg):
            gemini_key = os.getenv("GEMINI_API_KEY")
            google_key = os.getenv("GOOGLE_API_KEY")
            if gemini_key and google_key and gemini_key != google_key:
                for backup_key in (gemini_key, google_key):
                    logger.warning("⚠️ Primary API key exhausted. Rotating to backup API key...")
                    try:
                        return await _execute(override_key=backup_key)
                    except Exception as key_err:
                        logger.warning(f"⚠️ Backup API key attempt hit limit: {key_err}")

            from src.server.config.model_ssot import SYSTEM_MODELS

            fallback_pro = SYSTEM_MODELS.get("DEFAULT_PRO", "models/gemini-3.5-flash-lite").replace("models/", "")
            if model_name != fallback_pro:
                logger.warning(
                    f"⚠️ Model '{model_name}' quota exhausted (429). Degrading Supervisor to '{fallback_pro}'..."
                )
                try:
                    return await _execute(override_model=fallback_pro)
                except Exception as model_fb_err:
                    _mark_unconfirmed(ctx_state, f"llm_call_failed:{fallback_pro}")
                    logger.error(f"❌ Fallback model '{fallback_pro}' also failed: {model_fb_err}")
                    raise RuntimeError(f"API Daily Limit Exceeded. Details: {model_fb_err}") from model_fb_err

            _mark_unconfirmed(ctx_state, f"llm_call_failed:{model_name}")
            logger.error(f"❌ [Hard Limit] Google API Quota exceeded and no backup rotation possible: {err_msg}")
            raise RuntimeError(f"API Daily Limit Exceeded. Details: {err_msg}") from e
        _mark_unconfirmed(ctx_state, f"llm_call_failed:{model_name}")
        raise


def _get_output(result: Any) -> Any:
    """Compatibility helper to get result data/output across versions."""
    return getattr(result, "output", getattr(result, "data", None))


def _resolve_report_period(ctx_state: SharedState, period: str | None) -> str | None:
    if period:
        return period.strip().lower()
    if ctx_state.report_period:
        return ctx_state.report_period.strip().lower()
    norm_type = (ctx_state.task_type or "").lower().replace(" ", "").replace("_", "")
    if norm_type == "dailyexecutivesummary":
        return "daily"
    return None


def _build_usage_context_type(period: str | None, stage: str | None) -> str:
    if period and stage:
        return f"report_{period}_{stage}"
    if period:
        return f"report_{period}_workflow"
    if stage:
        return f"agentic_workflow_{stage}"
    return "agentic_workflow"


def _extract_token_counts(result: Any) -> tuple[int, int] | None:
    """Extract (input_tokens, output_tokens) strictly from a real usage receipt; None if missing."""
    try:
        usage_fn = getattr(result, "usage", None)
        usage = usage_fn() if callable(usage_fn) else None
    except Exception:
        return None
    if usage is None:
        return None
    in_raw = getattr(usage, "request_tokens", None)
    if in_raw is None:
        in_raw = getattr(usage, "input_tokens", None)
    out_raw = getattr(usage, "response_tokens", None)
    if out_raw is None:
        out_raw = getattr(usage, "output_tokens", None)
    if (
        isinstance(in_raw, bool)
        or not isinstance(in_raw, int)
        or in_raw < 0
        or isinstance(out_raw, bool)
        or not isinstance(out_raw, int)
        or out_raw < 0
    ):
        return None
    return in_raw, out_raw


def _accumulate_usage(
    ctx_state: SharedState,
    result: Any,
    model_name: str,
    *,
    stage: str | None = None,
    period: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    """Extract per-call model/usage, accumulate state totals, and queue exactly one reportable event."""
    actual_model = ctx_state.last_call_model or model_name
    ctx_state.last_call_model = None
    counts = _extract_token_counts(result)
    if counts is None:
        _mark_unconfirmed(ctx_state, f"missing_usage_receipt:{stage or 'workflow'}")
        return None

    in_tok, out_tok = counts
    ctx_state.input_tokens += in_tok
    ctx_state.output_tokens += out_tok
    ctx_state.model_used = actual_model

    eff_period = _resolve_report_period(ctx_state, period)
    eff_run_id = run_id or ctx_state.conversation_id
    ctx_type = _build_usage_context_type(eff_period, stage)
    event: dict[str, Any] = {
        "request_id": f"{ctx_type}-{uuid.uuid4().hex[:8]}",
        "model": actual_model,
        "provider": "google",
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "context_type": ctx_type,
        "run_id": eff_run_id,
        "reported": False,
    }
    ctx_state.usage_events.append(event)
    return event


def _build_pruned_history(messages: list[dict[str, Any]], max_messages: int = 6) -> str:
    """
    Cost Optimization (Context Pruning):
    Keeps the original goal (first message) and the most recent N messages.
    Prevents token explosion on deep multi-agent recursion.
    """
    if len(messages) <= max_messages:
        pruned = messages
    else:
        pruned = [messages[0]] + messages[-(max_messages - 1) :]
    return "\n".join([f"{m['role']}: {m['content']}" for m in pruned])


def get_internal_server_url(path: str = "") -> str:
    """Resolve the Archon Server base URL via ServiceDiscovery SSOT."""
    normalized_path = f"/{path.lstrip('/')}" if path else ""
    try:
        from src.server.config.service_discovery import get_api_url

        return f"{get_api_url().rstrip('/')}{normalized_path}"
    except ValueError:
        server_port = os.getenv("ARCHON_SERVER_PORT")
        server_host = os.getenv("ARCHON_SERVER_HOST") or os.getenv("ARCHON_HOST")
        if not server_port or not server_host:
            server_host = server_host or "127.0.0.1"
            server_port = server_port or "8181"
        return f"http://{server_host}:{server_port}{normalized_path}"


async def report_agent_token_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    context_type: str,
    *,
    request_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Report a single LLM call's token usage and verify internal receipt status and body."""
    url = get_internal_server_url("/internal/stats/token-usage")
    payload: dict[str, Any] = {
        "model": model,
        "provider": "google",
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "context_type": context_type,
    }
    if request_id:
        payload["request_id"] = request_id
    if run_id:
        payload["run_id"] = run_id
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict) or data.get("success") is not True:
            raise RuntimeError(f"Invalid internal token-usage receipt: {data!r}")
        return data


async def flush_usage_events(
    ctx_state: SharedState,
    *,
    reporter: UsageReporterFn | None = None,
) -> int:
    """Report each unreported per-call usage event exactly once (never re-logs cumulative totals)."""
    reported_now = 0
    for ev in ctx_state.usage_events:
        if ev.get("reported"):
            continue
        try:
            if reporter is not None:
                await reporter(ev)
                ev["reported"] = True
            else:
                receipt = await report_agent_token_usage(
                    model=str(ev["model"]),
                    input_tokens=int(ev["input_tokens"]),
                    output_tokens=int(ev["output_tokens"]),
                    context_type=str(ev["context_type"]),
                    request_id=str(ev["request_id"]),
                    run_id=ev.get("run_id"),
                )
                ev["reported"] = True
                if isinstance(receipt, dict) and receipt.get("usage_confirmed") is False:
                    ev["usage_confirmed"] = False
                    ev["cost_usd"] = None
                    reasons = receipt.get("unconfirmed_reasons") or ["usage_unconfirmed_by_server"]
                    for r in reasons:
                        _mark_unconfirmed(ctx_state, str(r))
                else:
                    ev["usage_confirmed"] = True
                    if isinstance(receipt, dict) and isinstance(receipt.get("cost_usd"), (int, float)) and not isinstance(receipt.get("cost_usd"), bool):
                        ev["cost_usd"] = float(receipt["cost_usd"])
            reported_now += 1
        except Exception as err:
            _mark_unconfirmed(ctx_state, f"usage_report_failed:{ev.get('context_type', 'unknown')}")
            logger.warning(f"⚠️ Failed to report usage event {ev.get('request_id')}: {err}")
    return reported_now


async def propose_code_fix(file_path: str, new_content: str, summary: str) -> str:
    """Submits a code change proposal to the Archon Server for human approval."""
    url = get_internal_server_url("/internal/david/propose")
    payload = {"file_path": file_path, "new_content": new_content, "summary": summary}

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(url, json=payload, timeout=10.0)
            response.raise_for_status()
            data = response.json()
            return f"✅ Proposal created successfully! ID: {data.get('id')}. Waiting for human approval."
    except Exception as e:
        logger.error(f"Failed to submit proposal: {e}")
        return f"❌ Failed to submit proposal: {str(e)}"


async def read_code_file(file_path: str) -> str:
    """Reads the content of a file from the codebase."""
    url = get_internal_server_url("/internal/david/read")

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(url, params={"path": file_path}, timeout=5.0)
            response.raise_for_status()
            return response.text
    except Exception as e:
        return f"❌ Failed to read file: {str(e)}"
