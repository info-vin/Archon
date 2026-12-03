import asyncio
import uuid
from typing import Any
from urllib.parse import quote_plus

from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...schemas.settings import CrawlerJobConfig
from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys
from ..log_service import LogService
from ..prompt_service import prompt_service
from ..shared_constants import LeadTrackEnum, PromptNameEnum
from ..token_usage_service import TokenUsageService
from .content_handler import get_logger

logger = get_logger(__name__)

_TRACK_PROMPT_KEYS: dict[str, str] = {
    LeadTrackEnum.ALICE.value: PromptNameEnum.SALES_PITCH.value,
    LeadTrackEnum.DAVID.value: PromptNameEnum.DAVID_JOB_PITCH.value,
    LeadTrackEnum.BOTH.value: PromptNameEnum.DUAL_TRACK_PITCH.value,
}


def build_linkedin_xray_url(company: str, roles: str | None = None) -> str:
    """Build a zero-cost Google X-Ray search URL to locate decision-makers on LinkedIn."""
    resolved_roles = roles or CrawlerJobConfig().linkedin_xray_roles
    query = f'site:tw.linkedin.com/in/ "{company}" ({resolved_roles})'
    return f"https://www.google.com/search?q={quote_plus(query)}"


async def _fetch_rag_case_evidence(
    company: str,
    job_title: str,
    industry: str | None = None,
    identified_need: str | None = None,
) -> str:
    """Reuse RAGService to pull relevant case studies / service evidence from knowledge/."""
    try:
        from ...schemas.settings import NotificationConfig
        from ..search.rag_service import RAGService

        query = " ".join(part for part in (industry or "", job_title, identified_need or "", company) if part).strip()
        if not query:
            return ""
        success, rag_res = await RAGService().perform_rag_query(query=query[:400], match_count=2)
        if not success or not isinstance(rag_res, dict):
            return ""
        snippet_limit = NotificationConfig().telegram_snippet_length
        results = rag_res.get("results") or []
        snippets = [
            f"- {str(item.get('title') or item.get('source_id') or 'Case')}: {str(item.get('content') or '')[:snippet_limit].strip()}"
            for item in results[:2]
            if isinstance(item, dict) and item.get("content")
        ]
        return "\n".join(snippets)
    except Exception as e:
        logger.debug(f"SalesPitchGenerator: Optional RAG case lookup skipped: {e}")
        return ""


class SalesPitchGenerator:
    """Handles dual-track sales pitch & executive job outreach generation workflows."""

    def __init__(self, supabase_client: Any) -> None:
        self.supabase_client = supabase_client

    async def generate_pitch(
        self,
        company: str,
        job_title: str,
        track: str = LeadTrackEnum.ALICE.value,
        context: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        try:
            from ..credential_service import credential_service

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                return {"error_code": 401, "message": "GEMINI_API_KEY and GOOGLE_API_KEY missing."}

            rag_strategy_creds = await credential_service.get_credentials_by_category("rag_strategy")
            marketing_model = rag_strategy_creds.get("MARKETING_MODEL") or SYSTEM_MODELS["DEFAULT_TEXT"]

            prompt_key = _TRACK_PROMPT_KEYS.get(track.lower(), PromptNameEnum.SALES_PITCH.value)
            sys_prompt = prompt_service.get_prompt(prompt_key)

            content_lines = [f"Company: {company}", f"Role: {job_title}", f"Track: {track}"]
            if context:
                for label, key in (
                    ("Location", "location"),
                    ("Salary", "salary"),
                    ("Contact", "contact_name"),
                    ("Industry", "industry"),
                    ("Employees", "company_employees"),
                    ("Website", "company_website"),
                    ("Identified Need", "identified_need"),
                ):
                    val = context.get(key)
                    if val:
                        content_lines.append(f"{label}: {val}")
            evidence = await _fetch_rag_case_evidence(
                company,
                job_title,
                context.get("industry") if context else None,
                context.get("identified_need") if context else None,
            )
            if evidence:
                content_lines.append(f"Relevant Case Studies / Knowledge Evidence:\n{evidence}")
            user_contents = "\n".join(content_lines)

            response = await generate_content_with_fallback(
                model=marketing_model,
                contents=user_contents,
                config=types.GenerateContentConfig(system_instruction=sys_prompt),
                candidate_keys=candidate_keys,
                max_retries=2,
                client_cls=genai.Client,
                context_label="SalesPitchGenerator",
            )

            # Token Logging
            try:
                asyncio.create_task(
                    TokenUsageService.log_usage(
                        request_id=f"pitch-{uuid.uuid4().hex[:8]}",
                        model=marketing_model,
                        provider="google",
                        input_tokens=getattr(response.usage_metadata, "prompt_token_count", 0) or 0,
                        output_tokens=getattr(response.usage_metadata, "candidates_token_count", 0) or 0,
                        context_type="sales_pitch_generation",
                    )
                )
            except Exception as log_err:
                logger.warning(f"SalesPitchGenerator: Failed to log pitch tokens: {log_err}")

            return {
                "content": response.text or "AI Error",
                "references": [],
                "track": track,
                "linkedin_xray_url": build_linkedin_xray_url(company),
            }

        except Exception as e:
            logger.error(f"SalesPitchGenerator: Pitch generation failed: {e}")
            try:
                LogService(self.supabase_client).create_log_entry(
                    {
                        "user_input": f"Pitch Request: {company} / {job_title}",
                        "gemini_response": f"AI Error: {str(e)[:500]}",
                        "project_name": "SalesBot",
                        "user_name": "alice@archon.com",
                    }
                )
            except Exception:
                pass
            return {"error_code": 500, "message": str(e)}
