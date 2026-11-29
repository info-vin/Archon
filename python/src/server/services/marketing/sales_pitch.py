import asyncio
import uuid
from typing import Any
from urllib.parse import quote_plus

from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...utils.retry_utils import retry_with_backoff
from ..log_service import LogService
from ..prompt_service import prompt_service
from ..token_usage_service import TokenUsageService
from .content_handler import get_logger

logger = get_logger(__name__)

_TRACK_PROMPT_KEYS: dict[str, str] = {
    "alice": "SALES_PITCH",
    "david": "DAVID_JOB_PITCH",
    "both": "DUAL_TRACK_PITCH",
}


def build_linkedin_xray_url(company: str, roles: str = "CEO OR CTO OR VP OR 總經理 OR 執行長 OR 資訊長") -> str:
    """Build a zero-cost Google X-Ray search URL to locate decision-makers on LinkedIn."""
    query = f'site:tw.linkedin.com/in/ "{company}" ({roles})'
    return f"https://www.google.com/search?q={quote_plus(query)}"


class SalesPitchGenerator:
    """Handles dual-track sales pitch & executive job outreach generation workflows."""

    def __init__(self, supabase_client: Any) -> None:
        self.supabase_client = supabase_client

    async def generate_pitch(
        self,
        company: str,
        job_title: str,
        track: str = "alice",
        context: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        try:
            from ..credential_service import credential_service

            primary_key = await credential_service.get_credential("GEMINI_API_KEY")
            backup_key = await credential_service.get_credential("GOOGLE_API_KEY")
            candidate_keys = list(dict.fromkeys(k for k in (primary_key, backup_key) if k))
            if not candidate_keys:
                return {"error_code": 401, "message": "GEMINI_API_KEY and GOOGLE_API_KEY missing."}

            rag_strategy_creds = await credential_service.get_credentials_by_category("rag_strategy")
            marketing_model = rag_strategy_creds.get("MARKETING_MODEL") or SYSTEM_MODELS["DEFAULT_TEXT"]

            prompt_key = _TRACK_PROMPT_KEYS.get(track.lower(), "SALES_PITCH")
            sys_prompt = prompt_service.get_prompt(prompt_key)

            content_lines = [f"Company: {company}", f"Role: {job_title}", f"Track: {track}"]
            if context:
                for label, key in (
                    ("Location", "location"),
                    ("Salary", "salary"),
                    ("Contact", "contact_name"),
                    ("Industry", "industry"),
                    ("Identified Need", "identified_need"),
                ):
                    val = context.get(key)
                    if val:
                        content_lines.append(f"{label}: {val}")
            user_contents = "\n".join(content_lines)

            response: Any = None
            last_error: Exception | None = None
            for idx, api_key in enumerate(candidate_keys):
                client = genai.Client(api_key=api_key)

                @retry_with_backoff(max_retries=2)
                async def _call_gemini(active_client: Any = client) -> Any:
                    return await active_client.aio.models.generate_content(
                        model=marketing_model,
                        contents=user_contents,
                        config=types.GenerateContentConfig(system_instruction=sys_prompt),
                    )

                try:
                    response = await _call_gemini()
                    break
                except Exception as key_err:
                    last_error = key_err
                    if idx < len(candidate_keys) - 1:
                        logger.warning(f"SalesPitchGenerator: Key #{idx + 1} failed ({key_err}); trying fallback key.")
                    else:
                        raise

            if response is None and last_error is not None:
                raise last_error

            # Token Logging
            try:
                from ..agent_registry import get_agent_uuid

                agent_uuid = get_agent_uuid("market-bot")
                asyncio.create_task(
                    TokenUsageService.log_usage(
                        request_id=f"pitch-{uuid.uuid4().hex[:8]}",
                        user_id=agent_uuid,
                        model=SYSTEM_MODELS["DEFAULT_TEXT"],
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
