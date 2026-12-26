import json
import math
import os
import re
from contextvars import ContextVar
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from ...config.logfire_config import get_logger
from ...config.model_ssot import SYSTEM_MODELS
from .clients.job104_client import JobData
from .helpers.lead_triage import (  # noqa: F401
    check_pre_llm_hard_filters,
    classify_dual_track,
    detect_title_inflation_warning,
)

logger = get_logger(__name__)
_llm_failure_var: ContextVar[tuple[str | None, bool]] = ContextVar("lead_judge_llm_failure", default=(None, False))


class LeadRoleLevel(StrEnum):
    ARCHITECT_LEAD = "architect_lead"
    IC_EXECUTOR = "ic_executor"
    UNKNOWN = "unknown"


class LeadTechDepth(StrEnum):
    SYSTEM_ARCHITECTURE = "system_architecture"
    SHALLOW_GLUE = "shallow_glue"
    UNKNOWN = "unknown"


class LeadJudgeResult(BaseModel):
    """Structured Layer-2 LLM classification result with non-compensatory rubric dimensions."""

    category: Literal["A", "B", "C", "X"] = "X"  # 合法
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""
    role_level: LeadRoleLevel = LeadRoleLevel.UNKNOWN
    tech_depth: LeadTechDepth = LeadTechDepth.UNKNOWN
    veto_reason: str | None = None
    is_technical_failure: bool = False
    error_code: str | None = None
    has_unknown_side_effect: bool = False

    @property
    def effective_veto_reason(self) -> str | None:
        if self.veto_reason:
            return self.veto_reason
        if self.role_level == LeadRoleLevel.IC_EXECUTOR:
            return f"role_level:{LeadRoleLevel.IC_EXECUTOR.value}"
        if self.tech_depth == LeadTechDepth.SHALLOW_GLUE:
            return f"tech_depth:{LeadTechDepth.SHALLOW_GLUE.value}"
        return None

    @property
    def is_qualified(self) -> bool:
        return self.category in ("A", "B") and self.effective_veto_reason is None


def _tech_fail_result(reason: str, error_code: str) -> LeadJudgeResult:
    return LeadJudgeResult(
        category="X",
        confidence=0.0,
        reason=reason,
        is_technical_failure=True,
        error_code=error_code,
    )


def parse_judge_response(raw: str | None) -> LeadJudgeResult:
    """Parse structured JSON output from ALICE_LEAD_JUDGE. Fail-safe to category='X' on invalid output."""
    if not raw or not raw.strip():
        return _tech_fail_result("Empty judge response", "judge_empty_response")

    text = raw.strip()
    fence_match = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    candidate = fence_match.group(1) if fence_match else text
    if not candidate.startswith("{"):
        return _tech_fail_result(f"Unparseable judge output: {text[:120]}", "judge_non_object_json")

    try:
        data = json.loads(candidate)
    except Exception:
        return _tech_fail_result(f"Unparseable judge output: {text[:120]}", "judge_invalid_json")

    if not isinstance(data, dict):
        return _tech_fail_result(f"Non-object JSON: {text[:120]}", "judge_non_object_json")
    raw_cat = data.get("category")
    cat = str(raw_cat).strip().upper() if raw_cat is not None else ""
    if not cat:
        return _tech_fail_result("Missing judge category", "judge_missing_category")
    if cat not in ("A", "B", "C", "X"):
        return _tech_fail_result(f"Unknown judge category: {cat[:32]}", "judge_unknown_category")

    role_raw = str(data.get("role_level", LeadRoleLevel.UNKNOWN.value)).strip().lower()
    try:
        role_level = LeadRoleLevel(role_raw)
    except ValueError:
        role_level = LeadRoleLevel.UNKNOWN
    depth_raw = str(data.get("tech_depth", LeadTechDepth.UNKNOWN.value)).strip().lower()
    try:
        tech_depth = LeadTechDepth(depth_raw)
    except ValueError:
        tech_depth = LeadTechDepth.UNKNOWN

    raw_conf_val = data.get("confidence", 0.0)
    if isinstance(raw_conf_val, bool):
        return _tech_fail_result(f"Invalid bool confidence: {text[:120]}", "judge_invalid_confidence")
    try:
        raw_conf = float(raw_conf_val)
    except (TypeError, ValueError):
        return _tech_fail_result("Non-numeric confidence", "judge_invalid_confidence")
    if not math.isfinite(raw_conf) or not (0.0 <= raw_conf <= 1.0):
        return _tech_fail_result(f"Out-of-range or non-finite confidence: {text[:120]}", "judge_invalid_confidence")

    reason = str(data.get("reason") or "").strip() or "No reason provided"
    veto_reason: str | None = None
    if role_level == LeadRoleLevel.IC_EXECUTOR:
        veto_reason = f"role_level:{LeadRoleLevel.IC_EXECUTOR.value}"
    elif tech_depth == LeadTechDepth.SHALLOW_GLUE:
        veto_reason = f"tech_depth:{LeadTechDepth.SHALLOW_GLUE.value}"
    return LeadJudgeResult(
        category=cat,  # type: ignore[arg-type]
        confidence=raw_conf,
        reason=reason,
        role_level=role_level,
        tech_depth=tech_depth,
        veto_reason=veto_reason,
        is_technical_failure=False,
    )





class LeadEvaluator:
    """
    Evaluates job leads using AI, RAG, and Vector Similarity.
    Separated from JobBoardService to maintain Single Responsibility Principle.
    """

    def __init__(self, rate_limiter: Any):
        self.rate_limiter = rate_limiter
        self._core_text_cache: str | None = None
        self._baseline_embedding_cache: list[float] | None = None

    @staticmethod
    def cosine_similarity(vec1: list[float], vec2: list[float]) -> float:
        dot = sum(a * b for a, b in zip(vec1, vec2, strict=False))
        norm1 = math.sqrt(sum(a * a for a in vec1))
        norm2 = math.sqrt(sum(b * b for b in vec2))
        return dot / (norm1 * norm2) if norm1 and norm2 else 0.0

    async def get_core_text(self) -> str | None:
        if self._core_text_cache is not None:
            return self._core_text_cache

        # 多路徑陣列探測法相容 Host 與 Docker
        possible_paths = [
            "/app/AGENTS.md",  # Docker 環境
            str(Path(__file__).resolve().parent.parent.parent.parent.parent.parent / "AGENTS.md"),  # 本機開發環境
        ]

        agents_md_path = None
        for p in possible_paths:
            if os.path.exists(p):
                agents_md_path = p
                break

        if not agents_md_path:
            logger.error("Could not find AGENTS.md in any of the probe paths!")
            return None

        try:
            with open(agents_md_path, encoding="utf-8") as f:
                content = f.read()
                # SSOT: Fallback to first 2000 chars to avoid brittle markdown section parsing
                core_text = "Archon Core Capabilities:\n" + content[:2000]
                self._core_text_cache = core_text
                return self._core_text_cache
        except Exception as e:
            logger.error(f"Failed to read AGENTS.md for core text: {e}")
            return None

    async def generate_llm_response(
        self,
        prompt_name: str,
        default_prompt: str,
        format_kwargs: dict[str, Any],
        estimated_tokens: int = 500,
        max_retries: int = 3,
        initial_delay: float = 2.0,
    ) -> str | None:
        try:
            import uuid

            from google import genai

            from ...services.llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys
            from ...services.prompt_service import prompt_service
            from ...services.token_usage_service import TokenUsageService, mark_active_usage_unconfirmed

            _llm_failure_var.set((None, False))
            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                logger.error("GEMINI_API_KEY and GOOGLE_API_KEY missing.")
                _llm_failure_var.set(("judge_missing_api_key", False))
                return None

            prompt_template = prompt_service.get_prompt(prompt_name)
            prompt = prompt_template.format(**format_kwargs)

            async with self.rate_limiter.semaphore:
                await self.rate_limiter.acquire(estimated_tokens=estimated_tokens)
                response = await generate_content_with_fallback(
                    model=SYSTEM_MODELS["DEFAULT_TEXT"],
                    contents=prompt,
                    candidate_keys=candidate_keys,
                    max_retries=max_retries,
                    initial_delay=initial_delay,
                    client_cls=genai.Client,
                    context_label=f"LeadEvaluator({prompt_name})",
                )

            meta = getattr(response, "usage_metadata", None) if response else None
            in_tok = getattr(meta, "prompt_token_count", None) if meta is not None else None
            out_tok = getattr(meta, "candidates_token_count", None) if meta is not None else None
            if (
                isinstance(in_tok, int)
                and not isinstance(in_tok, bool)
                and isinstance(out_tok, int)
                and not isinstance(out_tok, bool)
            ):
                try:
                    await TokenUsageService.log_usage(
                        request_id=str(uuid.uuid4()),
                        model=SYSTEM_MODELS["DEFAULT_TEXT"],
                        provider="gemini",
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        context_type=f"lead_evaluator_{prompt_name}",
                    )
                except Exception as ex:
                    mark_active_usage_unconfirmed(f"llm_usage_log_error:{type(ex).__name__}")
                    logger.warning(f"Failed to log token usage: {ex}")
            else:
                mark_active_usage_unconfirmed(f"missing_usage_metadata:{prompt_name}")

            content = response.text if response else None
            return str(content).strip() if content else None
        except Exception as e:
            logger.error(f"LLM generation failed for {prompt_name}: {e}")
            _llm_failure_var.set((f"llm_transport_{type(e).__name__}", True))
            return None

    async def get_hyde_baseline_embedding(self) -> list[float] | None:
        if self._baseline_embedding_cache is not None:
            return self._baseline_embedding_cache

        from ...services.embeddings.embedding_service import create_embedding

        core_text = await self.get_core_text()
        if not core_text:
            return None

        from ...prompts import ALICE_HYDE_BASELINE_DEFAULT
        llm_text = await self.generate_llm_response(
            prompt_name="ALICE_HYDE_BASELINE",
            default_prompt=ALICE_HYDE_BASELINE_DEFAULT,
            format_kwargs={"core_text": core_text},
            estimated_tokens=500,
            max_retries=3
        )
        hyde_text = llm_text if llm_text else core_text

        try:
            self._baseline_embedding_cache = await create_embedding(hyde_text)
            return self._baseline_embedding_cache
        except Exception as e:
            logger.error(f"Failed to generate HyDE baseline: {e}")
            return None

    async def evaluate_lead_structured(self, job: JobData) -> LeadJudgeResult:
        """Layer 2: Structured classification (A/B/C/X) via Decisions API with fallback to generative LLM."""
        core_text = await self.get_core_text()
        if not core_text:
            return _tech_fail_result("Missing AGENTS.md core text", "judge_missing_core_text")

        from ...prompts import ALICE_LEAD_ICP_CRITERIA, ALICE_LEAD_JUDGE_DEFAULT
        from ..llm.decisions_client import DecisionsUnavailableError, decisions_client

        desc_snippet = (job.description_full or job.description or "")[:1000]
        meta_lines = [
            f"Location: {job.location}" if job.location else None,
            f"Salary: {job.salary}" if job.salary else None,
            f"Employees: {job.company_employees}" if job.company_employees else None,
            f"Industry: {job.industry}" if job.industry else None,
        ]
        meta_block = "\n".join(line for line in meta_lines if line)
        enriched_desc = f"{meta_block}\n\n{desc_snippet}" if meta_block else desc_snippet

        try:
            decision = await decisions_client.classify_choice(
                input_text=(
                    f"Company Core Capabilities:\n{core_text}\n\n"
                    f"Job Title: {job.title}\nCompany: {job.company}\n"
                    f"Job Metadata & Description:\n{enriched_desc}"
                ),
                question_key="icp_category",
                instructions="Classify this hiring company into A, B, C, or X based on the ICP criteria.",
                criteria=ALICE_LEAD_ICP_CRITERIA,
                context_type="lead_evaluator_ALICE_LEAD_DECISION",
            )
            if decision.choice in ("C", "X"):
                return LeadJudgeResult(
                    category=decision.choice,  # type: ignore[arg-type]
                    confidence=decision.confidence,
                    reason=f"Decisions API ({decision.choice}類, 信心 {decision.confidence:.0%})",
                )
            logger.info(
                "LeadEvaluator: Decisions API returned %s; running ALICE_LEAD_JUDGE rubric for role_level/tech_depth gate.",
                decision.choice,
            )
        except DecisionsUnavailableError as err:
            logger.warning(f"LeadEvaluator: Decisions API unavailable, falling back to ALICE_LEAD_JUDGE: {err}")

        from ..token_usage_service import get_receipt_usage_scope, mark_active_usage_unconfirmed

        scope = get_receipt_usage_scope()
        before_confirmed = (
            scope.tracker.count_for_item(scope.item_index)
            if scope and scope.tracker and scope.item_index is not None
            else 0
        )
        token = _llm_failure_var.set((None, False))
        try:
            content = await self.generate_llm_response(
                prompt_name="ALICE_LEAD_JUDGE",
                default_prompt=ALICE_LEAD_JUDGE_DEFAULT,
                format_kwargs={"core_text": core_text, "title": job.title, "desc": enriched_desc},
                estimated_tokens=500,
                max_retries=3,
            )
            err_code, unknown_se = _llm_failure_var.get()
        finally:
            _llm_failure_var.reset(token)

        if err_code != "judge_missing_api_key" and scope and scope.tracker and scope.item_index is not None:
            if scope.tracker.count_for_item(scope.item_index) == before_confirmed:
                mark_active_usage_unconfirmed("judge_usage_unconfirmed")

        result = parse_judge_response(content)
        usage_unconfirmed = bool(scope and scope.tracker and scope.tracker.has_unconfirmed_usage(scope.item_index))
        if result.is_technical_failure and (err_code is not None or usage_unconfirmed):
            return result.model_copy(
                update={
                    "error_code": err_code or result.error_code,
                    "has_unknown_side_effect": unknown_se or usage_unconfirmed,
                }
            )
        return result

    async def llm_judge(self, job: JobData) -> bool:
        result = await self.evaluate_lead_structured(job)
        return result.is_qualified

    async def infer_need(self, job: JobData) -> str:
        from ...prompts import ALICE_INFER_NEED_DEFAULT

        content = await self.generate_llm_response(
            prompt_name="ALICE_INFER_NEED",
            default_prompt=ALICE_INFER_NEED_DEFAULT,
            format_kwargs={
                "title": job.title,
                "company": job.company,
                "desc": (job.description_full or job.description)
            },
            estimated_tokens=400,
            max_retries=4
        )

        return str(content).strip() if content else f"Hiring for {job.title}"
