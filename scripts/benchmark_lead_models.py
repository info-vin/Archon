#!/usr/bin/env python3
"""Lead classification model benchmark harness (Phase 5.24).

Measures schema validity rate, grade agreement rate against a calibration
dataset, and latency (avg / p95) using Model SSOT defaults (zero hardcoding).
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))

from src.server.config.model_ssot import get_model_path  # noqa: E402
from src.server.prompts import ALICE_LEAD_ICP_CRITERIA  # noqa: E402

VALID_GRADES = frozenset({"A", "B", "C", "X"})


@dataclass(frozen=True)
class BenchmarkCase:
    """Single labeled lead sample from a calibration dataset."""

    case_id: str
    title: str
    company: str
    description: str
    expected_grade: str


@dataclass(frozen=True)
class ModelPrediction:
    """Outcome of evaluating one BenchmarkCase with one candidate model."""

    predicted_grade: str | None
    schema_valid: bool
    latency_ms: float
    error: str | None = None


@dataclass(frozen=True)
class ModelBenchmarkReport:
    """Aggregated benchmark metrics for a single model."""

    model: str
    total: int
    schema_valid: int
    schema_success_rate: float
    exact_match: int
    agreement_rate: float
    avg_latency_ms: float
    p95_latency_ms: float


def resolve_candidate_models(models_arg: str | None = None) -> list[str]:
    """Resolve candidate model identifiers from CLI, env, or Model SSOT."""
    raw = models_arg if models_arg is not None else (os.getenv("BENCHMARK_LEAD_MODELS") or "")
    parsed = [m.strip() for m in raw.split(",") if m.strip()]
    if parsed:
        return parsed
    return [
        get_model_path("DECISION_MODEL"),
        get_model_path("DEFAULT_TEXT"),
    ]


def load_calibration_dataset(
    dataset_path: Path,
    *,
    limit: int | None = None,
) -> list[BenchmarkCase]:
    """Load labeled calibration samples from a JSON file."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError("Calibration dataset JSON must be a list of objects.")

    cases: list[BenchmarkCase] = []
    for idx, item in enumerate(raw_items):
        if limit is not None and len(cases) >= limit:
            break
        grade = str(item.get("expected_grade", "")).strip().upper()
        if grade not in VALID_GRADES:
            raise ValueError(f"Row {idx} has invalid expected_grade: {grade!r}")
        cases.append(
            BenchmarkCase(
                case_id=str(item.get("id") or idx + 1),
                title=str(item.get("title", "")),
                company=str(item.get("company", "")),
                description=str(item.get("description", "")),
                expected_grade=grade,
            )
        )
    return cases


def compute_benchmark_metrics(
    model: str,
    cases: Sequence[BenchmarkCase],
    predictions: Sequence[ModelPrediction],
) -> ModelBenchmarkReport:
    """Compute schema success rate, grade agreement, and latency stats."""
    if len(cases) != len(predictions):
        raise ValueError("cases and predictions must have identical length.")

    total = len(cases)
    if total == 0:
        return ModelBenchmarkReport(
            model=model,
            total=0,
            schema_valid=0,
            schema_success_rate=0.0,
            exact_match=0,
            agreement_rate=0.0,
            avg_latency_ms=0.0,
            p95_latency_ms=0.0,
        )

    schema_valid = sum(1 for p in predictions if p.schema_valid)
    exact_match = sum(
        1
        for case, pred in zip(cases, predictions, strict=True)
        if pred.schema_valid and pred.predicted_grade == case.expected_grade
    )
    latencies = sorted(pred.latency_ms for pred in predictions)
    avg_latency = sum(latencies) / total
    p95_index = min(total - 1, max(0, math.ceil(0.95 * total) - 1))

    return ModelBenchmarkReport(
        model=model,
        total=total,
        schema_valid=schema_valid,
        schema_success_rate=round(schema_valid / total, 4),
        exact_match=exact_match,
        agreement_rate=round(exact_match / total, 4),
        avg_latency_ms=round(avg_latency, 2),
        p95_latency_ms=round(latencies[p95_index], 2),
    )


PredictorFn = Callable[[str, BenchmarkCase], Awaitable[ModelPrediction]]


async def _default_predictor(model: str, case: BenchmarkCase) -> ModelPrediction:
    from src.server.services.llm.decisions_client import decide_with_gemini

    prompt = f"職缺：{case.title}\n公司：{case.company}\n內容：{case.description}"
    started = time.perf_counter()
    try:
        grade = await decide_with_gemini(
            prompt=prompt,
            criteria=ALICE_LEAD_ICP_CRITERIA,
            model_override=model,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        normalized = str(grade).strip().upper() if grade else None
        is_valid = normalized in VALID_GRADES
        return ModelPrediction(
            predicted_grade=normalized if is_valid else None,
            schema_valid=is_valid,
            latency_ms=elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ModelPrediction(
            predicted_grade=None,
            schema_valid=False,
            latency_ms=elapsed_ms,
            error=type(exc).__name__,
        )


async def run_benchmark(
    *,
    models: Sequence[str],
    cases: Sequence[BenchmarkCase],
    dry_run: bool = False,
    predictor: PredictorFn | None = None,
) -> list[ModelBenchmarkReport]:
    """Evaluate all candidate models against the calibration cases."""
    if dry_run:
        return [
            compute_benchmark_metrics(
                model,
                cases,
                [
                    ModelPrediction(
                        predicted_grade=case.expected_grade,
                        schema_valid=True,
                        latency_ms=0.0,
                    )
                    for case in cases
                ],
            )
            for model in models
        ]

    eval_fn = predictor or _default_predictor
    reports: list[ModelBenchmarkReport] = []
    for model in models:
        predictions = [await eval_fn(model, case) for case in cases]
        reports.append(compute_benchmark_metrics(model, cases, predictions))
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark lead scoring models.")
    parser.add_argument("--dataset", type=str, default=os.getenv("BENCHMARK_DATASET_PATH", ""))
    parser.add_argument("--models", type=str, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.dataset:
        raise RuntimeError("Dataset path must be set via --dataset or BENCHMARK_DATASET_PATH.")

    models = resolve_candidate_models(args.models)
    cases = load_calibration_dataset(Path(args.dataset), limit=args.limit)
    reports = asyncio.run(run_benchmark(models=models, cases=cases, dry_run=args.dry_run))
    print(json.dumps([r.__dict__ for r in reports], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
