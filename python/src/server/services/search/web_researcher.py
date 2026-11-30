# python/src/server/services/search/web_researcher.py

from google import genai
from google.genai import types

from ...config.logfire_config import get_logger
from ...config.model_ssot import SYSTEM_MODELS

logger = get_logger("web_researcher")

# EXPORT FOR TEST PATCHING
Client = genai.Client


class WebResearcher:
    """Independent Web Research Module (Decoupled Phase 4.6.47)."""

    @staticmethod
    async def perform_web_research(query: str) -> tuple[str, str]:
        try:
            from ..librarian_service import LibrarianService
            from ..llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                return "", ""

            google_search_tool = types.Tool(google_search=types.GoogleSearch())
            response = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=f"Research: {query}",
                config=types.GenerateContentConfig(tools=[google_search_tool], response_modalities=["TEXT"]),
                candidate_keys=candidate_keys,
                client_cls=genai.Client,
                context_label="WebResearcher",
            )

            content = ""
            if response.candidates and response.candidates[0].content:
                parts = response.candidates[0].content.parts
                if parts:
                    content = "".join([p.text for p in parts if p.text])

            if not content:
                return "", ""

            source_id = await LibrarianService().archive_web_research(query, content, [])
            return content, source_id
        except Exception as e:
            logger.error(f"Web research failed: {e}")
            return "", ""
