import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import NotRequired, TypedDict, cast

from ..config.config import get_config
from ..config.logfire_config import get_logger
from .client_manager import get_supabase_client
from .lead_receipt_validation import COST_QUANTUM_USD, parse_nonneg_cost_decimal, quantize_cost_usd

logger = get_logger(__name__)


@dataclass
class ReceiptUsageRecord:
    """In-memory record of a single correlated TokenUsageService.log_usage call."""

    request_id: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    context_type: str | None
    run_id: str | None
    batch_id: str | None
    item_index: int | None


@dataclass
class ReceiptUsageTracker:
    """Thread-safe/async-safe per-batch usage collector for lead ingest correlation."""

    records: list[ReceiptUsageRecord] = field(default_factory=list)
    unconfirmed_items: dict[int | None, str] = field(default_factory=dict)
    seen_request_ids: set[str] = field(default_factory=set)

    def count_for_item(self, item_index: int) -> int:
        return sum(1 for r in self.records if r.item_index == item_index)

    def mark_unconfirmed(self, item_index: int | None, reason: str) -> None:
        existing = self.unconfirmed_items.get(item_index)
        if existing is None:
            self.unconfirmed_items[item_index] = reason
        elif reason not in existing.split(","):
            self.unconfirmed_items[item_index] = f"{existing},{reason}"

    def has_unconfirmed_usage(self, item_index: int | None = None) -> bool:
        bad_cost = any(
            parse_nonneg_cost_decimal(r.cost_usd) is None and (item_index is None or r.item_index in (None, item_index))
            for r in self.records
        )
        if bad_cost or None in self.unconfirmed_items:
            return True
        return bool(self.unconfirmed_items) if item_index is None else (item_index in self.unconfirmed_items)

    def summary(self) -> dict[str, object]:
        reasons = {p for v in self.unconfirmed_items.values() for p in v.split(",") if p}
        parsed = [parse_nonneg_cost_decimal(r.cost_usd) for r in self.records]
        invalid_cost = any(c is None for c in parsed)
        if invalid_cost:
            reasons.add("invalid_record_cost")
        confirmed = not bool(self.unconfirmed_items) and not invalid_cost
        cost_usd = quantize_cost_usd(sum((c for c in parsed if c is not None), Decimal("0"))) if confirmed else None
        return {
            "total_calls": len(self.records), "input_tokens": sum(r.input_tokens for r in self.records),
            "output_tokens": sum(r.output_tokens for r in self.records), "total_tokens": sum(r.input_tokens + r.output_tokens for r in self.records),
            "cost_usd": cost_usd, "cost_status": "confirmed" if confirmed else "unknown",
            "usage_confirmed": confirmed, "unconfirmed_reasons": sorted(reasons),
        }


@dataclass(frozen=True)
class ReceiptUsageScope:
    run_id: str | None = None
    batch_id: str | None = None
    item_index: int | None = None
    tracker: ReceiptUsageTracker | None = None


_receipt_usage_var: ContextVar[ReceiptUsageScope | None] = ContextVar("receipt_usage_scope", default=None)


def get_receipt_usage_scope() -> ReceiptUsageScope | None:
    """Return the active receipt usage scope, if any."""
    return _receipt_usage_var.get()


def mark_active_usage_unconfirmed(reason: str) -> None:
    """Mark the active receipt item/batch usage as unconfirmed if a scope is bound."""
    scope = _receipt_usage_var.get()
    if scope is not None and scope.tracker is not None:
        scope.tracker.mark_unconfirmed(scope.item_index, reason)


@contextmanager
def receipt_usage_scope(
    *,
    run_id: str | None,
    batch_id: str | None,
    item_index: int | None = None,
    tracker: ReceiptUsageTracker | None = None,
) -> Iterator[ReceiptUsageScope]:
    """Bind run/batch/item correlation metadata to async TokenUsageService calls."""
    parent = _receipt_usage_var.get()
    eff_tracker = tracker if tracker is not None else (parent.tracker if parent else None)
    scope = ReceiptUsageScope(
        run_id=run_id if run_id is not None else (parent.run_id if parent else None),
        batch_id=batch_id if batch_id is not None else (parent.batch_id if parent else None),
        item_index=item_index,
        tracker=eff_tracker,
    )
    token = _receipt_usage_var.set(scope)
    try:
        yield scope
    finally:
        _receipt_usage_var.reset(token)


class TokenUsagePayloadDTO(TypedDict):
    request_id: str
    user_id: str | None
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    context_type: str | None
    created_at: str
    run_id: NotRequired[str]
    batch_id: NotRequired[str]
    item_index: NotRequired[int]


class TokenUsageRowDTO(TypedDict):
    cost_usd: NotRequired[float]
    input_tokens: NotRequired[int]
    output_tokens: NotRequired[int]
    created_at: str
    model: str
    provider: str
    user_id: NotRequired[str | None]


class DailyCostAggregationDTO(TypedDict):
    date: str
    cost: float
    tokens: int
    request_count: int
    models: set[str]
    agent_costs: NotRequired[dict[str, float]]


class DailyCostDTO(TypedDict):
    date: str
    cost: float
    tokens: int
    request_count: int
    models: list[str]
    agent_costs: NotRequired[dict[str, float]]


class TokenUsageService:
    @staticmethod
    async def log_usage(
        request_id: str,
        model: str,
        provider: str,
        input_tokens: int,
        output_tokens: int,
        user_id: str | None = None,
        context_type: str | None = None,
        run_id: str | None = None,
        batch_id: str | None = None,
        item_index: int | None = None,
    ) -> None:
        """
        Log token usage to the database with cost calculation.
        This is designed to be "fire and forget" - errors are logged but don't stop execution.
        """
        scope = _receipt_usage_var.get()
        if scope is not None and scope.tracker is not None and request_id in scope.tracker.seen_request_ids:
            return
        eff_run_id = run_id if run_id is not None else (scope.run_id if scope else None)
        eff_batch_id = batch_id if batch_id is not None else (scope.batch_id if scope else None)
        eff_item_index = item_index if item_index is not None else (scope.item_index if scope else None)
        if (
            isinstance(input_tokens, bool)
            or not isinstance(input_tokens, int)
            or input_tokens < 0
            or isinstance(output_tokens, bool)
            or not isinstance(output_tokens, int)
            or output_tokens < 0
        ):
            if scope is not None and scope.tracker is not None:
                scope.tracker.mark_unconfirmed(eff_item_index, "invalid_token_usage_counts")
            logger.warning("Refusing invalid token usage counts: in=%r out=%r", input_tokens, output_tokens)
            return
        try:
            # calculate cost using global config (Phase 4.6.15)
            config = get_config()
            pricing = config.token_pricing

            # Use specific model pricing; track missing pricing when in receipt scope
            from ..config.model_ssot import SYSTEM_MODELS

            rates = pricing.get(model) or pricing.get(model.split("/")[-1])
            if provider == "ollama":
                rates = pricing.get("ollama", {"input": 0, "output": 0})
            rates_known = rates is not None
            if not rates_known:
                if scope is not None and scope.tracker is not None:
                    scope.tracker.mark_unconfirmed(eff_item_index, f"missing_pricing:{model}")
                rates = pricing.get(SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1])

            cost = Decimal(0)
            if rates:
                # (tokens / 1,000,000) * rate, quantized to DB numeric(10,6)
                input_cost = (Decimal(input_tokens) / Decimal(1_000_000)) * Decimal(rates["input"])
                output_cost = (Decimal(output_tokens) / Decimal(1_000_000)) * Decimal(rates["output"])
                cost = (input_cost + output_cost).quantize(COST_QUANTUM_USD, rounding=ROUND_HALF_UP)

            supabase = get_supabase_client()

            payload: TokenUsagePayloadDTO = {
                "request_id": request_id,
                "user_id": user_id,
                "model": model,
                "provider": provider,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": float(cost),
                "context_type": context_type,
                "created_at": "now()",
            }
            if eff_run_id is not None:
                payload["run_id"] = eff_run_id
            if eff_batch_id is not None:
                payload["batch_id"] = eff_batch_id
            if eff_item_index is not None:
                payload["item_index"] = eff_item_index

            from ..repositories.base_repository import BaseRepository

            base_repo = BaseRepository(supabase)

            def _log_to_db() -> bool:
                ok, _ = base_repo.execute_query(
                    supabase.table("token_usage").insert(payload),
                    error_context="Failed to log token usage",
                    require_data=True,
                )
                return ok

            db_ok = await asyncio.to_thread(_log_to_db)
            if scope is not None and scope.tracker is not None:
                if db_ok:
                    scope.tracker.seen_request_ids.add(request_id)
                if db_ok and rates_known:
                    scope.tracker.records.append(ReceiptUsageRecord(
                        request_id=request_id, model=model, provider=provider,
                        input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=float(cost),
                        context_type=context_type, run_id=eff_run_id, batch_id=eff_batch_id, item_index=eff_item_index,
                    ))
                elif not db_ok:
                    scope.tracker.mark_unconfirmed(eff_item_index, "token_usage_persist_failed")

            # --- PHYSICAL XP REWARD SYSTEM (Phase 4.6.15) ---
            if user_id:
                # Check if this user_id belongs to an AI Agent to reward XP
                try:
                    from .agent_registry import FALLBACK_AGENT_CONFIG

                    agent_names = [cfg["name"] for cfg in FALLBACK_AGENT_CONFIG.values()]

                    # We need the display name to award XP via StatsService
                    success, res_dict = base_repo.execute_query(
                        supabase.table("profiles").select("name").eq("id", user_id),
                        error_context="Failed to query profiles for XP",
                    )
                    if success and res_dict.get("data") and res_dict["data"][0]["name"] in agent_names:
                        agent_display_name = str(res_dict["data"][0]["name"])
                        from .stats import StatsService

                        stats_service = StatsService()
                        await stats_service.add_agent_action_log(
                            agent_name=agent_display_name,
                            xp_change=1,  # Micro-reward for model execution
                            message=f"Computational contribution for {context_type or 'general_task'}",
                            details={"token_request_id": request_id, "model": model},
                        )
                except Exception as xp_err:
                    logger.warning(f"XP Reward skipped: {xp_err}")

            if provider != "ollama":
                logger.debug(f"💰 Token Usage Logged: {model} | {input_tokens}/{output_tokens} | ${cost:.6f}")

        except Exception as e:
            # We don't want to break the app if logging fails, but we should know about it.
            if scope is not None and scope.tracker is not None:
                scope.tracker.mark_unconfirmed(eff_item_index, f"token_usage_error:{type(e).__name__}")
            logger.error(f"Failed to log token usage: {e}")

    @staticmethod
    async def get_daily_cost(days: int = 7) -> list[DailyCostDTO]:
        """
        Get daily aggregated cost for the last N days.
        """
        try:
            supabase = get_supabase_client()
            from datetime import UTC, datetime, timedelta

            since = datetime.now(UTC) - timedelta(days=days)

            from ..repositories.base_repository import BaseRepository

            base_repo = BaseRepository(supabase)

            def _fetch_data() -> list[TokenUsageRowDTO]:
                success, res_dict = base_repo.execute_query(
                    supabase.table("token_usage")
                    .select("cost_usd, input_tokens, output_tokens, created_at, model, provider, user_id")
                    .gt("created_at", since.isoformat())
                    .order("created_at", desc=True)
                    .limit(5000),
                    error_context="Failed to fetch token usage",
                )
                return cast(list[TokenUsageRowDTO], res_dict.get("data", []) if success else [])

            data = await asyncio.to_thread(_fetch_data)

            # Aggregate by date
            daily_stats: dict[str, DailyCostAggregationDTO] = {}
            for row in data:
                date_str = row["created_at"].split("T")[0]
                if date_str not in daily_stats:
                    daily_stats[date_str] = {
                        "date": date_str,
                        "cost": 0.0,
                        "tokens": 0,
                        "request_count": 0,
                        "models": set(),
                        "agent_costs": {},
                    }

                daily_stats[date_str]["cost"] += row.get("cost_usd", 0.0)
                daily_stats[date_str]["tokens"] += int(row.get("input_tokens") or 0) + int(row.get("output_tokens") or 0)
                daily_stats[date_str]["request_count"] += 1
                daily_stats[date_str]["models"].add(row["model"])

                agent_costs = daily_stats[date_str].setdefault("agent_costs", {})

                u_id = row.get("user_id")
                if u_id:
                    from .agent_registry import FALLBACK_AGENT_CONFIG, get_agent_config, get_agent_uuid

                    agent_name = str(u_id)
                    for agent_key in FALLBACK_AGENT_CONFIG.keys():
                        if get_agent_uuid(agent_key) == str(u_id):
                            try:
                                dyn_config = get_agent_config(agent_key)
                                if dyn_config is not None:
                                    agent_name = str(dyn_config["name"])
                                else:
                                    agent_name = str(FALLBACK_AGENT_CONFIG[agent_key]["name"])
                            except Exception:
                                agent_name = str(FALLBACK_AGENT_CONFIG[agent_key]["name"])
                            break

                    agent_costs[agent_name] = agent_costs.get(agent_name, 0.0) + row.get("cost_usd", 0.0)

            # Convert to list and sort
            result: list[DailyCostDTO] = []
            for d in sorted(daily_stats.keys()):
                item = daily_stats[d]
                dto_item: DailyCostDTO = {
                    "date": item["date"],
                    "cost": item["cost"],
                    "tokens": item["tokens"],
                    "request_count": item["request_count"],
                    "models": list(item["models"]),
                }
                if "agent_costs" in item and item["agent_costs"]:
                    dto_item["agent_costs"] = item["agent_costs"]
                result.append(dto_item)

            return result

        except Exception as e:
            logger.error(f"Failed to fetch daily cost: {e}")
            return []
