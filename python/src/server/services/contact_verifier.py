"""Verified official website and public contact lookup helpers (fail-closed, zero hallucination).

Reuses:
- ``CrawlerJobConfig.non_official_website_domains`` (SSOT domain blocklist)
- ``is_official_company_website`` / ``resolve_official_website`` (SSRF-safe 0-token resolver)
- ``SYSTEM_MODELS["GROUNDING_TEXT"]`` (SSOT Gemini grounding model with multi-key rotation)
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from ..config.logfire_config import get_logger
from ..config.model_ssot import SYSTEM_MODELS

logger = get_logger(__name__)

_HTTP_USER_AGENT = "Mozilla/5.0"
_MIN_PHONE_MATCH_DIGITS = 7


def normalize_website_candidate(raw_url: str | None) -> str | None:
    """Ensure a candidate website URL includes an HTTP(S) scheme."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    return cleaned


def verify_contact_fields_against_page(
    page_text: str,
    candidate_phone: str | None,
    candidate_email: str | None,
) -> tuple[str | None, str | None]:
    """Keep phone/email only when physically present in verified HTTP 200 page content."""
    verified_email: str | None = None
    if candidate_email and candidate_email.strip():
        email = candidate_email.strip()
        if email.lower() in page_text.lower():
            verified_email = email

    verified_phone: str | None = None
    if candidate_phone and candidate_phone.strip():
        phone = candidate_phone.strip()
        phone_digits = "".join(c for c in phone if c.isdigit())
        body_digits = "".join(c for c in page_text if c.isdigit())
        if len(phone_digits) >= _MIN_PHONE_MATCH_DIGITS and phone_digits[-_MIN_PHONE_MATCH_DIGITS:] in body_digits:
            verified_phone = phone

    return verified_phone, verified_email


def _parse_grounding_contact_json(raw_text: str) -> tuple[str | None, str | None, str | None]:
    match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
    if not match:
        return None, None, None
    parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        return None, None, None
    return (
        normalize_website_candidate(parsed.get("official_website")),
        parsed.get("public_phone") if isinstance(parsed.get("public_phone"), str) else None,
        parsed.get("public_email") if isinstance(parsed.get("public_email"), str) else None,
    )


async def lookup_contact_via_grounding(
    company: str,
    location: str,
) -> tuple[str | None, str | None, str | None]:
    """Query Gemini GROUNDING_TEXT off the event loop with multi-key rotation."""
    from ..services.llm.gemini_client import get_gemini_api_keys

    keys = await get_gemini_api_keys()
    if not keys or not company:
        return None, None, None

    prompt = (
        "請用 Google Search 查詢以下台灣公司的真實官方網站與公開總機電話、公開聯絡信箱。"
        "查不到必須填 null，僅輸出 JSON："
        '{"official_website": string|null, "public_phone": string|null, "public_email": string|null}\n'
        f"公司名稱：{company}\n已知地址：{location}"
    )

    def _call_with_key(api_key: str) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=SYSTEM_MODELS["GROUNDING_TEXT"],
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.0,
            ),
        )
        return resp.text or ""

    for idx, api_key in enumerate(keys):
        try:
            raw_text = await asyncio.to_thread(_call_with_key, api_key)
            return _parse_grounding_contact_json(raw_text)
        except Exception as exc:
            logger.warning(
                f"Contact grounding lookup failed | company={company} | key_idx={idx} | err={type(exc).__name__}"
            )
    return None, None, None


async def fetch_and_verify_website(
    candidate_url: str | None,
    crawler_cfg: Any,
    candidate_phone: str | None,
    candidate_email: str | None,
) -> tuple[str | None, str | None, str | None]:
    """HTTP-verify candidate website (200 + post-redirect host check) and match phone/email on page."""
    from .marketing.sales_pitch import is_official_company_website

    if not candidate_url or not is_official_company_website(candidate_url, crawler_cfg):
        return None, None, None
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, max_redirects=3) as http:
            resp = await http.get(candidate_url, headers={"User-Agent": _HTTP_USER_AGENT})
    except httpx.HTTPError:
        return None, None, None

    redirected = str(resp.url)
    if resp.status_code != 200 or not resp.text or not is_official_company_website(redirected, crawler_cfg):
        return None, None, None
    phone, email = verify_contact_fields_against_page(resp.text, candidate_phone, candidate_email)
    return redirected, phone, email
