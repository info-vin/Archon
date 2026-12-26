"""Final contract parity tests: failed_items and complete 6-field model_usage on backend & mini."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvester_receipts import validate_receipt_items_list, validate_receipt_response  # noqa: E402

from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from tests.server.p2_review_closure_helpers import UsageMemDB, make_job, seed_batch_items_and_usage  # noqa: E402


def _full_failed_receipt(
    jobs: list[dict[str, Any]],
    *,
    failed_indices: list[int] | None = None,
    mu_override: dict[str, Any] | None = None,
    drop_mu_key: str | None = None,
    failed_items_override: list[dict[str, Any]] | None = None,
    failed_count_override: int | None = None,
) -> dict[str, Any]:
    f_idx = [1] if failed_indices is None else failed_indices
    f_items = (
        [
            {
                "item_index": idx,
                "url": jobs[idx]["url"],
                "stage": "layer2_llm_judge",
                "error_code": "judge_err",
                "has_unknown_side_effect": False,
            }
            for idx in f_idx
        ]
        if failed_items_override is None
        else failed_items_override
    )
    n = len(jobs)
    f_cnt = len(f_idx) if failed_count_override is None else failed_count_override
    mu: dict[str, Any] = {
        "total_calls": n + 1,
        "input_tokens": n * 100 + 50,
        "output_tokens": n * 20 + 10,
        "total_tokens": n * 120 + 60,
        "cost_usd": round(n * 0.001 + 0.002, 6),
        "usage_confirmed": True,
    }
    if mu_override:
        mu.update(mu_override)
    if drop_mu_key is not None:
        mu.pop(drop_mu_key, None)
    return {
        "status": "failed",
        "received": n,
        "saved": 0,
        "rejected": n - f_cnt,
        "skipped_existing": 0,
        "failed": f_cnt,
        "has_unknown_side_effect": False,
        "failed_items": f_items,
        "model_usage": mu,
    }


def _check_mini_failed(resp: dict[str, Any], items: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> bool:
    try:
        validated = validate_receipt_response(
            "ingest", resp, expected_received=len(jobs), expected_status="failed", expected_jobs=jobs
        )
        validate_receipt_items_list(items, jobs, expected_response=validated)
        return True
    except ValueError:
        return False


@pytest.mark.asyncio
async def test_final_contract_valid_complete_failed_receipt_passes_both_backend_and_mini() -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-ok", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id="r-ok", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-ok")
    assert rep["run_status"] == "completed_with_failures"
    assert rep["token_usage"]["usage_confirmed"] is True
    assert _check_mini_failed(resp, db.items, jobs) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case_name,override_kwargs",
    [
        ("wrong_index", {"failed_items_override": [{"item_index": 0, "url": "https://www.104.com.tw/job/r6-0", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("duplicate_index", {"failed_count_override": 2, "failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}, {"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("out_of_range_index", {"failed_items_override": [{"item_index": 9, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("url_mismatch", {"failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/wrong", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("missing_url", {"failed_items_override": [{"item_index": 1, "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": False}]}),
        ("item_unknown_se_batch_false", {"failed_items_override": [{"item_index": 1, "url": "https://www.104.com.tw/job/r6-1", "stage": "layer2_llm_judge", "error_code": "e", "has_unknown_side_effect": True}]}),
        ("count_mismatch", {"failed_count_override": 2}),
    ],
)
async def test_final_contract_failed_items_parity_backend_and_mini(
    case_name: str, override_kwargs: dict[str, Any]
) -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], **override_kwargs)
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-fi-{case_name}", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id=f"r-fi-{case_name}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-fi-{case_name}")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_count_key", ["rejected", "skipped_existing"])
async def test_final_contract_failed_receipt_missing_category_counts_rejected_both_ends(
    missing_count_key: str,
) -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    resp.pop(missing_count_key)
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-mc-{missing_count_key}", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id=f"r-mc-{missing_count_key}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-mc-{missing_count_key}")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing_key",
    ["total_calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd", "usage_confirmed"],
)
async def test_final_contract_normal_failed_receipt_missing_any_usage_key_rejected(missing_key: str) -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], drop_mu_key=missing_key)
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-miss-{missing_key}", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id=f"r-miss-{missing_key}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, f"r-miss-{missing_key}")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_mu",
    [
        {"cost_usd": float("nan")},
        {"cost_usd": float("inf")},
        {"cost_usd": -0.001},
        {"total_calls": True},
        {"input_tokens": "250"},
    ],
)
async def test_final_contract_invalid_usage_types_rejected_both_ends(bad_mu: dict[str, Any]) -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1], mu_override=bad_mu)
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-bad-mu", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id="r-bad-mu", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-bad-mu")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item_idx,url_mode",
    [
        (1, "null"),
        (1, "missing"),
        (0, "null"),
        (0, "missing"),
    ],
)
async def test_final_contract_item_source_job_url_required_for_all_items(item_idx: int, url_mode: str) -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": f"r-url-{item_idx}-{url_mode}", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id=f"r-url-{item_idx}-{url_mode}", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    if url_mode == "null":
        db.items[item_idx]["source_job_url"] = None
    else:
        db.items[item_idx].pop("source_job_url", None)

    rep = await build_run_reconciliation_report(lambda: db, f"r-url-{item_idx}-{url_mode}")
    assert rep["run_status"] == "inconsistent"
    assert rep["token_usage"]["usage_confirmed"] is False
    assert rep["token_usage"]["cost_usd"] is None
    assert f"invalid_item_url:b1:{item_idx}" in rep["receipts"][0]["unconfirmed_reasons"]
    assert _check_mini_failed(resp, db.items, jobs) is False


@pytest.mark.asyncio
async def test_final_contract_manual_reconcile_requires_explicit_flags() -> None:
    jobs = [make_job(0).model_dump(mode="json"), make_job(1).model_dump(mode="json")]
    resp = _full_failed_receipt(jobs, failed_indices=[1])
    resp["reconciled_manually"] = True
    resp["model_usage"] = {"usage_confirmed": True}
    db = UsageMemDB()
    db.receipts.append({"action": "ingest", "run_id": "r-man-bad", "batch_id": "b1", "status": "failed", "response": resp})
    seed_batch_items_and_usage(db, run_id="r-man-bad", batch_id="b1", jobs=jobs, saved_count=0, failed_index=1)
    rep = await build_run_reconciliation_report(lambda: db, "r-man-bad")
    assert rep["token_usage"]["usage_confirmed"] is False
    assert _check_mini_failed(resp, db.items, jobs) is False
