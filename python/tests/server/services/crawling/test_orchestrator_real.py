from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.crawling.crawling_service import CrawlingService


@pytest.mark.asyncio
async def test_orchestrate_crawl_entry_calls_orchestrator():
    """物理驗證 CrawlingService 入口是否能正確自動解析全域 crawler 並觸發編排器"""
    fake_crawler = MagicMock()
    with (
        patch("src.server.services.crawling.crawling_service.get_supabase_client"),
        patch("src.server.services.crawler_manager.get_crawler", new=AsyncMock(return_value=fake_crawler)),
    ):
        service = CrawlingService()
        with patch.object(service.orchestrator, "run", new_callable=AsyncMock) as mock_run:
            request = {"url": "https://example.com"}
            result = await service.orchestrate_crawl(request)

            assert "task_id" in result
            assert result["status"] == "started"
            assert service.crawler is fake_crawler
            assert service.recursive_strategy.crawler is fake_crawler
            mock_run.assert_called_once()


@pytest.mark.asyncio
async def test_orchestrate_crawl_fails_fast_when_crawler_unavailable():
    """Verify CrawlingService fails fast instead of spawning a broken background crawl."""
    with (
        patch("src.server.services.crawling.crawling_service.get_supabase_client"),
        patch("src.server.services.crawler_manager.get_crawler", new=AsyncMock(return_value=None)),
    ):
        service = CrawlingService()
        with pytest.raises(RuntimeError, match="unavailable"):
            await service.orchestrate_crawl({"url": "https://example.com"}, wait=True)


@pytest.mark.asyncio
async def test_orchestrator_run_raises_on_error_when_wait_mode():
    """Verify wait=True propagates crawl errors instead of silently stamping last_crawled_at."""
    fake_crawler = MagicMock()
    with (
        patch("src.server.services.crawling.crawling_service.get_supabase_client"),
        patch("src.server.services.crawler_manager.get_crawler", new=AsyncMock(return_value=fake_crawler)),
    ):
        service = CrawlingService()
        service.url_type_router.crawl_by_url_type = AsyncMock(side_effect=RuntimeError("WAF 403 blocked"))  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="WAF 403 blocked"):
            await service.orchestrate_crawl({"url": "https://blocked.example.com"}, wait=True)


if __name__ == "__main__":
    pytest.main([__file__])
