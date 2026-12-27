"""End-to-end producer-to-consumer contract tests: execute_rag_pipeline (vector/hybrid/rerank/web) -> blog_evidence."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from src.server.services.marketing.blog_evidence import (
    collect_grounded_research_evidence,
    extract_verified_rag_sources,
    has_grounded_evidence_pack,
)
from src.server.services.search.rag_pipeline_executor import execute_rag_pipeline
from src.server.services.search.rag_service import RAGService
from src.server.services.search.reranking_strategy import RerankingStrategy


def _make_rpc_supabase(rpc_rows: list[dict[str, Any]]) -> MagicMock:
    sb = MagicMock()
    sb.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])
    sb.rpc.return_value.execute.return_value = MagicMock(data=rpc_rows)
    return sb


@pytest.mark.asyncio
async def test_vector_search_top_level_source_id_preserved_into_blog_evidence() -> None:
    """Real RAGService -> vector_search -> execute_rag_pipeline -> collect_grounded_research_evidence preserves top-level source_id."""
    vector_rows = [
        {
            "id": 42,
            "url": "git://2e942564",
            "chunk_number": 0,
            "content": "實測修正共享連線隔離後 429 錯誤歸零。",
            "metadata": {},  # Real archon_crawled_pages rows often lack metadata.source_id
            "source_id": "git-case-2e942564",
            "similarity": 0.86,
        }
    ]
    sb = _make_rpc_supabase(vector_rows)

    with (
        patch("src.server.services.search.rag_service.create_embedding", AsyncMock(return_value=[0.1, 0.2])),
        patch("src.server.services.search.rag_service.RAGService.get_bool_setting", return_value=False),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="保持專業")),
    ):
        bundle = await collect_grounded_research_evidence("士盟集團跨系統整合", supabase_client=sb)

    assert bundle["is_grounded"] is True
    assert len(bundle["rag_sources"]) == 1
    assert bundle["rag_sources"][0]["source_id"] == "git-case-2e942564"
    assert bundle["rag_sources"][0]["url"] == "git://2e942564"
    assert has_grounded_evidence_pack({}, bundle["full_context"], evidence_bundle=bundle) is True


@pytest.mark.asyncio
async def test_hybrid_local_rerank_and_remote_rerank_preserve_source_id_contract() -> None:
    """source_id survives real HybridSearchStrategy, local RerankingStrategy, and remote execute_remote_rerank -> blog_evidence."""
    hybrid_rows = [
        {
            "id": 77,
            "url": "https://docs.example.test/case",
            "chunk_number": 1,
            "content": "Hybrid 檢索命中的實測架構案例紀錄。",
            "metadata": {"tags": ["case"]},
            "source_id": "git-case-hybrid77",
            "similarity": 0.72,
            "match_type": "both",
        }
    ]

    # 1. Real HybridSearchStrategy + real RerankingStrategy.build_query_document_pairs / apply_rerank_scores
    reranker = RerankingStrategy.from_model(model=object())

    async def _local_rerank(
        query: str, results: list[dict[str, Any]], content_key: str = "content", top_k: int = 5
    ) -> list[dict[str, Any]]:
        pairs, valid_indices = reranker.build_query_document_pairs(query, results, content_key=content_key)
        assert len(pairs) == 1
        return reranker.apply_rerank_scores(results, [0.95], valid_indices, top_k=top_k)

    reranker.rerank_results = _local_rerank  # type: ignore[method-assign]
    sb_local = _make_rpc_supabase(hybrid_rows)
    svc_local = RAGService(supabase_client=sb_local)
    svc_local.agents_enabled = False
    svc_local.reranking_strategy = reranker

    with (
        patch("src.server.services.search.rag_service.create_embedding", AsyncMock(return_value=[0.1, 0.2])),
        patch.object(svc_local, "get_bool_setting", side_effect=lambda k, d=False: k in ("USE_HYBRID_SEARCH", "USE_RERANKING")),
    ):
        ok_local, data_local = await execute_rag_pipeline(svc_local, query="架構案例", match_count=5)

    assert ok_local is True
    assert data_local["search_mode"] == "hybrid"
    assert data_local["reranking_applied"] is True
    assert data_local["results"][0]["source_id"] == "git-case-hybrid77"
    assert [v["source_id"] for v in extract_verified_rag_sources(data_local)] == ["git-case-hybrid77"]

    # 2. Real execute_remote_rerank over mocked HTTP transport preserving source_id end-to-end
    sb_remote = _make_rpc_supabase(hybrid_rows)
    svc_remote = RAGService(supabase_client=sb_remote)
    svc_remote.agents_enabled = True
    svc_remote.agents_url = "http://agents.test"
    svc_remote.reranking_strategy = reranker

    captured_sent: list[dict[str, Any]] = []

    def _remote_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_sent.extend(body["results"])
        ranked = [{**item, "relevance_score": 0.91, "reranked": True} for item in body["results"][: body["top_k"]]]
        return httpx.Response(200, json={"success": True, "results": ranked})

    with (
        respx.mock,
        patch("src.server.services.search.rag_service.create_embedding", AsyncMock(return_value=[0.1, 0.2])),
        patch.object(svc_remote, "get_bool_setting", side_effect=lambda k, d=False: k in ("USE_HYBRID_SEARCH", "USE_RERANKING")),
    ):
        respx.post("http://agents.test/ml/rerank").mock(side_effect=_remote_handler)
        ok_remote, data_remote = await execute_rag_pipeline(svc_remote, query="架構案例", match_count=5)

    assert ok_remote is True
    assert captured_sent[0]["source_id"] == "git-case-hybrid77"
    assert data_remote["results"][0]["source_id"] == "git-case-hybrid77"
    assert [v["source_id"] for v in extract_verified_rag_sources(data_remote)] == ["git-case-hybrid77"]


@pytest.mark.asyncio
async def test_rejects_missing_placeholder_style_conflicting_and_non_string_content_through_real_pipeline() -> None:
    """Real RAGService -> execute_rag_pipeline -> collect_grounded_research_evidence rejects all invalid/untraceable rows."""
    bad_rows: list[dict[str, Any]] = [
        {"id": 101, "content": "有內容但完全無 source_id", "metadata": {}, "similarity": 0.9},
        {"content": "缺 id 與 source_id 會得到 result_1，絕不能當真來源", "metadata": {}, "similarity": 0.9},
        {"id": "result_2", "source_id": "result_2", "content": "合成佔位 result_2", "metadata": {}, "similarity": 0.9},
        {"id": 103, "source_id": "git-case-", "content": "裸前綴 git-case-", "metadata": {}, "similarity": 0.9},
        {"id": 104, "source_id": "placeholder", "content": "佔位詞 placeholder", "metadata": {}, "similarity": 0.9},
        {"id": 105, "source_id": "style-lesson-009", "content": "風格約束不能當事證", "metadata": {}, "similarity": 0.9},
        {"id": 106, "source_id": "git-case-ok1", "content": "metadata 標記 editorial_constraint", "metadata": {"knowledge_type": "editorial_constraint"}, "similarity": 0.9},
        {"id": 107, "source_id": "git-case-aaa", "content": "頂層與 metadata source_id 衝突", "metadata": {"source_id": "git-case-bbb"}, "similarity": 0.9},
        {"id": 108, "source_id": "git-case-aaa", "content": "頂層與風格 metadata source_id 衝突", "metadata": {"source_id": "style-lesson-1"}, "similarity": 0.9},
        {"id": 109, "source_id": "   ", "content": "空白 top-level source_id 與 metadata 衝突", "metadata": {"source_id": "git-case-ok"}, "similarity": 0.9},
        {"id": 110, "source_id": "git-case-blank", "content": "   \n\t  ", "metadata": {}, "similarity": 0.9},
        {"id": 111, "source_id": "git-case-nonstr", "content": 123456, "metadata": {}, "similarity": 0.9},
        {"id": 112, "source_id": "git-case-list", "content": ["not", "a", "string"], "metadata": {}, "similarity": 0.9},
    ]
    sb = _make_rpc_supabase([])

    with (
        patch("src.server.services.search.rag_service.RAGService.search_documents", AsyncMock(return_value=bad_rows)),
        patch("src.server.services.search.rag_service.RAGService.get_bool_setting", return_value=False),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="Rule")),
    ):
        ok, raw_resp = await RAGService(supabase_client=sb).perform_rag_query(query="test", match_count=20)
        assert ok is True
        assert extract_verified_rag_sources(raw_resp) == []

        bundle = await collect_grounded_research_evidence("無有效來源公司", supabase_client=sb)

    assert bundle["is_grounded"] is False
    assert bundle["rag_sources"] == []

    # Direct consumer hardening: reject chunk id, result_2, non-string content, and conflicting IDs
    assert extract_verified_rag_sources({"results": [
        {"id": "result_2", "content": "text", "metadata": {}},
        {"source_id": "git-case-ok", "content": 999, "metadata": {}},
        {"source_id": "git-case-a", "content": "ok", "metadata": {"source_id": "git-case-b"}},
        {"source_id": "", "content": "ok", "metadata": {"source_id": "git-case-ok"}},
    ]}) == []
    assert has_grounded_evidence_pack({}, "", evidence_bundle={
        "rag_sources": [
            {"source_id": "result_2", "content": "fake"},
            {"source_id": "git-case-ok", "content": ["non-string"]},
            {"source_id": "git-case-a", "content": "conflict", "metadata": {"source_id": "git-case-b"}},
        ]
    }) is False


@pytest.mark.asyncio
async def test_preserves_legitimate_metadata_source_web_research_db_and_official_website() -> None:
    """Legitimate metadata.source_id, web_research, DB source_id, and official website entry points remain valid."""
    meta_only_rows = [
        {
            "id": "chunk-9",
            "content": "已發布驗證案例內容",
            "metadata": {"source_id": "case-f94317ba-1754-4a15-8e81-"},
            "similarity": 0.82,
        }
    ]
    sb_meta = _make_rpc_supabase([])
    with (
        patch("src.server.services.search.rag_service.RAGService.search_documents", AsyncMock(return_value=meta_only_rows)),
        patch("src.server.services.search.rag_service.RAGService.perform_web_research", AsyncMock(return_value=("Web 實測研究摘要內容", "web-source-123"))),
        patch("src.server.services.search.rag_service.RAGService.get_bool_setting", side_effect=lambda k, d=False: k == "ENABLE_WEB_RESEARCH"),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
    ):
        bundle_meta_web = await collect_grounded_research_evidence("案例研究", supabase_client=sb_meta)

    assert bundle_meta_web["is_grounded"] is True
    assert [v["source_id"] for v in bundle_meta_web["rag_sources"]] == [
        "web-source-123",
        "case-f94317ba-1754-4a15-8e81-",
    ]

    # DB source_id + official website entries in collect_grounded_research_evidence
    sb_db = _make_rpc_supabase([])
    sb_db.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(
        data=[{"source_id": "git-case-2e942564", "title": "Fix", "summary": "真實 DB 驗證摘要", "source_url": "git://2e942564", "metadata": {}}]
    )
    with (
        patch("src.server.services.search.rag_service.RAGService.search_documents", AsyncMock(return_value=[])),
        patch("src.server.services.search.rag_service.RAGService.get_bool_setting", return_value=False),
        patch("src.server.services.librarian_service.LibrarianService.get_style_constraints", AsyncMock(return_value="")),
        patch("src.server.services.marketing.sales_pitch._fetch_company_website_snippet", AsyncMock(return_value="官方公司服務與產品說明")),
    ):
        bundle_db = await collect_grounded_research_evidence(
            "企業介紹", task_data={"metadata": {"source_id": "git-case-2e942564"}}, supabase_client=sb_db
        )
        bundle_web = await collect_grounded_research_evidence(
            "- **欣欣天然氣**\n  官網/連結: https://www.shinshingas.com.tw", supabase_client=_make_rpc_supabase([])
        )

    assert bundle_db["is_grounded"] is True and bundle_db["verified_sources"][0]["source_id"] == "git-case-2e942564"
    assert bundle_web["is_grounded"] is True and bundle_web["website_summary"]["url"] == "https://www.shinshingas.com.tw"
