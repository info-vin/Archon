"""
Client Manager Service

Manages database and API client connections.
"""

import re
import threading
import time
from functools import wraps
from typing import Any

from postgrest._sync.request_builder import SyncQueryRequestBuilder
from supabase import Client, ClientOptions, create_client

from ..config.logfire_config import (
    build_safe_exc_info,
    extract_safe_error_meta,
    sanitize_log_label,
    search_logger,
)

# --- Monkey Patch: Supabase Anti-Drop Resilience ---
# Intercepts all synchronous execute() calls to handle HTTP/2 ConnectionTerminated
# errors caused by Hugging Face proxy idle timeouts.
_original_execute = SyncQueryRequestBuilder.execute

_CLIENT_EPOCH = 0
_CLIENT_EPOCH_LOCK = threading.Lock()


def invalidate_supabase_clients() -> int:
    """Increment the global client epoch so all threads rebuild stale clients on next use."""
    global _CLIENT_EPOCH
    with _CLIENT_EPOCH_LOCK:
        _CLIENT_EPOCH += 1
        return _CLIENT_EPOCH


@wraps(_original_execute)
def _robust_execute(self: Any, *args: Any, **kwargs: Any) -> Any:
    max_retries = 2
    for attempt in range(max_retries + 1):
        try:
            return _original_execute(self, *args, **kwargs)
        except Exception as e:
            err_str = str(e).lower()
            if "connectionterminated" in err_str or "connection dropped" in err_str or "remote protocol error" in err_str or "eof occurred" in err_str:
                if attempt < max_retries:
                    search_logger.warning(f"⚠️ Supabase Connection dropped (attempt {attempt + 1}). Retrying...")
                    _THREAD_LOCAL_CLIENTS.clients = {}
                    invalidate_supabase_clients()
                    time.sleep(0.5 * (2 ** attempt))
                    continue
            raise e
    raise Exception("Max retries exceeded") # Fallback

SyncQueryRequestBuilder.execute = _robust_execute  # type: ignore
# --------------------------------------------------

# ...


_THREAD_LOCAL_CLIENTS = threading.local()


def _load_supabase_credentials() -> tuple[str, str]:
    from ..config.config import get_config

    config = get_config()
    url = config.supabase_url
    key = config.supabase_service_key

    if not url or not key:
        raise ValueError("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set in environment variables")
    return url, key


def _create_supabase_client_instance(
    url: str,
    key: str,
    *,
    auto_refresh_token: bool = False,
    persist_session: bool = False,
    log_label: str = "Supabase client",
) -> Client:
    try:
        client = create_client(
            url,
            key,
            options=ClientOptions(
                postgrest_client_timeout=20,
                auto_refresh_token=auto_refresh_token,
                persist_session=persist_session,
            ),
        )

        # Extract project ID from URL for logging purposes only
        match = re.match(r"https://([^.]+)\.supabase\.co", url)
        if match:
            project_id = match.group(1)
            search_logger.debug(f"{log_label} initialized - project_id={project_id}")

        return client
    except Exception as exc:
        error_type, error_code = extract_safe_error_meta(exc)
        safe_label = sanitize_log_label(log_label.replace(" ", "_"))
        search_logger.error(
            "Failed to create Supabase client: target=%s error_type=%s error_code=%s",
            safe_label,
            error_type,
            error_code,
            exc_info=build_safe_exc_info(
                exc,
                summary=f"target={safe_label} error_type={error_type} error_code={error_code}",
            ),
        )
        raise


def create_supabase_auth_client() -> Client:
    """
    Create an isolated, uncached Supabase client with session persistence and
    auto-refresh disabled for user-auth flows so the shared service_role client
    cannot be downgraded to an authenticated user session.
    """
    url, key = _load_supabase_credentials()
    return _create_supabase_client_instance(
        url,
        key,
        auto_refresh_token=False,
        persist_session=False,
        log_label="Supabase auth client",
    )


def get_supabase_client() -> Client:
    """
    Get a thread-local Supabase client instance keyed by (url, key) to reuse
    HTTP/TLS connections safely across calls on the same thread.
    """
    url, key = _load_supabase_credentials()

    current_epoch = _CLIENT_EPOCH
    cached_epoch: int | None = getattr(_THREAD_LOCAL_CLIENTS, "epoch", None)
    cache: dict[tuple[str, str], Client] | None = getattr(_THREAD_LOCAL_CLIENTS, "clients", None)
    if cache is None or cached_epoch != current_epoch:
        cache = {}
        _THREAD_LOCAL_CLIENTS.clients = cache
        _THREAD_LOCAL_CLIENTS.epoch = current_epoch

    cache_key = (url, key)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    client = _create_supabase_client_instance(
        url,
        key,
        auto_refresh_token=False,
        persist_session=False,
        log_label="Supabase client",
    )
    cache[cache_key] = client
    return client
