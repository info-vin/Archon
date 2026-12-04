import json
import math
import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from ...config.logfire_config import get_logger
from ...config.model_ssot import SYSTEM_MODELS
from ...schemas.settings import CrawlerJobConfig
from ..shared_constants import LeadTrackEnum
from .clients.job104_client import JobData

logger = get_logger(__name__)


class LeadJudgeResult(BaseModel):
    """Structured Layer-2 LLM classification result (Phase 5.14: A/B/C/X + G4 reason)."""

    category: Literal["A", "B", "C", "X"] = "X"  # 合法
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""

    @property
    def is_qualified(self) -> bool:
        return self.category in ("A", "B")


def parse_judge_response(raw: str | None) -> LeadJudgeResult:
    """Parse structured JSON output from ALICE_LEAD_JUDGE. Fail-safe to category='X' on invalid output."""
    if not raw or not raw.strip():
        return LeadJudgeResult(category="X", confidence=0.0, reason="Empty judge response")

    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fence_match.group(1) if fence_match else text
    if not candidate.startswith("{"):
        brace_match = re.search(r"\{.*\}", candidate, re.DOTALL)
        if brace_match:
            candidate = brace_match.group(0)

    try:
        data = json.loads(candidate)
        if not isinstance(data, dict):
            return LeadJudgeResult(category="X", confidence=0.0, reason=f"Non-object JSON: {text[:120]}")
        cat = str(data.get("category", "X")).strip().upper()
        if cat not in ("A", "B", "C", "X"):
            cat = "X"
        raw_conf = float(data.get("confidence", 0.0))
        conf = max(0.0, min(1.0, raw_conf))
        reason = str(data.get("reason") or "").strip() or "No reason provided"
        return LeadJudgeResult(category=cat, confidence=conf, reason=reason)  # type: ignore[arg-type]
    except Exception:
        return LeadJudgeResult(category="X", confidence=0.0, reason=f"Unparseable judge output: {text[:120]}")


def _split_csv_lower(raw: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _split_csv_exact(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _is_region_eligible(
    location_text: str,
    is_remote: bool,
    allowed_regions: tuple[str, ...],
    excluded_regions: tuple[str, ...],
) -> bool:
    """Shared DRY region eligibility check for David and Alice tracks."""
    if is_remote:
        return True
    if excluded_regions and any(r in location_text for r in excluded_regions):
        return False
    if allowed_regions:
        return any(r in location_text for r in allowed_regions)
    return True


def _evaluate_hard_filters_and_regions(job: JobData, cfg: CrawlerJobConfig) -> tuple[bool, str, bool, bool]:
    """Evaluate zero-LLM-cost hard filters and track region eligibility from SSOT settings."""
    exclude_titles = _split_csv_lower(cfg.dual_track_exclude_title_keywords)
    exclude_salaries = _split_csv_exact(cfg.dual_track_exclude_salary_keywords)
    title_lower = (job.title or "").lower()
    salary_text = job.salary or ""
    if any(kw in title_lower for kw in exclude_titles):
        return False, "excluded_title", False, False
    if any(kw in salary_text for kw in exclude_salaries):
        return False, "excluded_salary", False, False

    remote_keywords = _split_csv_lower(cfg.dual_track_remote_keywords)
    location_text = job.location or ""
    combined_remote_text = f"{job.title or ''} {location_text} {job.description or ''}".lower()
    is_remote = any(kw in combined_remote_text for kw in remote_keywords)

    david_ok = _is_region_eligible(
        location_text, is_remote, _split_csv_exact(cfg.david_allowed_regions), _split_csv_exact(cfg.david_excluded_regions)
    )
    alice_ok = _is_region_eligible(
        location_text, is_remote, _split_csv_exact(cfg.alice_allowed_regions), _split_csv_exact(cfg.alice_excluded_regions)
    )
    if location_text.strip() and not david_ok and not alice_ok:
        return False, "out_of_region", False, False
    return True, "", david_ok, alice_ok


def check_pre_llm_hard_filters(job: JobData, config: CrawlerJobConfig | None = None) -> tuple[bool, str]:
    """Return (True, '') if job passes zero-false-negative pre-LLM hard filters (title/salary/region)."""
    ok, reason, _, _ = _evaluate_hard_filters_and_regions(job, config or CrawlerJobConfig())
    return ok, reason


def detect_title_inflation_warning(
    title: str,
    employees: str | None,
    salary: str | None,
    config: CrawlerJobConfig | None = None,
) -> str | None:
    """Warn when a senior/architect title appears alongside small headcount or sub-market monthly salary."""
    cfg = config or CrawlerJobConfig()
    title_lower = (title or "").lower()
    if not any(kw in title_lower for kw in _split_csv_lower(cfg.david_senior_title_keywords)):
        return None
    emp_nums = [int(n) for n in re.findall(r"\d+", employees or "")]
    if emp_nums and max(emp_nums) < cfg.david_title_inflation_min_employees:
        return f"⚠️ 規模與高階頭銜落差警示（規模 {employees}，建議先核實資本額與實際職責）"
    sal_text = salary or ""
    wan_match = re.search(r"(\d+(?:\.\d+)?)\s*萬", sal_text)
    if wan_match and float(wan_match.group(1)) * 10000 < cfg.david_title_inflation_min_salary:
        return f"⚠️ 薪資與高階頭銜落差警示（{sal_text}，建議先核實實際薪資帶）"
    num_match = re.search(r"(\d[\d,]{3,})", sal_text)
    if num_match and int(num_match.group(1).replace(",", "")) < cfg.david_title_inflation_min_salary:
        return f"⚠️ 薪資與高階頭銜落差警示（{sal_text}，建議先核實實際薪資帶）"
    return None


def classify_dual_track(
    job: JobData,
    category: str,
    config: CrawlerJobConfig | None = None,
    judge_reason: str = "",
    excluded_companies: set[str] | None = None,
) -> str:
    """Classify a 104 job into dual-track targets using CrawlerJobConfig SSOT settings."""
    cfg = config or CrawlerJobConfig()
    hard_ok, _, david_region_ok, alice_region_ok = _evaluate_hard_filters_and_regions(job, cfg)
    if not hard_ok:
        return LeadTrackEnum.REJECTED.value

    reason_excluded_kws = _split_csv_lower(cfg.david_exclude_reason_keywords)
    content_excluded_kws = _split_csv_lower(cfg.david_exclude_content_keywords)
    david_haystack = f"{job.company} {job.title} {job.industry or ''} {job.description_full or job.description or ''}".lower()
    company_key = (job.company or "").strip().lower()
    david_blocked = (
        bool(excluded_companies and company_key in excluded_companies)
        or any(kw in david_haystack for kw in content_excluded_kws)
    )
    alice_eligible = (category in ("A", "B")) and alice_region_ok
    is_c_excluded_for_david = category == "C" and any(
        kw in (judge_reason or "").lower() for kw in reason_excluded_kws
    )

    if david_region_ok and not david_blocked and alice_eligible:
        return LeadTrackEnum.BOTH.value
    if david_region_ok and not david_blocked and category != "X" and not is_c_excluded_for_david:
        return LeadTrackEnum.DAVID.value
    if alice_eligible:
        return LeadTrackEnum.ALICE.value
    return LeadTrackEnum.REJECTED.value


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
            from ...services.token_usage_service import TokenUsageService

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                logger.error("GEMINI_API_KEY and GOOGLE_API_KEY missing.")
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

            if response and hasattr(response, 'usage_metadata') and response.usage_metadata:
                try:
                    meta = response.usage_metadata
                    await TokenUsageService.log_usage(
                        request_id=str(uuid.uuid4()),
                        model=SYSTEM_MODELS["DEFAULT_TEXT"],
                        provider="gemini",
                        input_tokens=getattr(meta, "prompt_token_count", 0),
                        output_tokens=getattr(meta, "candidates_token_count", 0),
                        context_type=f"lead_evaluator_{prompt_name}"
                    )
                except Exception as ex:
                    logger.warning(f"Failed to log token usage: {ex}")

            content = response.text if response else None
            return str(content).strip() if content else None
        except Exception as e:
            logger.error(f"LLM generation failed for {prompt_name}: {e}")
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
            return LeadJudgeResult(category="X", confidence=0.0, reason="Missing AGENTS.md core text")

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
            return LeadJudgeResult(
                category=decision.choice,  # type: ignore[arg-type]
                confidence=decision.confidence,
                reason=f"Decisions API ({decision.choice}類, 信心 {decision.confidence:.0%})",
            )
        except DecisionsUnavailableError as err:
            logger.warning(f"LeadEvaluator: Decisions API unavailable, falling back to ALICE_LEAD_JUDGE: {err}")

        content = await self.generate_llm_response(
            prompt_name="ALICE_LEAD_JUDGE",
            default_prompt=ALICE_LEAD_JUDGE_DEFAULT,
            format_kwargs={
                "core_text": core_text,
                "title": job.title,
                "desc": enriched_desc,
            },
            estimated_tokens=500,
            max_retries=3,
        )
        return parse_judge_response(content)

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
