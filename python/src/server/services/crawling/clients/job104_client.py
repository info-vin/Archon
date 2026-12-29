from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypedDict
from urllib.parse import quote, urlparse

from pydantic import BaseModel

if TYPE_CHECKING:
    from curl_cffi import requests as curl_requests

from ....config.logfire_config import get_logger

logger = get_logger(__name__)


class CrawlerBlockedException(Exception):
    """Raised when the crawler is blocked by WAF or CAPTCHA."""
    pass


class JobDetailPayload(TypedDict, total=False):
    description: str | None
    location: str | None
    salary: str | None
    contact_name: str | None
    company_website: str | None
    appear_date: str | None
    company_employees: str | None
    industry: str | None
    is_open: bool | None


def _filter_non_jobboard_website(url: str | None, non_official_domains: str | None = None) -> str | None:
    """Return url only if it is not a job-board/directory host from CrawlerJobConfig SSOT."""
    cleaned = _clean_text(url)
    if not cleaned:
        return None
    host = (urlparse(cleaned).hostname or "").lower()
    if not host:
        return None
    if non_official_domains is None:
        from ....schemas.settings import CrawlerJobConfig

        non_official_domains = CrawlerJobConfig().non_official_website_domains
    blocked = [d.strip().lower() for d in non_official_domains.split(",") if d.strip()]
    if any(host == dom or host.endswith(f".{dom}") for dom in blocked):
        return None
    return cleaned


def extract_job_id_from_url(job_url: str | None) -> str | None:
    """Extract 104 job ID from a standard 104 job URL."""
    if not job_url or "/job/" not in job_url:
        return None
    raw_id = job_url.split("?")[0].split("/job/")[1].strip("/")
    return raw_id or None


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def parse_job_detail_payload(
    raw_json: dict[str, Any],
    *,
    non_official_domains: str | None = None,
) -> JobDetailPayload:
    """Extract structured job, salary, location, and HR contact fields from 104 detail JSON."""
    data = raw_json.get("data")
    if not isinstance(data, dict):
        return {}

    raw_job_detail = data.get("jobDetail")
    job_detail: dict[str, Any] = raw_job_detail if isinstance(raw_job_detail, dict) else {}
    raw_contact = data.get("contact")
    contact: dict[str, Any] = raw_contact if isinstance(raw_contact, dict) else {}
    raw_header = data.get("header")
    header: dict[str, Any] = raw_header if isinstance(raw_header, dict) else {}

    region = _clean_text(job_detail.get("addressRegion"))
    detail = _clean_text(job_detail.get("addressDetail"))
    location: str | None
    if region and detail:
        location = detail if detail.startswith(region) else f"{region} {detail}"
    else:
        location = region or detail

    raw_switch = data.get("switch")
    is_open: bool | None = True if raw_switch == "on" else False if raw_switch == "off" else None

    return JobDetailPayload(
        description=_clean_text(job_detail.get("jobDescription")),
        location=location,
        salary=_clean_text(job_detail.get("salary")),
        contact_name=_clean_text(contact.get("hrName")),
        company_website=_filter_non_jobboard_website(header.get("custUrl"), non_official_domains),
        appear_date=_clean_text(header.get("appearDate")),
        company_employees=_clean_text(data.get("employees")),
        industry=_clean_text(data.get("industry")),
        is_open=is_open,
    )


class JobData(BaseModel):
    title: str
    company: str
    location: str | None = None
    salary: str | None = None
    url: str | None = None
    description: str | None = None
    description_full: str | None = None
    skills: list[str] | None = None
    source: str = "104"
    company_website: str | None = None
    contact_name: str | None = None
    company_employees: str | None = None
    industry: str | None = None
    appear_date: str | None = None
    keyword: str | None = None

    identified_need: str | None = None
    real_id: str | None = None


class Job104Crawler:
    """
    Dedicated Anti-WAF Client for 104 Job Board.
    Uses SYNC requests for core API calls to bypass Async TLS fingerprinting (WAF).
    """

    DEFAULT_BASE_URL = "https://www.104.com.tw/jobs/search/api/jobs" # 合法
    DEFAULT_DETAIL_BASE_URL = "https://www.104.com.tw/job/ajax/content/" # 合法

    def get_headers(self, referer: str = "https://www.104.com.tw/jobs/search/") -> dict[str, str]:  # 合法
        return {
            "Referer": referer,
            "Origin": "https://www.104.com.tw",  # 合法
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
        }

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        detail_base_url: str = DEFAULT_DETAIL_BASE_URL,
        skip_urls_fn: Callable[[list[str]], set[str]] | None = None,
        area_codes: str | None = None,
    ) -> None:
        self.base_url = base_url
        self.detail_base_url = detail_base_url
        self._skip_urls_fn = skip_urls_fn
        self.area_codes = area_codes

    def _fetch_from_104_sync(
        self,
        client: curl_requests.Session,
        keyword: str,
        limit: int,
        page: int = 1,
        area_codes: str | None = None,
    ) -> list[JobData]:
        params = {
            "ro": "0",
            "kwop": "7",
            "keyword": keyword,
            "order": "1",
            "asc": "0",
            "page": str(page),
            "mode": "s",
            "jobsource": "2018indexpoc",
        }
        effective_area = (area_codes if area_codes is not None else self.area_codes) or ""
        if effective_area.strip():
            params["area"] = effective_area.strip()
        try:
            search_headers = self.get_headers(referer=f"https://www.104.com.tw/jobs/search/?keyword={quote(keyword)}")  # 合法
            response = client.get(self.base_url, params=params, headers=search_headers)
            if response.status_code in (403, 429, 503):
                logger.warning(f"104 WAF/Rate-Limit detected on search API: HTTP {response.status_code}")
                raise CrawlerBlockedException(f"104 WAF/Rate-Limit detected (HTTP {response.status_code}).")

            if response.status_code != 200 or "application/json" not in response.headers.get("content-type", ""):
                raise ValueError(f"Invalid 104 search response HTTP {response.status_code}")

            data = response.json()
            raw_jobs = data["data"]
            if not isinstance(raw_jobs, list):
                raise ValueError("104 search data must be an array")
            parsed_jobs = []
            for item in raw_jobs[:limit]:
                raw_link = item.get("link", {}).get("job", "")
                url = f"https:{raw_link}" if raw_link.startswith("//") else raw_link
                real_id = extract_job_id_from_url(url)
                parsed_jobs.append(
                    JobData(
                        title=item.get("jobName", "Unknown"),
                        company=item.get("custName", "Unknown"),
                        url=url,
                        description=item.get("description", ""),
                        source="104",
                        real_id=real_id,
                    )
                )
            return parsed_jobs
        except CrawlerBlockedException:
            raise
        except Exception as e:
            logger.exception(f"Error fetching jobs: {e}")
            raise

    def _fetch_job_detail_payload_sync(
        self,
        client: curl_requests.Session,
        job_id: str,
        job_url: str | None,
        *,
        raise_on_block: bool = False,
    ) -> JobDetailPayload | None:
        try:
            url = f"{self.detail_base_url}{job_id}"
            headers = self.get_headers(referer=job_url) if job_url else self.get_headers()
            response = client.get(url, headers=headers)
            if response.status_code in (403, 429, 503):
                logger.warning(f"104 WAF/Rate-Limit on detail fetch | job_id={job_id} | status={response.status_code}")
                if raise_on_block:
                    raise CrawlerBlockedException(
                        f"104 WAF/Rate-Limit detected on detail fetch (HTTP {response.status_code})."
                    )
                return None
            content_type = response.headers.get("content-type", "")
            if response.status_code != 200 or "application/json" not in content_type:
                logger.warning(
                    f"104 detail fetch non-JSON/non-200 | job_id={job_id} | status={response.status_code} | ct={content_type}"
                )
                return None
            raw_json = response.json()
            if not isinstance(raw_json, dict):
                return None
            return parse_job_detail_payload(raw_json)
        except CrawlerBlockedException:
            raise
        except Exception as e:
            logger.exception(f"Error fetching job detail: {e}")
            return None

    def check_job_is_open_sync(self, client: curl_requests.Session, job_url: str) -> bool | None:
        """Check whether a 104 job posting is still open via data.switch; fail-safe None on unknown."""
        job_id = extract_job_id_from_url(job_url)
        if not job_id:
            return None
        payload = self._fetch_job_detail_payload_sync(client, job_id, job_url, raise_on_block=True)
        return payload.get("is_open") if payload else None

    def _fetch_job_detail_sync(self, client: curl_requests.Session, job_id: str, job_url: str | None) -> str | None:
        payload = self._fetch_job_detail_payload_sync(client, job_id, job_url)
        return payload.get("description") if payload else None

    async def fetch_job_detail_by_url(
        self, job_url: str, client: curl_requests.Session | None = None
    ) -> JobDetailPayload | None:
        """Fetch structured 104 job detail fields directly from a 104 job URL."""
        job_id = extract_job_id_from_url(job_url)
        if not job_id:
            return None

        def _fetch_one(session: curl_requests.Session) -> JobDetailPayload | None:
            return self._fetch_job_detail_payload_sync(session, job_id, job_url)

        if client:
            return await asyncio.to_thread(_fetch_one, client)

        def _with_session() -> JobDetailPayload | None:
            with self.create_session() as new_client:
                return _fetch_one(new_client)

        return await asyncio.to_thread(_with_session)

    def create_session(
        self, proxy_url: str | None = None, *, use_db_settings: bool = True
    ) -> curl_requests.Session:
        from curl_cffi import requests as curl_requests

        effective_proxy = proxy_url
        if effective_proxy is None and use_db_settings:
            from ....services.settings_service import SettingsService

            effective_proxy = SettingsService().get_setting("CRAWLER_PROXY_URL")
        proxies = {"http": effective_proxy, "https": effective_proxy} if effective_proxy else None
        # Use chrome120 TLS fingerprint to match Chrome Sec-Fetch-* CORS headers (avoids Cloudflare 403)
        return curl_requests.Session(
            impersonate="chrome120", timeout=20.0, proxies=proxies  # type: ignore
        )

    async def search_jobs(
        self,
        keyword: str,
        limit: int = 8,
        client: curl_requests.Session | None = None,
        page: int = 1,
        area_codes: str | None = None,
        *,
        load_listing: Callable[[Callable[[], list[JobData]]], list[JobData]] | None = None,
        on_detail: Callable[[JobData], None] | None = None,
        remaining: int | None = None,
        before_request: Callable[[], None] | None = None,
    ) -> list[JobData]:
        logger.info(f"Searching jobs (Sync-Thru Mode) | keyword={keyword}")

        def _fetch_all(session: curl_requests.Session) -> list[JobData]:
            try:
                def fetch_page() -> list[JobData]:
                    return self._fetch_from_104_sync(session, keyword, limit, page=page, area_codes=area_codes)

                jobs = load_listing(fetch_page) if load_listing else fetch_page()
                if not jobs:
                    return []

                if self._skip_urls_fn:
                    candidate_urls = [j.url for j in jobs if j.url]
                    if before_request:
                        before_request()
                    existing_urls = self._skip_urls_fn(candidate_urls) if candidate_urls else set()
                    if existing_urls:
                        before_count = len(jobs)
                        jobs = [j for j in jobs if j.url not in existing_urls]
                        logger.info(
                            f"104 Crawler: Pre-skipped {before_count - len(jobs)} existing URLs before detail sleep."
                        )
                        if not jobs:
                            return []

                if remaining is not None:
                    jobs = jobs[:remaining]
                for i, job in enumerate(jobs):
                    if job.real_id:
                        if i > 0:
                            import time
                            time.sleep(random.uniform(3.0, 7.0)) # Increased jitter
                        if before_request:
                            before_request()
                        payload = self._fetch_job_detail_payload_sync(session, job.real_id, job.url, raise_on_block=True)
                        if on_detail and not payload:
                            raise ValueError("Incomplete 104 detail response")
                        if payload:
                            job.description_full = payload.get("description") or f"[Snippet Only] {job.description}"
                            job.location = payload.get("location") or job.location
                            job.salary = payload.get("salary") or job.salary
                            job.contact_name = payload.get("contact_name") or job.contact_name
                            job.company_website = payload.get("company_website") or job.company_website
                            job.appear_date = payload.get("appear_date") or job.appear_date
                            job.company_employees = payload.get("company_employees") or job.company_employees
                            job.industry = payload.get("industry") or job.industry
                        else:
                            job.description_full = f"[Snippet Only] {job.description}"
                    if on_detail:
                        on_detail(job)
                return jobs
            except CrawlerBlockedException:
                raise
            except Exception as e:
                if load_listing or on_detail:
                    raise
                logger.error(f"Error in 104 crawler _fetch_all: {e}")
                return []

        if client:
            return await asyncio.to_thread(_fetch_all, client)
        else:
            def _with_session() -> list[JobData]:
                with self.create_session() as new_client:
                    return _fetch_all(new_client)
            return await asyncio.to_thread(_with_session)

