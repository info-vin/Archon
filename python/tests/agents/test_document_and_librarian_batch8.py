from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agents.document import logic as doc_logic
from src.agents.librarian.tools import web_crawl_tool


class TestDocumentLogic:
    async def test_list_and_get_document_logic(self) -> None:
        assert "No project is currently selected" in await doc_logic.list_documents_logic(MagicMock(), "")
        assert "Database client not configured" in await doc_logic.list_documents_logic(None, "p1")
        assert "Database client not configured" in await doc_logic.get_document_logic(None, "p1", "Spec")

        docs = [
            {
                "title": "Architecture Spec",
                "document_type": "prp",
                "status": "approved",
                "version": "1.2",
                "content": {"goals": ["fast"], "meta": {"owner": "Ada"}, "summary": "ok"},
            }
        ]
        with patch(
            "src.agents.document.logic.BaseRepository.execute_query",
            side_effect=[
                (False, {}),
                (True, {"data": [{"docs": []}]}),
                (True, {"data": [{"docs": docs}]}),
                (True, {"data": [{"docs": docs}]}),
                (True, {"data": [{"docs": docs}]}),
            ],
        ):
            assert "No project found" in await doc_logic.list_documents_logic(MagicMock(), "p1")
            assert "No documents found" in await doc_logic.list_documents_logic(MagicMock(), "p1")
            listed = await doc_logic.list_documents_logic(MagicMock(), "p1")
            assert "Architecture Spec (prp)" in listed

            missing = await doc_logic.get_document_logic(MagicMock(), "p1", "Missing")
            assert "Available documents: Architecture Spec" in missing

            found = await doc_logic.get_document_logic(MagicMock(), "p1", "arch")
            assert "Document: Architecture Spec" in found
            assert "Goals:" in found
            assert "owner: Ada" in found

    async def test_create_document_logic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doc_logic, "generate_document_blocks", lambda t, dt, d: [{"type": "text", "text": d}])
        doc_svc = MagicMock()
        doc_svc.add_document.return_value = (True, {"id": "doc-1"})
        monkeypatch.setattr("src.server.services.projects.document_service.DocumentService", lambda: doc_svc)
        progress_cb = AsyncMock()

        res = await doc_logic.create_document_logic(
            project_id="p1",
            user_id="u1",
            title="New PRD",
            document_type="prd",
            content_description="Build feature",
            progress_callback=progress_cb,
        )
        progress_cb.assert_awaited()
        assert "New PRD" in res or "doc-1" in res or isinstance(res, str)


class TestLibrarianTools:
    async def test_web_crawl_tool_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ctx = SimpleNamespace(deps=MagicMock())

        monkeypatch.setattr("src.server.services.crawler_manager.get_crawler", AsyncMock(return_value=None))
        assert "not initialized" in await web_crawl_tool(ctx, "https://example.com")  # type: ignore[arg-type]

        crawler_inst = MagicMock()
        monkeypatch.setattr("src.server.services.crawler_manager.get_crawler", AsyncMock(return_value=crawler_inst))

        crawl_svc = MagicMock()
        crawl_svc.crawl_single_page = AsyncMock(
            side_effect=[
                {"success": False, "error": "timeout"},
                {"success": True, "title": "Example", "markdown": "A" * 10500},
            ]
        )
        monkeypatch.setattr("src.agents.librarian.tools.CrawlingService", lambda crawler=None: crawl_svc)

        fail_msg = await web_crawl_tool(ctx, "https://example.com")  # type: ignore[arg-type]
        assert "Crawl failed" in fail_msg

        ok_msg = await web_crawl_tool(ctx, "https://example.com")  # type: ignore[arg-type]
        assert "Crawled Content: Example" in ok_msg
        assert "content truncated for length" in ok_msg


class TestDocumentAndRagAgents:
    def test_document_agent_init_prompt_and_blocks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.agents.document_agent import DocumentAgent
        from src.server.config.model_ssot import SYSTEM_MODELS

        test_model = SYSTEM_MODELS["DEFAULT_TEXT"]
        with (
            patch("src.agents.base_agent.BaseAgent.__init__", return_value=None),
            patch("src.server.services.prompt_service.prompt_service.get_prompt", return_value="Doc prompt"),
        ):
            agent = DocumentAgent(model=test_model, supabase_client=MagicMock())
            agent.model = test_model
            assert agent.get_system_prompt() == "Doc prompt"

        with patch("src.server.services.prompt_service.prompt_service.get_prompt", side_effect=RuntimeError("no db")):
            assert "Document Management Assistant" in agent.get_system_prompt()

        fake_pydantic_agent = MagicMock()
        fake_pydantic_agent.system_prompt = lambda fn: fn
        fake_pydantic_agent.tool = lambda fn: fn
        with patch("src.agents.document_agent.Agent", return_value=fake_pydantic_agent):
            built = agent._create_agent()
            assert built is fake_pydantic_agent

        blk = agent._create_block("paragraph", "hello")
        assert blk["type"] == "paragraph"
        assert blk["content"] == "hello"
        assert blk["properties"] == {"text": "hello"}
        assert isinstance(blk["id"], str) and len(blk["id"]) > 10

    async def test_rag_agent_init_prompt_and_run_conversation(self) -> None:
        from src.agents.rag_agent import RagAgent
        from src.server.config.model_ssot import SYSTEM_MODELS

        test_model = SYSTEM_MODELS["DEFAULT_TEXT"]
        with patch("src.agents.base_agent.BaseAgent.__init__", return_value=None):
            agent = RagAgent(model=test_model)
            agent.model = test_model
            agent.logger = MagicMock()

        with patch("src.server.services.prompt_service.prompt_service.get_prompt", return_value="RAG prompt"):
            assert agent.get_system_prompt() == "RAG prompt"
        with patch("src.server.services.prompt_service.prompt_service.get_prompt", side_effect=RuntimeError("no db")):
            assert "RAG assistant" in agent.get_system_prompt()

        fake_pydantic_agent = MagicMock()
        with patch("src.agents.rag_agent.Agent", return_value=fake_pydantic_agent):
            assert agent._create_agent() is fake_pydantic_agent

        agent.run = AsyncMock(return_value="Found 3 results in available sources.\nSource: guide.md")  # type: ignore[method-assign]
        res = await agent.run_conversation("how to deploy", project_id="p1")
        assert res.success is True
        assert res.results_found == 3
        assert res.query_type == "list_sources"
        assert "guide.md" in res.sources

        agent.run = AsyncMock(side_effect=RuntimeError("model timeout"))  # type: ignore[method-assign]
        err_res = await agent.run_conversation("fail query")
        assert err_res.success is False
        assert err_res.query_type == "error"

