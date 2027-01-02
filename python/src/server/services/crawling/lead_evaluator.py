import math
import os
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from ...config.logfire_config import get_logger
from ...config.model_ssot import SYSTEM_MODELS
from .clients.job104_client import JobData
from .helpers.lead_judge_parser import (  # noqa: F401
    LeadJudgeOutputSchema,
    LeadJudgeResult,
    LeadRoleLevel,
    LeadTechDepth,
    _tech_fail_result,
    build_alice_lead_judge_config,
    extract_response_diagnostics,
    format_safe_error_detail,
    parse_judge_response,
)
from .helpers.lead_triage import (  # noqa: F401
    check_pre_llm_hard_filters,
    classify_dual_track,
    detect_title_inflation_warning,
)

logger = get_logger(__name__)
_llm_failure_var: ContextVar[tuple[str | None, bool]] = ContextVar("lead_judge_llm_failure", default=(None, False))
_llm_response_diag_var: ContextVar[dict[str, Any] | None] = ContextVar("lead_judge_response_diag", default=None)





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
            _llm_response_diag_var.set(None)
            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                logger.error("GEMINI_API_KEY and GOOGLE_API_KEY missing.")
                _llm_failure_var.set(("judge_missing_api_key", False))
                return None

            prompt_template = prompt_service.get_prompt(prompt_name)
            prompt = prompt_template.format(**format_kwargs)
            judge_cfg = build_alice_lead_judge_config() if prompt_name == "ALICE_LEAD_JUDGE" else None

            async with self.rate_limiter.semaphore:
                await self.rate_limiter.acquire(estimated_tokens=estimated_tokens)
                response = await generate_content_with_fallback(
                    model=SYSTEM_MODELS["DEFAULT_TEXT"],
                    contents=prompt,
                    config=judge_cfg,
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
            _llm_response_diag_var.set(extract_response_diagnostics(response, content if isinstance(content, str) else None))
            return str(content).strip() if content else None
        except Exception as e:
            logger.error(f"LLM generation failed for {prompt_name}: {type(e).__name__}")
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
        diag_token = _llm_response_diag_var.set(None)
        try:
            content = await self.generate_llm_response(
                prompt_name="ALICE_LEAD_JUDGE",
                default_prompt=ALICE_LEAD_JUDGE_DEFAULT,
                format_kwargs={"core_text": core_text, "title": job.title, "desc": enriched_desc},
                estimated_tokens=500,
                max_retries=3,
            )
            err_code, unknown_se = _llm_failure_var.get()
            resp_diag = _llm_response_diag_var.get()
        finally:
            _llm_failure_var.reset(token)
            _llm_response_diag_var.reset(diag_token)

        if err_code != "judge_missing_api_key" and scope and scope.tracker and scope.item_index is not None:
            if scope.tracker.count_for_item(scope.item_index) == before_confirmed:
                mark_active_usage_unconfirmed("judge_usage_unconfirmed")

        result = parse_judge_response(content, response_diagnostics=resp_diag)
        usage_unconfirmed = bool(scope and scope.tracker and scope.tracker.has_unconfirmed_usage(scope.item_index))
        if result.is_technical_failure and (err_code is not None or usage_unconfirmed):
            eff_code = err_code or result.error_code or "judge_technical_failure"
            eff_detail = format_safe_error_detail(eff_code, result.diagnostics or resp_diag) if err_code else result.error_detail
            return result.model_copy(
                update={
                    "error_code": eff_code,
                    "error_detail": eff_detail,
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
