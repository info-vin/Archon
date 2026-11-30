"""
Crawling Services Package

This package contains services for web crawling, document processing,
and related orchestration operations.
"""

from .crawling_service import (
    CrawlingService,
    CrawlOrchestrationService,
)
from .handlers.orchestrator import (
    get_active_orchestration,
    register_orchestration,
    unregister_orchestration,
)
from .helpers.site_config import SiteConfig

# Export helpers
from .helpers.url_handler import URLHandler
from .progress_mapper import ProgressMapper

# Export strategies
from .strategies.batch import BatchCrawlStrategy
from .strategies.recursive import RecursiveCrawlStrategy
from .strategies.single_page import SinglePageCrawlStrategy
from .strategies.sitemap import SitemapCrawlStrategy

__all__ = [
    "CrawlingService",
    "CrawlOrchestrationService",
    "ProgressMapper",
    "BatchCrawlStrategy",
    "RecursiveCrawlStrategy",
    "SinglePageCrawlStrategy",
    "SitemapCrawlStrategy",
    "URLHandler",
    "SiteConfig",
    "get_active_orchestration",
    "register_orchestration",
    "unregister_orchestration",
]
