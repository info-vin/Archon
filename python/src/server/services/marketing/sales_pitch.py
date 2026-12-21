import asyncio
import html as html_lib
import ipaddress
import re
import uuid
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from google import genai
from google.genai import types

from ...config.model_ssot import SYSTEM_MODELS
from ...schemas.settings import CrawlerJobConfig, NotificationConfig
from ..guardrail_service import GuardrailService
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


def _is_safe_public_url(url: str) -> bool:
    """Reject non-http(s), localhost, and private/link-local/loopback IP literals before outbound fetch."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:  # 合法
        return False
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
    except ValueError:
        return True


def is_official_company_website(url: str | None, config: CrawlerJobConfig | None = None) -> bool:
    """Return True if url is a safe public HTTP(S) URL not belonging to job boards or directories."""
    cleaned = (url or "").strip()
    if not _is_safe_public_url(cleaned):
        return False
    host = (urlparse(cleaned).hostname or "").lower()
    blocked = [d.strip().lower() for d in (config or CrawlerJobConfig()).non_official_website_domains.split(",") if d.strip()]
    return not any(host == dom or host.endswith(f".{dom}") for dom in blocked)


def _unwrap_ddg_url(href: str) -> str:
    url = f"https:{href}" if href.startswith("//") else href
    parsed = urlparse(url)
    if "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/l/"):
        uddg = parse_qs(parsed.query).get("uddg")
        if uddg:
            return unquote(uddg[0])
    return url


async def resolve_official_website(
    company: str,
    current_url: str | None = None,
    config: CrawlerJobConfig | None = None,
) -> str | None:
    """Resolve an on-demand official website for a company when current_url is missing or a job-board profile."""
    cfg = config or CrawlerJobConfig()
    if is_official_company_website(current_url, cfg):
        return (current_url or "").strip()
    clean_name = (company or "").strip()
    if not clean_name:
        return None
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, max_redirects=3) as client:
            resp = await client.get(
                cfg.ddg_html_search_url,
                params={"q": f"{clean_name} 官方網站"},
                headers={"User-Agent": "Mozilla/5.0"},
            )
        if resp.status_code != 200 or not resp.text:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        for anchor in soup.select("a.result__a")[:6]:
            candidate = _unwrap_ddg_url(str(anchor.get("href") or ""))
            if is_official_company_website(candidate, cfg):
                return candidate
    except Exception:
        return None
    return None


async def _fetch_company_website_snippet(
    website: str | None,
    max_chars: int = 500,
    config: CrawlerJobConfig | None = None,
) -> str:
    """Fetch brief grounded text from company_website when available; fail open to empty string."""
    url = (website or "").strip()
    if not is_official_company_website(url, config):
        return ""
    try:
        async with httpx.AsyncClient(timeout=4.0, follow_redirects=True, max_redirects=3) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200 or not resp.text:
            return ""
        no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", resp.text, flags=re.IGNORECASE | re.DOTALL)
        no_comments = re.sub(r"<!--.*?-->", " ", no_scripts, flags=re.DOTALL)
        plain = " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", no_comments)).split())
        return plain[:max_chars]
    except Exception:
        return ""


async def _fetch_rag_case_evidence(
    company: str,
    job_title: str,
    industry: str | None = None,
    identified_need: str | None = None,
    snippet_limit: int | None = None,
) -> str:
    """Reuse RAGService to pull relevant case studies / service evidence from knowledge/."""
    try:
        from ..search.rag_service import RAGService

        query = " ".join(part for part in (industry or "", job_title, identified_need or "", company) if part).strip()
        if not query:
            return ""
        success, rag_res = await RAGService().perform_rag_query(query=query[:400], match_count=2)
        if not success or not isinstance(rag_res, dict):
            return ""
        limit = snippet_limit if snippet_limit is not None else NotificationConfig().telegram_snippet_length
        results = rag_res.get("results") or []
        snippets = [
            f"- {str(item.get('title') or item.get('source_id') or 'Case')}: {str(item.get('content') or '')[:limit].strip()}"
            for item in results[:2]
            if isinstance(item, dict) and item.get("content")
        ]
        return "\n".join(snippets)
    except Exception as e:
        logger.debug(f"SalesPitchGenerator: Optional RAG case lookup skipped: {e}")
        return ""


PITCH_CONTEXT_FIELDS: tuple[tuple[str, str], ...] = (
    ("Location", "location"),
    ("Salary", "salary"),
    ("Contact", "contact_name"),
    ("Contact Phone", "contact_phone"),
    ("Contact Email", "contact_email"),
    ("Industry", "industry"),
    ("Employees", "company_employees"),
    ("Website", "company_website"),
    ("Identified Need", "identified_need"),
)


def build_pitch_context(lead: dict[str, Any]) -> dict[str, Any]:
    """Build SSOT SalesPitchGenerator context dict from a lead row without dropping contact fields."""
    return {key: lead.get(key) for _, key in PITCH_CONTEXT_FIELDS}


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
                for label, key in PITCH_CONTEXT_FIELDS:
                    val = context.get(key)
                    if val:
                        content_lines.append(f"{label}: {val}")
            from ..settings_service import load_settings_model

            crawler_cfg = load_settings_model(CrawlerJobConfig, self.supabase_client)
            notif_cfg = load_settings_model(NotificationConfig, self.supabase_client)
            evidence = await _fetch_rag_case_evidence(
                company,
                job_title,
                context.get("industry") if context else None,
                context.get("identified_need") if context else None,
                snippet_limit=notif_cfg.telegram_snippet_length,
            )
            if evidence:
                content_lines.append(f"Relevant Case Studies / Knowledge Evidence:\n{evidence}")
            site_snippet = await _fetch_company_website_snippet(
                context.get("company_website") if context else None, config=crawler_cfg
            )
            if site_snippet:
                content_lines.append(f"Company Website Snapshot:\n{site_snippet}")
            user_contents = "\n".join(content_lines)

            pitch_tools: types.ToolListUnion | None = (
                [types.Tool(google_search=types.GoogleSearch())]
                if notif_cfg.pitch_enable_search_grounding
                else None
            )
            gen_cfg = types.GenerateContentConfig(system_instruction=sys_prompt, tools=pitch_tools)
            pitch_model = SYSTEM_MODELS["GROUNDING_TEXT"] if pitch_tools else marketing_model

            response = await generate_content_with_fallback(
                model=pitch_model,
                contents=user_contents,
                config=gen_cfg,
                candidate_keys=candidate_keys,
                max_retries=2,
                client_cls=genai.Client,
                context_label="SalesPitchGenerator",
            )
            pitch_text = response.text or "AI Error"
            from ...schemas.blog_quality_settings import BlogQualityConfig
            from ...utils import safe_json_loads
            from .blog_research_audit import evaluate_eeat_judge

            blog_cfg = load_settings_model(BlogQualityConfig, self.supabase_client)
            max_chars = notif_cfg.pitch_max_chars if notif_cfg.pitch_max_chars > 0 else None

            async def _judge_gen(c: str, sp: str, lbl: str) -> tuple[str, dict[str, Any]]:
                jr = await generate_content_with_fallback(
                    model=marketing_model, contents=c,
                    config=types.GenerateContentConfig(system_instruction=sp, response_mime_type="application/json"),
                    candidate_keys=candidate_keys, max_retries=1, client_cls=genai.Client, context_label=lbl,
                )
                txt = jr.text or ""
                return txt, safe_json_loads(txt) if txt else {}

            issues = GuardrailService.find_b2b_quality_issues(pitch_text, context_text=user_contents, max_chars=max_chars)
            l2 = (
                await evaluate_eeat_judge(_judge_gen, f"{company} - {job_title}", pitch_text, user_contents, blog_cfg)
                if pitch_text != "AI Error" and not issues
                else None
            )
            ai_score: int | None = l2[0] if l2 is not None else None
            feedback = list(issues) + (l2[1] if l2 is not None and l2[0] < blog_cfg.blog_min_send_score else [])
            if feedback and pitch_text != "AI Error":
                rewrite_prompt = (
                    f"{user_contents}\n\n[Draft]\n{pitch_text}\n\n"
                    f"[Quality Gate Feedback (Target >= {blog_cfg.blog_min_send_score}) — Rewrite once to fix]: {'; '.join(feedback)}"
                )
                response = await generate_content_with_fallback(
                    model=pitch_model,
                    contents=rewrite_prompt,
                    config=gen_cfg,
                    candidate_keys=candidate_keys,
                    max_retries=2,
                    client_cls=genai.Client,
                    context_label="SalesPitchGenerator.rewrite",
                )
                pitch_text = response.text or pitch_text
                l2_final = await evaluate_eeat_judge(_judge_gen, f"{company} - {job_title}", pitch_text, user_contents, blog_cfg)
                if l2_final is not None:
                    ai_score = l2_final[0]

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

            # Archive high-scoring pitches into RAG sales_playbook (SSOT threshold, fail-open)
            try:
                from ...schemas.settings import RagConfig
                from ..librarian_service import LibrarianService
                from ..settings_service import load_settings_model

                rag_cfg = load_settings_model(RagConfig, self.supabase_client)
                if (
                    bool(pitch_text and pitch_text.strip())
                    and pitch_text != "AI Error"
                    and ai_score is not None
                    and ai_score >= rag_cfg.knowledge_auto_archive_min_score
                ):
                    asyncio.create_task(
                        LibrarianService(self.supabase_client).archive_sales_pitch(
                            company=company, job_title=job_title, content=pitch_text, references=[]
                        )
                    )
            except Exception as arch_err:
                logger.warning(f"SalesPitchGenerator: Failed to schedule pitch archive: {arch_err}")

            return {
                "content": pitch_text,
                "ai_score": ai_score,
                "references": [],
                "track": track,
                "linkedin_xray_url": build_linkedin_xray_url(company, roles=crawler_cfg.linkedin_xray_roles),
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
