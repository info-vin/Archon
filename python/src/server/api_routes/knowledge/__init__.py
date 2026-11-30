"""Knowledge API Package - Knowledge base, crawling, and RAG operations."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status

from src.server.auth.dependencies import get_current_user
from src.server.models.auth_models import UserProfileDTO
from src.server.schemas.api_common import (
    DatabaseMetricsResponse,
    GraphPathResponse,
    GraphSearchRequest,
    GraphSearchResponse,
    KnowledgeItemsResponse,
    RagChunkResponse,
    RagSearchRequest,
    RagSearchResponse,
)
from src.server.services.rag_service import RagService

# EXPORTS for test compatibility (GAP-012)
from src.server.services.storage.storage_services import storage_service
from src.server.utils import get_supabase_client

# Global state for tracking active background tasks in this domain
active_crawl_tasks: dict[str, asyncio.Task] = {}

from .crawling import router as crawling_router  # noqa: E402
from .items import router as items_router  # noqa: E402
from .search import router as search_router  # noqa: E402
from .upload import router as upload_router  # noqa: E402
from .upload import upload_document  # noqa: E402

router: APIRouter = APIRouter(prefix="/api", tags=["knowledge"])

# Backward compatibility aliases for old tests (GAP-012)
router.include_router(items_router, prefix="/knowledge-items")
router.include_router(items_router)
router.include_router(search_router)
router.include_router(crawling_router)
router.include_router(upload_router)


@router.get("/knowledge", response_model=KnowledgeItemsResponse)
@router.get("/knowledge/", response_model=KnowledgeItemsResponse)
async def list_knowledge_items_root(page: int = 1, per_page: int = 20) -> KnowledgeItemsResponse:
    """Satisfy front-end base /api/knowledge requests by delegating to items logic."""
    from ..services.knowledge.knowledge_item_service import KnowledgeItemService

    service = KnowledgeItemService(get_supabase_client())
    success, result_dict = await service.list_items(page=page, per_page=per_page)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to list knowledge items")

    return KnowledgeItemsResponse(
        items=result_dict.get("items", []),
        total=result_dict.get("total", 0),
        page=page,
        per_page=per_page,
    )


@router.get("/knowledge/database/metrics", response_model=DatabaseMetricsResponse)
async def get_database_metrics() -> DatabaseMetricsResponse:
    from ..config.logfire_config import safe_logfire_error
    from ..services.knowledge.database_metrics_service import DatabaseMetricsService

    try:
        service = DatabaseMetricsService(get_supabase_client())
        metrics = await service.get_metrics()
        return DatabaseMetricsResponse(**metrics)
    except Exception as e:
        safe_logfire_error(f"Failed to get database metrics: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


rag_router = APIRouter(prefix="/rag", tags=["rag"])


@rag_router.post("/hybrid-search", response_model=RagSearchResponse)
async def hybrid_search(
    request: RagSearchRequest,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> RagSearchResponse:
    try:
        results = await RagService.hybrid_search(
            query=request.query,
            match_count=request.match_count,
            similarity_threshold=request.similarity_threshold,
            filter_dict=request.filter_dict,
            source_filter=request.source_filter,
            truncate_dim=request.truncate_dim,
            equipped_model=request.equipped_model,
            allow_react=request.allow_react,
        )
        parsed_results = [RagChunkResponse(**r) for r in results]
        return RagSearchResponse(status="success", results=parsed_results)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"RAG search failed: {str(e)}",
        ) from e


@rag_router.post("/graph-search", response_model=GraphSearchResponse)
async def graph_search(
    request: GraphSearchRequest,
    current_user: UserProfileDTO = Depends(get_current_user),
) -> GraphSearchResponse:
    try:
        results = await RagService.graph_search(
            start_entity_name=request.start_entity_name,
            max_hops=request.max_hops,
        )
        parsed_results = [GraphPathResponse(**r) for r in results]
        return GraphSearchResponse(status="success", results=parsed_results)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"GraphRAG search failed: {str(e)}",
        ) from e


__all__ = ["router", "rag_router", "active_crawl_tasks", "upload_document", "storage_service"]
