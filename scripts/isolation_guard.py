"""Zero-side-effect SSOT isolation policy shared by init_db and write-capable scenarios."""

import os
from urllib.parse import urlsplit

_REQUIRED_DB_VARS = ("SUPABASE_DB_SESSION_URL", "SUPABASE_DB_URL")
_REQUIRED_HTTP_VARS = ("SUPABASE_URL", "ENDUSER_UI_URL", "ARCHON_API_URL")
_ALLOWED_ISOLATED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def check_isolation_targets(env: dict[str, str] | None = None) -> list[str]:
    """Allowlist check proving all DB, Auth, API, and Frontend targets are strictly local/isolated."""
    src = env if env is not None else dict(os.environ)
    issues: list[str] = []
    if str(src.get("FORCE_PROD_INIT") or "").strip().lower() == "true":
        issues.append("force_prod_init_forbidden")

    db_targets: dict[str, tuple[str | None, int | None]] = {}
    for key in _REQUIRED_DB_VARS:
        val = str(src.get(key) or "").strip()
        if not val:
            issues.append(f"missing_target:{key}")
            continue
        parsed = urlsplit(val)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("postgres", "postgresql"):
            issues.append(f"invalid_scheme:{key}")
        elif host not in _ALLOWED_ISOLATED_HOSTS:
            issues.append(f"non_isolated_host:{key}")
        else:
            db_targets[key] = (host, parsed.port)
    if len(db_targets) == 2 and db_targets["SUPABASE_DB_SESSION_URL"] != db_targets["SUPABASE_DB_URL"]:
        issues.append("db_target_mismatch")

    for key in _REQUIRED_HTTP_VARS:
        val = str(src.get(key) or "").strip()
        if not val:
            issues.append(f"missing_target:{key}")
            continue
        parsed = urlsplit(val)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https"):
            issues.append(f"invalid_scheme:{key}")
        elif host not in _ALLOWED_ISOLATED_HOSTS:
            issues.append(f"non_isolated_host:{key}")
    return issues
