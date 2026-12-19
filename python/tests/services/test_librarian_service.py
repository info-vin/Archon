from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.librarian.business_archiver import BusinessArchiver, FailureCaseMetadataDTO
from src.server.services.librarian_service import LibrarianService


@pytest.mark.asyncio
async def test_business_archiver_archive_failure_case():
    mock_supabase = MagicMock()
    mock_repo = MagicMock()

    archiver = BusinessArchiver(supabase=mock_supabase, repo=mock_repo)

    metadata: FailureCaseMetadataDTO = {
        "outcome": "failure",
        "reason": "Budget constraints",
        "company": "Acme Corp",
        "job": "Software Engineer",
    }

    with patch("src.server.services.librarian.business_archiver.update_source_info", new_callable=AsyncMock) as mock_update_info, \
         patch("src.server.services.librarian.business_archiver.create_embedding", new_callable=AsyncMock) as mock_embedding:
        mock_embedding.return_value = [0.1, 0.2, 0.3]

        res = await archiver.archive_failure_case(
            content="Sample content",
            reason="Budget constraints",
            company="Acme Corp",
            job_title="Software Engineer",
            metadata=metadata,
        )

        assert res.startswith("fail-acme-corp-")
        mock_update_info.assert_awaited_once()
        mock_repo.insert_crawled_page.assert_called_once()


@pytest.mark.asyncio
async def test_librarian_service_facade():
    mock_supabase = MagicMock()

    with patch("src.server.services.librarian_service.FileArchiver") as mock_file_archiver_cls, \
         patch("src.server.services.librarian_service.WebArchiver") as mock_web_archiver_cls, \
         patch("src.server.services.librarian_service.BusinessArchiver") as mock_business_archiver_cls:

        mock_file_archiver = MagicMock()
        mock_web_archiver = MagicMock()
        mock_business_archiver = MagicMock()

        mock_file_archiver_cls.return_value = mock_file_archiver
        mock_web_archiver_cls.return_value = mock_web_archiver
        mock_business_archiver_cls.return_value = mock_business_archiver

        mock_business_archiver.archive_failure_case = AsyncMock(return_value="fail-id-123")

        service = LibrarianService(supabase=mock_supabase)

        metadata: FailureCaseMetadataDTO = {"outcome": "failure"}
        result = await service.archive_failure_case("content", "reason", "company", "job_title", metadata)

        assert result == "fail-id-123"
        mock_business_archiver.archive_failure_case.assert_awaited_once_with(
            "content", "reason", "company", "job_title", metadata
        )


@pytest.mark.asyncio
async def test_business_archiver_blocks_null_or_zero_embedding():
    mock_supabase = MagicMock()
    mock_repo = MagicMock()
    archiver = BusinessArchiver(supabase=mock_supabase, repo=mock_repo)

    with patch("src.server.services.librarian.business_archiver.update_source_info", new_callable=AsyncMock) as mock_update_info, \
         patch("src.server.services.librarian.business_archiver.create_embedding", new_callable=AsyncMock) as mock_embedding:
        mock_embedding.return_value = [0.0, 0.0, 0.0]
        res = await archiver.archive_sales_pitch("Acme", "CTO", "Pitch body", [])
        assert res == ""
        mock_update_info.assert_not_awaited()
        mock_repo.insert_crawled_page.assert_not_called()


@pytest.mark.asyncio
async def test_business_archiver_archive_verified_case_study():
    mock_supabase = MagicMock()
    mock_repo = MagicMock()
    archiver = BusinessArchiver(supabase=mock_supabase, repo=mock_repo)

    with patch("src.server.services.librarian.business_archiver.update_source_info", new_callable=AsyncMock) as mock_update_info, \
         patch("src.server.services.librarian.business_archiver.create_embedding", new_callable=AsyncMock) as mock_embedding:
        mock_embedding.return_value = [0.2, 0.4, 0.6]
        res = await archiver.archive_verified_case_study("post-1", "Case 1", "Body text", "Short excerpt")
        assert res == "case-post-1"
        mock_update_info.assert_awaited_once()
        mock_repo.insert_crawled_page.assert_called_once()
        inserted = mock_repo.insert_crawled_page.call_args[0][0]
        assert inserted["embedding"] == [0.2, 0.4, 0.6]
        assert inserted["metadata"]["category"] == "verified_case_study"
        assert inserted["metadata"]["verified"] is True


def test_rag_config_ssot_governance_defaults():
    from src.server.schemas.settings import RagConfig

    cfg = RagConfig()
    assert cfg.knowledge_ttl_days == 90
    assert cfg.knowledge_auto_archive_min_score == 85
    assert set(cfg.allowed_category_list()) == {
        "offering_architecture",
        "verified_case_study",
        "sales_playbook",
        "editorial_constraint",
    }
