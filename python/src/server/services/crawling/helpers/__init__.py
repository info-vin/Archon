"""
Crawling Helpers

This module contains helper utilities for crawling operations.
"""

from .site_config import SiteConfig, get_base_crawler_config_kwargs, get_role_based_max_depth
from .url_handler import URLHandler

__all__ = ["URLHandler", "SiteConfig", "get_base_crawler_config_kwargs", "get_role_based_max_depth"]
