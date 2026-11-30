"""
Site Configuration Helper

Handles site-specific configurations and detection.
"""

from typing import TYPE_CHECKING, Any

from crawl4ai import CacheMode
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from ....config.logfire_config import get_logger

if TYPE_CHECKING:
    from src.server.services.credential_service import CredentialService

logger = get_logger(__name__)


class SiteConfig:
    """Helper class for site-specific configurations."""

    # Common code block selectors for various editors and documentation frameworks
    CODE_BLOCK_SELECTORS = [
        # Milkdown
        ".milkdown-code-block pre",
        # Monaco Editor
        ".monaco-editor .view-lines",
        # CodeMirror
        ".cm-editor .cm-content",
        ".cm-line",
        # Prism.js (used by Docusaurus, Docsify, Gatsby)
        "pre[class*='language-']",
        "code[class*='language-']",
        ".prism-code",
        # highlight.js
        "pre code.hljs",
        ".hljs",
        # Shiki (used by VitePress, Nextra)
        ".shiki",
        "div[class*='language-'] pre",
        ".astro-code",
        # Generic patterns
        "pre code",
        ".code-block",
        ".codeblock",
        ".highlight pre",
    ]

    @staticmethod
    def is_documentation_site(url: str) -> bool:
        """
        Check if URL is likely a documentation site that needs special handling.

        Args:
            url: URL to check

        Returns:
            True if URL appears to be a documentation site
        """
        doc_patterns = [
            "docs.",
            "documentation.",
            "/docs/",
            "/documentation/",
            "readthedocs",
            "gitbook",
            "docusaurus",
            "vitepress",
            "docsify",
            "mkdocs",
        ]

        url_lower = url.lower()
        return any(pattern in url_lower for pattern in doc_patterns)

    @staticmethod
    def get_markdown_generator() -> Any:
        """
        Get markdown generator that preserves code blocks.

        Returns:
            Configured markdown generator
        """
        return DefaultMarkdownGenerator(
            content_source="html",  # Use raw HTML to preserve code blocks
            options={
                "mark_code": True,  # Mark code blocks properly
                "handle_code_in_pre": True,  # Handle <pre><code> tags
                "body_width": 0,  # No line wrapping
                "skip_internal_links": True,  # Add to reduce noise
                "include_raw_html": False,  # Prevent HTML in markdown
                "escape": False,  # Don't escape special chars in code
                "decode_unicode": True,  # Decode unicode characters
                "strip_empty_lines": False,  # Preserve empty lines in code
                "preserve_code_formatting": True,  # Custom option if supported
                "code_language_callback": lambda el: el.get("class", "").replace("language-", "") if el else "",
            },
        )


def get_base_crawler_config_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
    """Return base kwargs for CrawlerRunConfig shared across crawler strategies."""
    return {
        "cache_mode": CacheMode.BYPASS,
        "wait_until": settings.get("CRAWL_WAIT_STRATEGY", "domcontentloaded"),
        "page_timeout": int(settings.get("CRAWL_PAGE_TIMEOUT", "45000")),
        "delay_before_return_html": float(settings.get("CRAWL_DELAY_BEFORE_HTML", "0.5")),
        "scan_full_page": True,
        "process_iframes": False,
        "remove_overlay_elements": True,
        "excluded_tags": [
            "nav", "footer", "header", "aside", "script", "noscript", "style", "iframe", "svg"
        ],  # 合法
        "excluded_selector": "[role='dialog'], [role='banner'], [role='navigation'], .cookie-banner, #onetrust-consent-sdk, [id*='chatbot'], [class*='chatbot'], [class*='assistant']",
        "js_code": """
        const acceptBtn = document.querySelector("#onetrust-accept-btn-handler");
        if (acceptBtn) {
            acceptBtn.click();
        }
        """,
    }


async def get_role_based_max_depth(user_role: str | None, credential_service: "CredentialService") -> int:
    """Fetch max crawl depth from archon_settings based on user role."""
    if not user_role:
        return 1

    role_map = {
        "sales": "CRAWL_MAX_DEPTH_SALES",
        "marketing": "CRAWL_MAX_DEPTH_MARKETING",
        "manager": "CRAWL_MAX_DEPTH_MANAGER",
        "admin": "CRAWL_MAX_DEPTH_ADMIN",
        "system_admin": "CRAWL_MAX_DEPTH_ADMIN",
    }

    setting_key = role_map.get(user_role.lower())
    if setting_key:
        try:
            settings = await credential_service.get_credentials_by_category("crawler_rbac")
            return int(settings.get(setting_key, 1))
        except Exception as e:
            logger.warning(f"Failed to fetch RBAC crawl depth for {user_role}: {e}")
            return 1
    return 1
