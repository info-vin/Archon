"""Single backend validation SSOT for lead receipt usage summaries and failed_items contracts."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any, TypeGuard

# Matches public.token_usage.cost_usd numeric(10,6) in migration/0.2.3/02_schema_features.sql.
COST_DECIMAL_PLACES = 6
COST_TOLERANCE_USD = 10.0 ** (-COST_DECIMAL_PLACES)

REQUIRED_MODEL_USAGE_KEYS = (
    "total_calls",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cost_usd",
    "usage_confirmed",
)

INCONSISTENT_REASON_PREFIXES = (
    "receipt_status_mismatch:",
    "contradictory_completed_receipt:",
    "contradictory_completed_item_failed:",
    "failed_receipt_missing_failed_items:",
    "invalid_failed_items:",
    "failed_items_count_mismatch:",
    "failed_items_index_mismatch:",
    "failed_items_url_mismatch:",
    "failed_items_side_effect_mismatch:",
    "invalid_item_url:",
)


def is_non_empty_str(val: Any) -> TypeGuard[str]:
    return isinstance(val, str) and bool(val.strip())


def is_non_bool_int(val: Any) -> TypeGuard[int]:
    return isinstance(val, int) and not isinstance(val, bool)


def is_valid_nonneg_cost(val: Any) -> bool:
    return (
        not isinstance(val, bool)
        and isinstance(val, (int, float, Decimal))
        and math.isfinite(float(val))
        and float(val) >= 0.0
    )


def is_manual_reconciled_receipt(resp: dict[str, Any]) -> bool:
    """Manual SQL reconciliation uses an explicit separate contract; never impersonates normal system receipts."""
    mu = resp.get("model_usage")
    return (
        resp.get("reconciled_manually") is True
        and isinstance(mu, dict)
        and mu.get("manual_audit") is True
    )


def validate_model_usage_summary(
    bid: str,
    mu: Any,
    stats: dict[str, Any],
    *,
    require_complete: bool,
    is_manual: bool = False,
    declared_manual_flag: bool = False,
) -> list[str]:
    """Fail-closed validation of model_usage summary fields against actual batch token_usage rows."""
    out: list[str] = []
    if declared_manual_flag and not is_manual:
        out.append(f"invalid_manual_reconcile_contract:{bid}")
    if not isinstance(mu, dict):
        return [*out, f"invalid_batch_usage_summary:{bid}"]

    if require_complete and not is_manual:
        for req_key in REQUIRED_MODEL_USAGE_KEYS:
            if req_key not in mu:
                out.append(f"missing_batch_usage_{req_key}:{bid}")

    if "usage_confirmed" in mu:
        if not isinstance(mu["usage_confirmed"], bool) or mu["usage_confirmed"] is not True:
            out.append(f"unconfirmed_batch_usage:{bid}")

    for key, expected, inv_code, mis_code in (
        ("total_calls", stats["calls"], "invalid_batch_usage_calls", "batch_usage_calls_mismatch"),
        ("input_tokens", stats["in_tok"], "invalid_batch_usage_input_tokens", "batch_usage_input_tokens_mismatch"),
        ("output_tokens", stats["out_tok"], "invalid_batch_usage_output_tokens", "batch_usage_output_tokens_mismatch"),
        ("total_tokens", stats["in_tok"] + stats["out_tok"], "invalid_batch_usage_total_tokens", "batch_usage_total_tokens_mismatch"),
    ):
        if key in mu:
            if not is_non_bool_int(mu[key]) or mu[key] < 0:
                out.append(f"{inv_code}:{bid}")
            elif mu[key] != expected:
                out.append(f"{mis_code}:{bid}")

    if "cost_usd" in mu:
        if not is_valid_nonneg_cost(mu["cost_usd"]):
            out.append(f"invalid_batch_usage_cost:{bid}")
        elif not math.isclose(float(mu["cost_usd"]), stats["cost"], abs_tol=COST_TOLERANCE_USD):
            out.append(f"batch_usage_cost_mismatch:{bid}")

    return out


def validate_failed_items_contract(
    bid: str,
    received: int,
    failed_count: Any,
    failed_items: Any,
    item_url_by_idx: dict[int, Any],
    failed_item_indices: set[int],
    *,
    batch_unknown_side_effect: Any = False,
) -> list[str]:
    """Verify failed_items count, bounds, uniqueness, URL alignment, and exact match with failed item records."""
    reasons: list[str] = []
    if not is_non_bool_int(failed_count) or failed_count < 1:
        reasons.append(f"failed_items_count_mismatch:{bid}")
    if not isinstance(failed_items, list):
        return [*reasons, f"invalid_failed_items:{bid}"]
    if is_non_bool_int(failed_count) and len(failed_items) != failed_count:
        reasons.append(f"failed_items_count_mismatch:{bid}")

    seen: set[int] = set()
    for entry in failed_items:
        if not isinstance(entry, dict):
            reasons.append(f"invalid_failed_items:{bid}")
            continue
        idx = entry.get("item_index")
        if not is_non_bool_int(idx) or not (0 <= idx < received):
            reasons.append(f"failed_items_index_mismatch:{bid}:{idx}")
            continue
        if idx in seen:
            reasons.append(f"failed_items_index_mismatch:{bid}:dup:{idx}")
            continue
        seen.add(idx)
        if not isinstance(entry.get("has_unknown_side_effect"), bool):
            reasons.append(f"invalid_failed_items:{bid}:{idx}")
        elif entry["has_unknown_side_effect"] and batch_unknown_side_effect is not True:
            reasons.append(f"failed_items_side_effect_mismatch:{bid}:{idx}")
        entry_url = entry.get("url")
        expected_url = item_url_by_idx.get(idx)
        if not is_non_empty_str(entry_url) or not is_non_empty_str(expected_url) or entry_url != expected_url:
            reasons.append(f"failed_items_url_mismatch:{bid}:{idx}")

    if seen != failed_item_indices:
        reasons.append(f"failed_items_index_mismatch:{bid}")
    return reasons
