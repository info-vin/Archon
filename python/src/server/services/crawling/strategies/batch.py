"""
Batch Crawling Strategy

Handles batch crawling of multiple URLs in parallel.
"""

from collections.abc import Awaitable, Callable
from typing import Any
from xml.etree import ElementTree

import httpx
from crawl4ai import AsyncWebCrawler, CrawlerRunConfig, MemoryAdaptiveDispatcher
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from ....config.logfire_config import get_logger
from ...credential_service import credential_service
from .single_page import CrawlResultItemDTO

logger = get_logger(__name__)


class BatchCrawlStrategy:
    """Strategy for crawling multiple URLs in batch."""

    def __init__(
        self,
        crawler: AsyncWebCrawler | None = None,
        markdown_generator: DefaultMarkdownGenerator | None = None,
    ) -> None:
        """
        Initialize batch crawl strategy.

        Args:
            crawler (AsyncWebCrawler | None): The Crawl4AI crawler instance for web crawling operations
            markdown_generator (DefaultMarkdownGenerator | None): The markdown generator instance for converting HTML to markdown
        """
        self.crawler = crawler
        self.markdown_generator = markdown_generator

    async def crawl_batch_with_progress(
        self,
        urls: list[str],
        transform_url_func: Callable[[str], str],
        is_documentation_site_func: Callable[[str], bool],
        max_concurrent: int | None = None,
        progress_callback: Callable[..., Awaitable[None]] | None = None,
        start_progress: int = 15,
        end_progress: int = 60,
        cancellation_check: Callable[[], None] | None = None,
    ) -> list[CrawlResultItemDTO]:
        """
        Batch crawl multiple URLs in parallel with progress reporting.

        Args:
            urls: List of URLs to crawl
            transform_url_func: Function to transform URLs (e.g., GitHub URLs)
            is_documentation_site_func: Function to check if URL is a documentation site
            max_concurrent: Maximum concurrent crawls
            progress_callback: Optional callback for progress updates
            start_progress: Starting progress percentage
            end_progress: Ending progress percentage
            cancellation_check: Optional function to check if crawl has been cancelled

        Returns:
            List of crawl results
        """
        if not self.crawler:
            logger.error("No crawler instance available for batch crawling")
            if progress_callback:
                await progress_callback("error", 0, "Crawler not available")
            return []

        # Load settings from database - fail fast on configuration errors
        try:
            settings = await credential_service.get_credentials_by_category("rag_strategy")
            batch_size = int(settings.get("CRAWL_BATCH_SIZE", "50"))
            if max_concurrent is None:
                # CRAWL_MAX_CONCURRENT: Pages to crawl in parallel within this single crawl operation
                # (Different from server-level CONCURRENT_CRAWL_LIMIT which limits total crawl operations)
                max_concurrent = int(settings.get("CRAWL_MAX_CONCURRENT", "5"))
            memory_threshold = float(settings.get("MEMORY_THRESHOLD_PERCENT", "101.0"))
            check_interval = float(settings.get("DISPATCHER_CHECK_INTERVAL", "0.5"))
            memory_wait_timeout_str = str(settings.get("MEMORY_WAIT_TIMEOUT", "None"))
            memory_wait_timeout = None if memory_wait_timeout_str.lower() == "none" else float(memory_wait_timeout_str)
        except (ValueError, KeyError, TypeError) as e:
            # Critical configuration errors should fail fast
            logger.error(f"Invalid crawl settings format: {e}", exc_info=True)
            raise ValueError(f"Failed to load crawler configuration: {e}") from e
        except Exception as e:
            # For non-critical errors (e.g., network issues), use defaults but log prominently
            logger.error(f"Failed to load crawl settings from database: {e}, using defaults", exc_info=True)
            batch_size = 50
            if max_concurrent is None:
                max_concurrent = 5  # Safe default to prevent memory issues
            memory_threshold = 101.0
            check_interval = 0.5
            memory_wait_timeout = None
            settings = {}  # Empty dict for defaults

        # Check if any URLs are documentation sites
        has_doc_sites = any(is_documentation_site_func(url) for url in urls)

        from src.server.services.crawling.helpers.site_config import get_base_crawler_config_kwargs
        config_kwargs = get_base_crawler_config_kwargs(settings)
        config_kwargs["stream"] = True
        config_kwargs["markdown_generator"] = self.markdown_generator

        if has_doc_sites:
            logger.info("Detected documentation sites in batch, using enhanced configuration")
            config_kwargs["page_timeout"] = int(settings.get("CRAWL_PAGE_TIMEOUT", "30000"))
            config_kwargs["delay_before_return_html"] = float(settings.get("CRAWL_DELAY_BEFORE_HTML", "1.0"))
            config_kwargs["wait_for_images"] = False
            config_kwargs["exclude_all_images"] = False

        crawl_config = CrawlerRunConfig(**config_kwargs)

        dispatcher = MemoryAdaptiveDispatcher(
            memory_threshold_percent=memory_threshold,
            critical_threshold_percent=101.0, # Disables task requeuing
            recovery_threshold_percent=101.0,
            check_interval=check_interval,
            max_session_permit=max_concurrent,
            memory_wait_timeout=memory_wait_timeout
        )

        async def report_progress(progress_val: int, message: str, **kwargs: Any) -> None:
            """Helper to report progress if callback is available"""
            if progress_callback:
                # Pass step information as flattened kwargs for consistency
                await progress_callback(
                    "crawling", progress_val, message, currentStep=message, stepMessage=message, **kwargs
                )

        total_urls = len(urls)
        await report_progress(
            start_progress, f"Starting to crawl {total_urls} URLs...", total_pages=total_urls, processed_pages=0
        )

        # Use configured batch size
        successful_results: list[CrawlResultItemDTO] = []
        processed = 0

        # Transform all URLs at the beginning
        url_mapping: dict[str, str] = {}  # Map transformed URLs back to original
        transformed_urls: list[str] = []
        for url in urls:
            transformed = transform_url_func(url)
            transformed_urls.append(transformed)
            url_mapping[transformed] = url

        for i in range(0, total_urls, batch_size):
            # Check for cancellation before processing each batch
            if cancellation_check:
                cancellation_check()

            batch_urls = transformed_urls[i : i + batch_size]
            batch_start = i
            batch_end = min(i + batch_size, total_urls)

            # Report batch start with smooth progress
            progress_percentage = start_progress + int((i / total_urls) * (end_progress - start_progress))
            await report_progress(
                progress_percentage,
                f"Processing batch {batch_start + 1}-{batch_end} of {total_urls} URLs...",
                total_pages=total_urls,
                processed_pages=processed,
            )

            # Crawl this batch using arun_many with streaming
            logger.info(f"Starting parallel crawl of batch {batch_start + 1}-{batch_end} ({len(batch_urls)} URLs)")
            batch_results = await self.crawler.arun_many(urls=batch_urls, config=crawl_config, dispatcher=dispatcher)

            # Handle streaming results
            async for result in batch_results:
                # Check for cancellation during streaming
                if cancellation_check:
                    try:
                        cancellation_check()
                    except Exception:
                        # If cancelled, break out of the loop
                        logger.info("Batch crawl cancelled during processing")
                        break

                processed += 1
                if result.success and result.markdown:
                    # Map back to original URL
                    original_url = url_mapping.get(result.url, result.url)
                    successful_results.append(
                        {
                            "url": original_url,
                            "markdown": result.markdown,
                            "html": result.html,  # Use raw HTML
                        }
                    )
                else:
                    logger.warning(f"Failed to crawl {result.url}: {getattr(result, 'error_message', 'Unknown error')}")

                # Report individual URL progress with smooth increments
                progress_percentage = start_progress + int((processed / total_urls) * (end_progress - start_progress))
                # Report more frequently for smoother progress
                if processed % 5 == 0 or processed == total_urls:  # Report every 5 URLs or at the end
                    await report_progress(
                        progress_percentage,
                        f"Crawled {processed}/{total_urls} pages ({len(successful_results)} successful)",
                        total_pages=total_urls,
                        processed_pages=processed,
                        successful_count=len(successful_results),
                    )

        await report_progress(
            end_progress,
            f"Batch crawling completed: {len(successful_results)}/{total_urls} pages successful",
            total_pages=total_urls,
            processed_pages=processed,
            successful_count=len(successful_results),
        )
        return successful_results


class SitemapCrawlStrategy:
    """Strategy for parsing and crawling sitemaps."""

    async def parse_sitemap(self, sitemap_url: str, cancellation_check: Callable[[], None] | None = None) -> list[str]:
        """Parse a sitemap and extract URLs with comprehensive error handling."""
        urls: list[str] = []
        try:
            if cancellation_check:
                cancellation_check()

            logger.info(f"Parsing sitemap: {sitemap_url}")
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.get(sitemap_url)

            if resp.status_code != 200:
                logger.error(f"Failed to fetch sitemap: HTTP {resp.status_code}")
                return urls

            try:
                tree = ElementTree.fromstring(resp.content)
                urls = [loc.text for loc in tree.findall(".//{*}loc") if loc.text]
                logger.info(f"Successfully extracted {len(urls)} URLs from sitemap")
            except ElementTree.ParseError:
                logger.exception(f"Error parsing sitemap XML from {sitemap_url}")
            except Exception:
                logger.exception(f"Unexpected error parsing sitemap from {sitemap_url}")
        except httpx.RequestError:
            logger.exception(f"Network error fetching sitemap from {sitemap_url}")
        except Exception:
            logger.exception(f"Unexpected error in sitemap parsing for {sitemap_url}")
        return urls
