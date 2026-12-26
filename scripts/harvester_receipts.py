"""Strict receipt and item-level contract validators for the 104 edge harvester."""

from __future__ import annotations

import math
from typing import Any

from src.server.auth.internal_auth import TERMINAL_RECEIPT_ITEM_STATUSES

_TERMINAL_RECEIPT_ITEM_STATUSES = frozenset(TERMINAL_RECEIPT_ITEM_STATUSES)


def is_non_bool_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def is_valid_nonneg_usd(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val)) and float(val) >= 0.0


def validate_receipt_items_list(
    items: Any,
    expected_jobs: list[dict[str, Any]],
    *,
    expected_response: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Validate receipt-status or run-audit items[] against expected_jobs and batch counts."""
    if not isinstance(items, list) or len(items) != len(expected_jobs):
        raise ValueError("Invalid receipt-status items length")
    seen_indices: set[int] = set()
    counts = {"saved": 0, "rejected": 0, "skipped_existing": 0, "failed": 0}
    failed_indices: set[int] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid receipt item entry")
        idx = item.get("item_index")
        if not is_non_bool_int(idx) or not (0 <= idx < len(expected_jobs)) or idx in seen_indices:
            raise ValueError("Invalid or duplicate receipt item_index")
        seen_indices.add(idx)
        expected_url = expected_jobs[idx].get("url")
        if item.get("source_job_url") != expected_url:
            raise ValueError("Receipt item URL mismatch against original payload")
        if not isinstance(item.get("has_unknown_side_effect"), bool):
            raise ValueError("Receipt item has_unknown_side_effect must be an explicit boolean")
        item_status = item.get("item_status")
        if not isinstance(item_status, str) or item_status not in _TERMINAL_RECEIPT_ITEM_STATUSES:
            raise ValueError(f"Non-terminal or invalid receipt item_status: {item_status!r}")
        counts[item_status] += 1
        if item_status == "failed":
            failed_indices.add(idx)
    if expected_response is not None:
        resp_status = expected_response.get("status")
        if resp_status == "success":
            if counts["failed"] != 0:
                raise ValueError("Completed receipt cannot contain failed items")
            if counts["saved"] != expected_response.get("saved"):
                raise ValueError("Completed receipt saved count mismatch against items")
        elif resp_status == "failed":
            if (
                counts["saved"] != expected_response.get("saved")
                or counts["rejected"] != expected_response.get("rejected")
                or counts["skipped_existing"] != expected_response.get("skipped_existing")
                or counts["failed"] != expected_response.get("failed")
            ):
                raise ValueError("Failed receipt counts mismatch against items")
            expected_failed = {fi["item_index"] for fi in expected_response.get("failed_items", [])}
            if failed_indices != expected_failed:
                raise ValueError("Failed item indices mismatch between items and failed_items")
    return items


def _validate_ingest_success(
    body: dict[str, Any],
    received: int,
    saved: int,
    expected_jobs: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    failed_val = body.get("failed")
    if failed_val is not None and (not is_non_bool_int(failed_val) or failed_val != 0):
        raise ValueError("Success ingest receipt cannot report failed > 0 or invalid failed count")
    if "failed_items" in body and body.get("failed_items") != []:
        raise ValueError("Success ingest receipt cannot include failed_items")
    if "has_unknown_side_effect" in body and body.get("has_unknown_side_effect") is not False:
        raise ValueError("Success ingest receipt cannot have unknown or non-boolean side effects")
    if body.get("error") or body.get("error_code"):
        raise ValueError("Success ingest receipt cannot include error metadata")
    rejected_val = body.get("rejected")
    skipped_val = body.get("skipped_existing")
    if rejected_val is not None and (not is_non_bool_int(rejected_val) or rejected_val < 0):
        raise ValueError("Invalid rejected count on success ingest receipt")
    if skipped_val is not None and (not is_non_bool_int(skipped_val) or skipped_val < 0):
        raise ValueError("Invalid skipped_existing count on success ingest receipt")
    if (rejected_val is not None or skipped_val is not None) and (
        saved + (rejected_val or 0) + (skipped_val or 0) > received
    ):
        raise ValueError("Contradictory counts on success ingest receipt")
    model_usage = body.get("model_usage")
    if model_usage is not None and (
        not isinstance(model_usage, dict) or model_usage.get("usage_confirmed") is False
    ):
        raise ValueError("Success ingest receipt cannot carry unconfirmed model_usage")
    if body.get("items") is not None and expected_jobs is not None:
        checked_items = validate_receipt_items_list(body.get("items"), expected_jobs, expected_response=body)
        if any(it.get("has_unknown_side_effect") is not False for it in checked_items):
            raise ValueError("Success ingest items cannot have unknown side effects")
    return body


def _validate_ingest_failed(
    body: dict[str, Any],
    received: int,
    saved: int,
    expected_jobs: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    rejected = body.get("rejected")
    skipped_existing = body.get("skipped_existing")
    failed = body.get("failed")
    unknown_se = body.get("has_unknown_side_effect")
    failed_items = body.get("failed_items")
    if (
        not is_non_bool_int(rejected)
        or not is_non_bool_int(skipped_existing)
        or not is_non_bool_int(failed)
        or rejected < 0
        or skipped_existing < 0
        or failed < 1
        or saved + rejected + skipped_existing + failed != received
        or not isinstance(unknown_se, bool)
        or not isinstance(failed_items, list)
        or len(failed_items) != failed
    ):
        raise ValueError("Invalid failed ingest receipt schema or four-category sum")
    model_usage = body.get("model_usage")
    if not isinstance(model_usage, dict) or not isinstance(model_usage.get("usage_confirmed"), bool):
        raise ValueError("Failed ingest receipt requires model_usage.usage_confirmed boolean")
    is_manual_reconciled = body.get("reconciled_manually") is True and model_usage.get("manual_audit") is True
    if body.get("reconciled_manually") is True and not is_manual_reconciled:
        raise ValueError("Invalid manual reconciliation contract on failed ingest receipt")
    if not is_manual_reconciled:
        for req_key in ("total_calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd", "usage_confirmed"):
            if req_key not in model_usage:
                raise ValueError(f"Failed ingest receipt missing required model_usage.{req_key}")
    for tok_key in ("total_calls", "input_tokens", "output_tokens", "total_tokens"):
        if tok_key in model_usage and (not is_non_bool_int(model_usage[tok_key]) or model_usage[tok_key] < 0):
            raise ValueError(f"Invalid model_usage.{tok_key} on failed ingest receipt")
    if (
        {"input_tokens", "output_tokens", "total_tokens"} <= model_usage.keys()
        and model_usage["total_tokens"] != model_usage["input_tokens"] + model_usage["output_tokens"]
    ):
        raise ValueError("model_usage.total_tokens mismatch on failed ingest receipt")
    if "cost_usd" in model_usage:
        cost_val = model_usage["cost_usd"]
        allow_null_unconfirmed = cost_val is None and model_usage.get("usage_confirmed") is False and unknown_se
        if not allow_null_unconfirmed and not is_valid_nonneg_usd(cost_val):
            raise ValueError("Invalid model_usage.cost_usd on failed ingest receipt")
    if model_usage.get("usage_confirmed") is not True and not unknown_se:
        raise ValueError("Unconfirmed model usage cannot have has_unknown_side_effect=False")
    if expected_jobs is not None and len(expected_jobs) != received:
        raise ValueError("Original payload jobs count mismatch")
    seen_indices: set[int] = set()
    for item in failed_items:
        if not isinstance(item, dict):
            raise ValueError("Invalid failed_items entry")
        idx = item.get("item_index")
        item_unknown = item.get("has_unknown_side_effect")
        if (
            not is_non_bool_int(idx)
            or not (0 <= idx < received)
            or idx in seen_indices
            or not isinstance(item_unknown, bool)
        ):
            raise ValueError("Invalid or duplicate item_index in failed_items")
        seen_indices.add(idx)
        if item_unknown and not unknown_se:
            raise ValueError("Item unknown side effect requires batch has_unknown_side_effect=True")
        if expected_jobs is not None and item.get("url") != expected_jobs[idx].get("url"):
            raise ValueError("failed_items URL mismatch against original payload")
    return body


def validate_receipt_response(
    action: str,
    body: Any,
    *,
    expected_received: int | None = None,
    expected_status: str | None = None,
    expected_jobs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate an ingest or trigger-downstream receipt response payload."""
    if not isinstance(body, dict):
        raise ValueError(f"Invalid {action} response: expected JSON object")
    status = body.get("status")
    if expected_status is not None and status != expected_status:
        raise ValueError(f"Unexpected {action} receipt status: {status!r} (expected {expected_status!r})")
    if action == "ingest":
        received = body.get("received")
        saved = body.get("saved")
        if (
            not is_non_bool_int(received)
            or not is_non_bool_int(saved)
            or saved < 0
            or saved > received
            or (expected_received is not None and received != expected_received)
        ):
            raise ValueError("Invalid ingest response schema or counts")
        if status == "success":
            return _validate_ingest_success(body, received, saved, expected_jobs)
        if status == "failed":
            return _validate_ingest_failed(body, received, saved, expected_jobs)
        raise ValueError("Invalid ingest response schema or counts")
    if action == "trigger-downstream":
        triggered = body.get("triggered")
        if (
            status != "triggered"
            or not isinstance(triggered, list)
            or not all(isinstance(x, str) and x.strip() for x in triggered)
            or body.get("error")
            or body.get("error_code")
            or body.get("has_unknown_side_effect") is True
            or (body.get("failed") is not None and body.get("failed") != 0)
        ):
            raise ValueError("Invalid or contradictory trigger-downstream response schema")
        return body
    raise ValueError(f"Unsupported action {action}")


def validate_live_post_success(
    action: str,
    body: Any,
    *,
    expected_jobs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Shared strict validator for live POST /ingest and /trigger-downstream responses and not_found replays."""
    expected_status = "success" if action == "ingest" else "triggered"
    expected_received = len(expected_jobs) if expected_jobs is not None else None
    return validate_receipt_response(
        action,
        body,
        expected_received=expected_received,
        expected_status=expected_status,
        expected_jobs=expected_jobs,
    )
