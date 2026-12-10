"""Source Management AI Metadata and Storage Operations."""

import logging
from typing import Any, NotRequired, TypedDict, cast

from supabase import Client

from src.server.config.logfire_config import search_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.services.llm.base import LLMContextType
from src.server.services.llm_provider_service import get_llm_client

logger = logging.getLogger(__name__)


async def extract_source_summary(
    source_id: str, content: str, max_length: int = 500, provider: str | None = None
) -> str:
    """Uses LLM to generate a concise summary of source content."""
    default_summary = f"Content from {source_id}"
    if not content or len(content.strip()) == 0:
        return default_summary

    truncated_content = content[:25000] if len(content) > 25000 else content
    prompt = f"""<source_content>
{truncated_content}
</source_content>

The above content is from the documentation for '{source_id}'. Please provide a concise summary (3-5 sentences) that describes what this library/tool/framework is about. The summary should help understand what the library/tool/framework accomplishes and the purpose."""

    try:
        async with get_llm_client(provider=provider, context_type=LLMContextType.SOURCE_METADATA_SUMMARY) as client:
            from src.server.services.credential_service import credential_service

            rag_settings = await credential_service.get_credentials_by_category("rag_strategy")
            model_choice = rag_settings.get("MODEL_CHOICE")
            if not model_choice:
                raise ValueError("MODEL_CHOICE is not configured in rag_strategy settings")
            search_logger.info(f"Generating summary for {source_id} using model: {model_choice}")

            from src.server.services.prompt_service import prompt_service
            system_prompt = prompt_service.get_prompt("SOURCE_METADATA_SUMMARY")

            response = await client.chat.completions.create(
                model=model_choice,
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt,
                    },
                    {"role": "user", "content": prompt},
                ],
            )
            if not response or not response.choices:
                search_logger.error(f"Empty or invalid response from LLM for {source_id}")
                return default_summary

            msg_content = response.choices[0].message.content
            if msg_content is None:
                search_logger.error(f"LLM returned None content for {source_id}")
                return default_summary

            summary = str(msg_content).strip()
            if len(summary) > max_length:
                return summary[:max_length] + "..."
            return summary
    except Exception as e:
        search_logger.error(f"Error generating summary with LLM for {source_id}: {e}. Using default.")
        return default_summary


async def generate_source_title_and_metadata(
    source_id: str,
    content: str,
    knowledge_type: str = "technical",
    tags: list[str] | None = None,
    provider: str | None = None,
    original_url: str | None = None,
    source_display_name: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Generates a user-friendly title and metadata using LLM."""
    title = source_id
    if content and len(content.strip()) > 100:
        try:
            async with get_llm_client(provider=provider, context_type=LLMContextType.SOURCE_TITLE_METADATA) as client:
                from src.server.config.model_ssot import SYSTEM_MODELS
                from src.server.services.credential_service import credential_service

                rag_settings = await credential_service.get_credentials_by_category("rag_strategy")
                model_choice = rag_settings.get("MODEL_CHOICE", SYSTEM_MODELS["DEFAULT_TEXT"])
                sample_content = content[:3000]
                source_context = source_display_name or source_id

                source_type_info = ""
                if original_url:
                    if "llms.txt" in original_url:
                        source_type_info = " (detected from llms.txt file)"
                    elif "sitemap" in original_url:
                        source_type_info = " (detected from sitemap)"
                    elif any(d in original_url for d in ["docs", "documentation", "api"]): # 合法
                        source_type_info = " (detected from documentation site)"
                    else:
                        source_type_info = " (detected from website)"

                from src.server.services.prompt_service import prompt_service
                prompt = prompt_service.get_prompt("SOURCE_TITLE_USER_PROMPT").format(
                    source_id=source_id,
                    original_url=original_url or "Not provided",
                    source_context=source_context,
                    source_type_info=source_type_info,
                    sample_content=sample_content,
                )
                system_prompt = prompt_service.get_prompt("SOURCE_TITLE_GENERATOR")

                response = await client.chat.completions.create(
                    model=model_choice,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                )
                generated_title = response.choices[0].message.content.strip().strip("\"'")
                if len(generated_title) < 50:
                    title = generated_title
        except Exception as e:
            search_logger.error(f"Error generating title for {source_id}: {e}")

    metadata = {"knowledge_type": knowledge_type, "tags": tags or [], "source_type": "url", "auto_generated": True}
    return title, metadata


class SourceMetadataDict(TypedDict):
    knowledge_type: str
    tags: list[str]
    source_type: str
    auto_generated: NotRequired[bool]
    update_frequency: NotRequired[int]
    original_url: NotRequired[str]
    file_name: NotRequired[str]
    status: NotRequired[str]


class SourceRecordDict(TypedDict):
    source_id: str
    title: NotRequired[str]
    summary: str
    total_word_count: int
    metadata: SourceMetadataDict
    updated_at: NotRequired[str]
    source_url: NotRequired[str]
    source_display_name: NotRequired[str]


async def update_source_info(
    client: Client,
    source_id: str,
    summary: str,
    word_count: int,
    content: str = "",
    knowledge_type: str = "technical",
    tags: list[str] | None = None,
    update_frequency: int = 7,
    original_url: str | None = None,
    source_url: str | None = None,
    source_display_name: str | None = None,
) -> None:
    """Update or insert source information in the archon_sources table."""
    search_logger.info(f"Updating source {source_id} with knowledge_type={knowledge_type}")
    try:
        success, res = BaseRepository(client).execute_query(client.table("archon_sources").select("title").eq("source_id", source_id), "Fetch existing source title")
        existing_source = type("obj", (object,), {"data": res["data"] if success and isinstance(res, dict) and "data" in res else None})()

        if existing_source.data:
            existing_title = existing_source.data[0]["title"]
            search_logger.info(f"Preserving existing title for {source_id}: {existing_title}")
            search_logger.info(f"Updating existing source {source_id} metadata: knowledge_type={knowledge_type}")

            if source_url and source_url.startswith("file://"):
                source_type = "file"
            elif original_url and original_url.startswith("file://"):
                source_type = "file"
            else:
                source_type = "url"

            metadata: SourceMetadataDict = {
                "knowledge_type": knowledge_type,
                "tags": tags or [],
                "source_type": source_type,
                "auto_generated": False,
                "update_frequency": update_frequency,
            }
            if original_url:
                metadata["original_url"] = original_url

            update_data: SourceRecordDict = {
                "source_id": source_id,
                "summary": summary,
                "total_word_count": word_count,
                "metadata": metadata,
                "updated_at": "now()",
            }
            if source_url:
                update_data["source_url"] = source_url
            if source_display_name:
                update_data["source_display_name"] = source_display_name

            BaseRepository(client).execute_query(client.table("archon_sources").upsert(update_data), "Update existing source metadata")
            search_logger.info(f"Updated source {source_id} while preserving title: {existing_title}")
        else:
            if source_display_name:
                title = source_display_name[:100].strip()
                if source_url and source_url.startswith("file://"):
                    source_type = "file"
                elif original_url and original_url.startswith("file://"):
                    source_type = "file"
                else:
                    source_type = "url"
                metadata = {
                    "knowledge_type": knowledge_type,
                    "tags": tags or [],
                    "source_type": source_type,
                    "auto_generated": False,
                }
            else:
                gen_title, gen_meta = await generate_source_title_and_metadata(
                    source_id=source_id,
                    content=content,
                    knowledge_type=knowledge_type,
                    tags=tags,
                    original_url=original_url,
                    source_display_name=source_display_name,
                )
                title = gen_title
                metadata = cast(SourceMetadataDict, gen_meta)
                if source_url and source_url.startswith("file://"):
                    metadata["source_type"] = "file"
                elif original_url and original_url.startswith("file://"):
                    metadata["source_type"] = "file"
                else:
                    metadata["source_type"] = "url"

            metadata["update_frequency"] = update_frequency
            if original_url:
                metadata["original_url"] = original_url

            search_logger.info(f"Creating new source {source_id} with knowledge_type={knowledge_type}")
            upsert_data: SourceRecordDict = {
                "source_id": source_id,
                "title": title,
                "summary": summary,
                "total_word_count": word_count,
                "metadata": metadata,
            }
            if source_url:
                upsert_data["source_url"] = source_url
            if source_display_name:
                upsert_data["source_display_name"] = source_display_name

            BaseRepository(client).execute_query(client.table("archon_sources").upsert(upsert_data), "Upsert new source")
            search_logger.info(f"Created/updated source {source_id} with title: {title}")
    except Exception as e:
        search_logger.error(f"Error updating source {source_id}: {e}")
        raise


def create_source_from_upload_logic(
    client: Client,
    source_id: str,
    filename: str,
    knowledge_type: str,
    tags: list[str],
    chunks_stored: int,
    source_url: str | None = None,
) -> None:
    """Logic for creating source record from file upload."""
    search_logger.info(f"Creating source entry for uploaded file: {source_id}")
    metadata: SourceMetadataDict = {
        "knowledge_type": knowledge_type,
        "tags": tags or [],
        "source_type": "file",
        "file_name": filename,
        "status": "completed",
    }
    source_data: SourceRecordDict = {
        "source_id": source_id,
        "title": filename,
        "source_display_name": filename,
        "summary": f"Content from uploaded file: {filename}",
        "total_word_count": 0,
        "metadata": metadata,
    }
    if source_url:
        source_data["source_url"] = source_url

    success, res_data = BaseRepository(client).execute_query(client.table("archon_sources").upsert(source_data), "Create source from upload")
    res = type("obj", (object,), {"error": not success})()
    if hasattr(res, "error") and res.error:
        search_logger.error(f"Supabase error creating source entry for {source_id}: {res.error}")
        raise Exception(f"Supabase error: {res.error}")
    search_logger.info(f"Successfully created source entry for {source_id}")
