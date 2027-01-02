"""Grounded evidence verification and style-constraint filtering for blog automation."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from ...config.logfire_config import get_logger
from ...repositories.base_repository import BaseRepository
from ...schemas.blog_quality_settings import extract_lead_rag_query_and_website
from .blog_usage_metadata import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    get_active_blog_usage_tracker,
    make_evidence_skip_entry,
    merge_revision_generation_metadata,
    resolve_blog_stage,
    summarize_evidence_sources,
)

logger = get_logger(__name__)

_STYLE_SOURCE_PREFIXES: tuple[str, ...] = ("style-lesson-",)
_STYLE_TAGS: frozenset[str] = frozenset({"brand_voice_constraint", "style_lesson"})  # 合法
_STYLE_KNOWLEDGE_TYPES: frozenset[str] = _STYLE_TAGS | frozenset({"editorial_constraint"})
_SYNTHETIC_SOURCE_ID_RE = re.compile(
    r"^(?:result[_-]\d+|(?:git-case|case|web|source)-+|unknown|none|null|n/a|na|placeholder|dummy|mock|synthetic|untitled|temp|tmp)$",
    re.IGNORECASE,
)


def _extract_data_shape_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(str(s).strip() for s in raw if isinstance(s, str) and str(s).strip()))


def _resolve_evidence_data_shape(
    task_data: dict[str, Any] | None,
    verified_sources: list[dict[str, Any]],
    rag_sources: list[dict[str, Any]],
) -> list[str] | None:
    shapes: list[str] = []
    if isinstance(task_data, dict) and isinstance(task_data.get("metadata"), dict):
        shapes.extend(_extract_data_shape_list(task_data["metadata"].get("data_shape")))
    for src in verified_sources:
        shapes.extend(_extract_data_shape_list(src.get("data_shape")))
    for hit in rag_sources:
        shapes.extend(_extract_data_shape_list(hit.get("data_shape")))
    deduped = list(dict.fromkeys(shapes))
    return deduped or None


def _non_empty_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if stripped else None

__all__ = [
    "BlogUsageTracker",
    "blog_usage_scope",
    "build_blog_generation_metadata",
    "collect_grounded_research_evidence",
    "extract_candidate_source_ids",
    "extract_verified_rag_sources",
    "get_active_blog_usage_tracker",
    "has_grounded_evidence_pack",
    "is_style_constraint_entry",
    "is_valid_traceable_source_id",
    "make_evidence_skip_entry",
    "merge_revision_generation_metadata",
    "resolve_blog_stage",
    "summarize_evidence_sources",
    "verify_source_ids_in_db",
]


def is_style_constraint_entry(source_id: str | None, metadata: Any = None) -> bool:
    """Return True if a source/chunk represents a brand-voice or editorial style constraint rather than factual evidence."""
    sid = str(source_id or "").strip().lower()
    if any(sid.startswith(prefix) for prefix in _STYLE_SOURCE_PREFIXES):
        return True
    if isinstance(metadata, dict):
        if str(metadata.get("knowledge_type") or "").strip().lower() in _STYLE_KNOWLEDGE_TYPES:
            return True
        raw_tags = metadata.get("tags")
        if isinstance(raw_tags, list):
            if {str(t).strip().lower() for t in raw_tags if isinstance(t, str)} & _STYLE_TAGS:
                return True
    return False


def is_valid_traceable_source_id(source_id: Any) -> bool:
    """Return True only for a concrete, non-empty, non-placeholder, non-style-constraint source_id."""
    sid = _non_empty_str(source_id)
    if sid is None or _SYNTHETIC_SOURCE_ID_RE.fullmatch(sid) or is_style_constraint_entry(sid):
        return False
    return True


def _resolve_item_source_id(item: dict[str, Any], item_meta: dict[str, Any] | None = None) -> str | None:
    """Resolve real source_id strictly from top-level and/or metadata, rejecting conflicts and never using item['id']."""
    raw_meta = item.get("metadata") if item_meta is None else item_meta
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    has_top = "source_id" in item and item.get("source_id") is not None
    has_meta = "source_id" in meta and meta.get("source_id") is not None
    if not has_top and not has_meta:
        return None
    top_sid = _non_empty_str(item.get("source_id")) if has_top else None
    meta_sid = _non_empty_str(meta.get("source_id")) if has_meta else None
    if (has_top and top_sid is None) or (has_meta and meta_sid is None):
        return None
    if top_sid is not None and meta_sid is not None and top_sid != meta_sid:
        return None
    resolved = top_sid or meta_sid
    if resolved is None or not is_valid_traceable_source_id(resolved) or is_style_constraint_entry(resolved, meta):
        return None
    return resolved


def extract_candidate_source_ids(task_data: dict[str, Any] | None) -> list[str]:
    """Extract unverified candidate source_id references from task/candidate metadata for DB lookup."""
    if not isinstance(task_data, dict):
        return []
    meta = task_data.get("metadata") if isinstance(task_data.get("metadata"), dict) else {}
    if not isinstance(meta, dict):
        return []
    candidates: list[str] = []
    raw_sid = meta.get("source_id")
    if isinstance(raw_sid, str) and is_valid_traceable_source_id(raw_sid):
        candidates.append(raw_sid.strip())
    raw_pack = meta.get("evidence_pack")
    pack_items: list[Any] = raw_pack if isinstance(raw_pack, list) else ([raw_pack] if isinstance(raw_pack, dict) else [])
    for item in pack_items:
        if isinstance(item, dict) and isinstance(item.get("source_id"), str) and is_valid_traceable_source_id(item["source_id"]):
            candidates.append(item["source_id"].strip())
    return list(dict.fromkeys(candidates))


def verify_source_ids_in_db(supabase_client: Any, source_ids: list[str]) -> list[dict[str, Any]]:
    """Verify candidate source_ids actually exist in archon_sources/archon_crawled_pages with non-empty factual content."""
    if supabase_client is None or not source_ids:
        return []
    valid_ids = [sid.strip() for sid in source_ids if is_valid_traceable_source_id(sid)]
    if not valid_ids:
        return []
    repo = BaseRepository(supabase_client)
    ok, res = repo.execute_query(
        supabase_client.table("archon_sources")  # 合法
        .select("source_id, title, summary, source_url, metadata")
        .in_("source_id", valid_ids),
        "Verify grounded evidence source_ids in archon_sources",
        require_data=False,
    )
    raw_rows = res.get("data") if ok and isinstance(res, dict) else None
    rows: list[Any] = raw_rows if isinstance(raw_rows, list) else []
    verified: list[dict[str, Any]] = []
    missing_summary_ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        sid = _resolve_item_source_id(row)
        if sid is None:
            continue
        raw_meta_val = row.get("metadata")
        raw_row_meta: dict[str, Any] = raw_meta_val if isinstance(raw_meta_val, dict) else {}
        row_shape = _extract_data_shape_list(raw_row_meta.get("data_shape"))
        summary = _non_empty_str(row.get("summary"))
        if summary:
            item_dict: dict[str, Any] = {
                "source_id": sid, "title": _non_empty_str(row.get("title")) or "",
                "summary": summary, "url": _non_empty_str(row.get("source_url")),
            }
            if row_shape:
                item_dict["data_shape"] = row_shape
            verified.append(item_dict)
        else:
            missing_summary_ids.append(sid)

    if missing_summary_ids:
        p_ok, p_res = repo.execute_query(
            supabase_client.table("archon_crawled_pages")  # 合法
            .select("source_id, url, content, metadata")
            .in_("source_id", missing_summary_ids)
            .limit(len(missing_summary_ids) * 2),
            "Verify grounded evidence content in archon_crawled_pages",
            require_data=False,
        )
        raw_p_rows = p_res.get("data") if p_ok and isinstance(p_res, dict) else None
        p_rows: list[Any] = raw_p_rows if isinstance(raw_p_rows, list) else []
        seen_sids = {v["source_id"] for v in verified}
        for prow in p_rows:
            if not isinstance(prow, dict):
                continue
            sid = _resolve_item_source_id(prow)
            content = _non_empty_str(prow.get("content"))
            if sid is None or sid in seen_sids or content is None:
                continue
            seen_sids.add(sid)
            raw_p_meta = prow.get("metadata")
            p_meta: dict[str, Any] = raw_p_meta if isinstance(raw_p_meta, dict) else {}
            p_shape = _extract_data_shape_list(p_meta.get("data_shape"))
            p_item: dict[str, Any] = {"source_id": sid, "title": "", "summary": content[:500], "url": _non_empty_str(prow.get("url"))}
            if p_shape:
                p_item["data_shape"] = p_shape
            verified.append(p_item)
    return verified


def extract_verified_rag_sources(rag_response: Any) -> list[dict[str, Any]]:
    """Filter raw RAG results to non-empty string factual chunks with traceable, non-conflicting source_ids (never item['id'])."""
    if not isinstance(rag_response, dict) or not isinstance(rag_response.get("results"), list):
        return []
    verified: list[dict[str, Any]] = []
    for item in rag_response["results"]:
        if not isinstance(item, dict):
            continue
        content = _non_empty_str(item.get("content"))
        if content is None:
            continue
        raw_item_meta = item.get("metadata")
        item_meta: dict[str, Any] = raw_item_meta if isinstance(raw_item_meta, dict) else {}
        source_id = _resolve_item_source_id(item, item_meta)
        if source_id is None:
            continue
        rag_entry: dict[str, Any] = {
            "source_id": source_id,
            "content": content,
            "url": _non_empty_str(item_meta.get("source")) or _non_empty_str(item.get("url")),
            "similarity_score": item.get("similarity_score"),
        }
        item_shape = _extract_data_shape_list(item_meta.get("data_shape"))
        if item_shape:
            rag_entry["data_shape"] = item_shape
        verified.append(rag_entry)
    return verified


def _is_valid_website_summary(website_summary: Any) -> bool:
    from .sales_pitch import is_official_company_website

    if not isinstance(website_summary, dict):
        return False
    url = _non_empty_str(website_summary.get("url"))
    snippet = _non_empty_str(website_summary.get("snippet"))
    return url is not None and snippet is not None and is_official_company_website(url)


def has_grounded_evidence_pack(
    task_data: dict[str, Any],
    full_context: str = "",
    *,
    evidence_bundle: dict[str, Any] | None = None,
    supabase_client: Any = None,
) -> bool:
    """Return True ONLY when verified non-empty RAG/DB sources or a valid official website summary exist."""
    _ = full_context
    if isinstance(evidence_bundle, dict):
        for hit in evidence_bundle.get("rag_sources") or []:
            if isinstance(hit, dict) and _non_empty_str(hit.get("content")) is not None:
                if _resolve_item_source_id(hit) is not None:
                    return True
        for src in evidence_bundle.get("verified_sources") or []:
            if isinstance(src, dict) and (_non_empty_str(src.get("summary")) is not None or _non_empty_str(src.get("content")) is not None):
                if _resolve_item_source_id(src) is not None:
                    return True
        return _is_valid_website_summary(evidence_bundle.get("website_summary"))

    if supabase_client is not None:
        candidate_ids = extract_candidate_source_ids(task_data)
        if candidate_ids and verify_source_ids_in_db(supabase_client, candidate_ids):
            return True
    return False


def _build_evidence_context(
    task_desc: str,
    verified_sources: list[dict[str, Any]],
    rag_sources: list[dict[str, Any]],
    website_summary: dict[str, str] | None,
    style_constraints: str,
    target_company_name: str | None,
) -> tuple[str, list[str], bool]:
    from ..report_facts import _alias_matches_text, extract_company_aliases, extract_short_company_names

    blocks: list[str] = [task_desc]
    blocks.extend(f"\n[RAG ({src['source_id']})]: {src['summary']}\n" for src in verified_sources)
    blocks.extend(f"\n[RAG ({hit['source_id']})]: {hit['content']}\n" for hit in rag_sources)
    if website_summary:
        blocks.append(f"\n[官網實證摘要 ({website_summary['url']})]: {website_summary['snippet']}")
    generic_titles = {"daily market intelligence", "目標企業", "leads", "untitled"}
    clean_target = str(target_company_name or "").strip()
    target_aliases: list[str] = (
        extract_company_aliases(clean_target)
        if clean_target and clean_target.lower() not in generic_titles and not clean_target.lower().startswith("daily market intelligence")
        else []
    )
    for alias in extract_short_company_names(task_desc):
        if alias.lower() not in {a.lower() for a in target_aliases}:
            target_aliases.append(alias)
    evidence_text = "\n".join([str(s.get("summary") or "") for s in verified_sources] + [str(h.get("content") or "") for h in rag_sources])
    has_target = _is_valid_website_summary(website_summary) or (
        bool(target_aliases) and bool(evidence_text.strip()) and any(_alias_matches_text(a, evidence_text, group_aliases=target_aliases) for a in target_aliases)
    )
    if (verified_sources or rag_sources) and not has_target:
        blocks.append("\n[證據邊界註記]: 上述 RAG 片段屬於參考工程案例，並非目標企業自身揭露數據；撰寫時須明標為參考案例，禁止冒充為目標企業既定事實。\n")
    if style_constraints:
        blocks.append(f"\n[BRAND VOICE CONSTRAINTS]:\n{style_constraints}\n")
    return "".join(blocks).strip(), target_aliases, has_target


async def collect_grounded_research_evidence(
    task_desc: str,
    *,
    task_data: dict[str, Any] | None = None,
    supabase_client: Any = None,
    rag_query_override: str | None = None,
    website_url_override: str | None = None,
    target_company_name: str | None = None,
) -> dict[str, Any]:
    """Perform real RAG, DB source_id verification, official-website fetch, and separate style-constraint lookup."""
    from ..librarian_service import LibrarianService
    from ..search.rag_service import RAGService
    from .sales_pitch import _fetch_company_website_snippet, is_official_company_website

    extracted_query, extracted_url = extract_lead_rag_query_and_website(task_desc)
    rag_query = (rag_query_override or extracted_query or task_desc[:120]).strip()
    website_url = (website_url_override or extracted_url or "").strip()

    rag_sources: list[dict[str, Any]] = []
    if rag_query:
        try:
            success, rag_res = await asyncio.wait_for(
                RAGService(supabase_client).perform_rag_query(query=rag_query, match_count=5, min_score=0.15), timeout=30.0
            )
            if success:
                rag_sources = extract_verified_rag_sources(rag_res)
        except Exception as rag_err:
            logger.warning("BlogEvidence: RAG query failed (%s); treating RAG evidence as empty.", rag_err)

    style_constraints = ""
    try:
        style_constraints = await asyncio.wait_for(LibrarianService(supabase_client).get_style_constraints(category="marketing"), timeout=20.0)
    except Exception as style_err:
        logger.warning("BlogEvidence: Failed to retrieve style constraints: %s", style_err)

    checked_source_ids = extract_candidate_source_ids(task_data)
    verified_sources = verify_source_ids_in_db(supabase_client, checked_source_ids)
    website_summary: dict[str, str] | None = None
    if website_url and is_official_company_website(website_url):
        snippet = (await _fetch_company_website_snippet(website_url) or "").strip()
        if snippet:
            website_summary = {"url": website_url, "snippet": snippet}

    full_context, target_aliases, has_target_company_evidence = _build_evidence_context(
        task_desc, verified_sources, rag_sources, website_summary, style_constraints, target_company_name
    )
    bundle: dict[str, Any] = {
        "rag_sources": rag_sources, "verified_sources": verified_sources, "checked_source_ids": checked_source_ids,
        "website_summary": website_summary, "style_constraints": style_constraints,
        "data_shape": _resolve_evidence_data_shape(task_data, verified_sources, rag_sources),
        "target_company_aliases": target_aliases, "has_target_company_evidence": has_target_company_evidence,
        "full_context": full_context,
    }
    grounded = has_grounded_evidence_pack(task_data or {}, full_context, evidence_bundle=bundle)
    bundle["is_grounded"] = grounded
    bundle["skip_reason"] = (
        None if grounded else ("unverified_or_missing_source_id_and_no_rag_or_website_evidence" if checked_source_ids else "no_verified_rag_source_or_official_website_summary")
    )
    return bundle
