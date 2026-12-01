import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ....config.logfire_config import get_logger

logger = get_logger(__name__)


class URLNamingUtil:
    """
    Utilities for URL transformation, normalization, and human-readable naming.
    Fulfills Phase 4.6 requirement for physical UI alignment and crawling consistency.
    """

    @staticmethod
    def canonicalize_url(url: str) -> str:
        """
        Standardizes a URL to ensure consistent source IDs (Physical Parity).
        1:1 Implementation from original url_handler.py.
        """
        try:
            if not url:
                return ""

            # Canonicalize URL for consistent hashing
            parsed = urlparse(url.strip())

            # Normalize scheme and netloc to lowercase
            scheme = (parsed.scheme or "").lower()
            netloc = (parsed.netloc or "").lower()

            # Remove default ports
            if netloc.endswith(":80") and scheme == "http":
                netloc = netloc[:-3]
            if netloc.endswith(":443") and scheme == "https":
                netloc = netloc[:-4]

            # Normalize path (remove trailing slash except for root)
            path = parsed.path or "/"
            if path.endswith("/") and len(path) > 1:
                path = path.rstrip("/")

            # Remove common tracking parameters and sort remaining
            tracking_params = {
                "utm_source",
                "utm_medium",
                "utm_campaign",
                "utm_term",
                "utm_content",
                "gclid",
                "fbclid",
                "ref",
                "source",
            }
            query_items = [
                (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k not in tracking_params
            ]
            query = urlencode(sorted(query_items))

            # Reconstruct canonical URL (fragment is dropped)
            return urlunparse((scheme, netloc, path, "", query, ""))
        except Exception as e:
            logger.warning(f"Error canonicalizing URL {url}: {e}")
            return url

    @staticmethod
    def transform_github_url(url: str) -> str:
        """
        Transform GitHub URLs to raw content URLs (Physical Parity).
        1:1 Implementation from original url_handler.py.
        """
        # Pattern for GitHub file URLs
        github_file_pattern = r"https://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)"
        match = re.match(github_file_pattern, url)
        if match:
            owner, repo, branch, path = match.groups()
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
        return url

    _COMMON_TLDS = (".com", ".org", ".io", ".dev", ".net", ".ai", ".app")  # 合法
    _DOC_PATTERNS = (
        ("fastapi.tiangolo.com", "FastAPI Documentation"),
        ("pydantic.dev", "Pydantic Documentation"),
        ("python.org", "Python Documentation"),
        ("djangoproject.com", "Django Documentation"),
        ("flask.palletsprojects.com", "Flask Documentation"),
        ("numpy.org", "NumPy Documentation"),
        ("pandas.pydata.org", "Pandas Documentation"),
    )
    _IGNORED_DOC_SEGMENTS = frozenset({"docs", "doc", "documentation", "api", "en"})  # 合法

    @classmethod
    def _format_domain(cls, domain: str) -> str:
        display = domain
        for tld in cls._COMMON_TLDS:
            if display.endswith(tld):
                display = display[: -len(tld)]
                break
        display_parts = display.replace("-", " ").replace("_", " ").split(".")
        return " ".join(part.title() for part in display_parts)

    @staticmethod
    def _extract_github_name(domain: str, path: str) -> str:
        if domain.startswith("api."):
            return "GitHub API"
        parts = path.split("/")
        if len(parts) >= 2:
            return f"GitHub - {parts[0]}/{parts[1].replace('.git', '')}"
        if len(parts) == 1 and parts[0]:
            return f"GitHub - {parts[0]}"
        return "GitHub"

    @staticmethod
    def _extract_docs_subdomain_name(domain: str, path: str) -> str:
        service_name = domain.replace("docs.", "").split(".")[0]
        base_name = f"{service_name.title()}" if service_name else "Documentation"
        if path:
            lower_path = path.lower()
            if "llms" in lower_path and path.endswith(".txt"):
                return f"{base_name} - Llms.Txt"
            if "sitemap" in lower_path and path.endswith(".xml"):
                return f"{base_name} - Sitemap.Xml"
            if path.endswith(".txt"):
                filename = path.split("/")[-1] if "/" in path else path
                return f"{base_name} - {filename.title()}"
        return f"{base_name} Documentation" if service_name else "Documentation"

    @classmethod
    def _extract_known_doc_pattern(cls, domain: str, path: str) -> str | None:
        for pattern, name in cls._DOC_PATTERNS:
            if pattern in domain:
                if path and len(path) > 1:
                    segment = path.split("/")[0] if "/" in path else path
                    if segment and segment not in cls._IGNORED_DOC_SEGMENTS:
                        return f"{name} - {segment.title()}"
                return name
        return None

    @staticmethod
    def _special_file_label(path: str) -> str | None:
        lower_path = path.lower()
        if "sitemap" in lower_path and path.endswith(".xml"):
            return "Sitemap.Xml"
        if "llms" in lower_path and path.endswith(".txt"):
            return "Llms.Txt"
        return None

    @classmethod
    def extract_display_name(cls, url: str) -> str:
        """
        Extract a human-readable display name from URL with 100% physical parity.
        1:1 Implementation from original url_handler.py.
        """
        try:
            parsed = urlparse(url)
            domain = parsed.netloc.lower().removeprefix("www.")
            if not domain:
                if url.startswith("/"):
                    return f"Local: {url.split('/')[-1] if '/' in url else url}"
                return url[:50] + "..." if len(url) > 50 else url

            path = parsed.path.strip("/")
            if "github.com" in domain:
                return cls._extract_github_name(domain, path)
            if domain.startswith("docs."):
                return cls._extract_docs_subdomain_name(domain, path)
            if domain.endswith(".readthedocs.io"):
                return f"{domain.removesuffix('.readthedocs.io').title()} Docs"
            if matched_doc := cls._extract_known_doc_pattern(domain, path):
                return matched_doc
            if "api." in domain or "/api" in path:
                service = domain.replace("api.", "").split(".")[0]
                return f"{service.title()} API"

            formatted = cls._format_domain(domain)
            if path and (special := cls._special_file_label(path)):
                return f"{formatted} - {special}"
            if path and len(path) > 1 and "/" not in path:
                formatted += f" - {path.title()}"
            return formatted
        except Exception as e:
            logger.debug(f"Error extracting display name for {url}: {e}")
            return url
