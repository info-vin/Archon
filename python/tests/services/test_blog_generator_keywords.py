from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.marketing import DraftBlogRequest, PitchRequest
from src.server.services.marketing.blog_generator import BlogGenerator


@pytest.mark.asyncio
async def test_draft_blog_passes_industry_and_keywords_to_gemini() -> None:
    mock_sb = MagicMock()
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])

    generator = BlogGenerator(mock_sb)

    fake_response = SimpleNamespace(
        text='{"title": "AI Audit Guide", "content": "Generated body", "excerpt": "Short summary"}',
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )

    with (
        patch.object(generator, "_get_expert_style_context", new=AsyncMock(return_value="brand style ctx")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", new=AsyncMock(return_value=["fake-key"])),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            new=AsyncMock(return_value=fake_response),
        ) as mock_gen,
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS PROMPT"),
        patch("src.server.services.marketing.blog_generator.GuardrailService.validate_input", return_value=(True, "")),
        patch("src.server.services.marketing.blog_generator.GuardrailService.audit_output", return_value=(True, "")),
        patch.object(generator, "execute_query", return_value=(True, {"data": [{}]})) as mock_exec,
    ):
        success, result = await generator.draft_blog(
            topic="AI Audit",
            industry=["Manufacturing", "Semiconductor"],
            keywords="語氣更口語，補上 14 天上線案例",
        )

    assert success is True
    assert result["title"] == "AI Audit Guide"
    mock_exec.assert_called_once()
    mock_gen.assert_awaited_once()
    contents_arg = mock_gen.call_args.kwargs["contents"]
    assert "Topic: AI Audit" in contents_arg
    assert "Target Industry: Manufacturing, Semiconductor" in contents_arg
    assert "Instruction / Keywords: 語氣更口語，補上 14 天上線案例" in contents_arg


@pytest.mark.asyncio
async def test_draft_blog_preview_only_skips_db_insert() -> None:
    mock_sb = MagicMock()
    generator = BlogGenerator(mock_sb)

    fake_response = SimpleNamespace(
        text='{"title": "Regen Draft", "content": "Updated markdown", "excerpt": "Summary"}',
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )

    with (
        patch.object(generator, "_get_expert_style_context", new=AsyncMock(return_value="brand style ctx")),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", new=AsyncMock(return_value=["fake-key"])),
        patch(
            "src.server.services.llm.gemini_client.generate_content_with_fallback",
            new=AsyncMock(return_value=fake_response),
        ),
        patch("src.server.services.marketing.blog_generator.prompt_service.get_prompt", return_value="SYS PROMPT"),
        patch("src.server.services.marketing.blog_generator.GuardrailService.validate_input", return_value=(True, "")),
        patch("src.server.services.marketing.blog_generator.GuardrailService.audit_output", return_value=(True, "")),
        patch.object(generator, "execute_query") as mock_exec,
    ):
        success, result = await generator.draft_blog(
            topic="AI Audit",
            industry=None,
            keywords="更精簡",
            preview_only=True,
        )

    assert success is True
    assert result["title"] == "Regen Draft"
    mock_exec.assert_not_called()


def test_pitch_and_draft_schemas_accept_optional_fields() -> None:
    pitch = PitchRequest(company="Acme", job_title="CTO", description="ISO audit")
    assert pitch.description == "ISO audit"

    draft = DraftBlogRequest(topic="Topic", preview_only=True)
    assert draft.preview_only is True
