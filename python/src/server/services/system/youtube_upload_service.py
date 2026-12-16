"""YouTube Shorts upload service reusing googleapiclient & OAuth credentials + Supabase Storage backup."""

from __future__ import annotations

import asyncio
from typing import Any, TypedDict

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaInMemoryUpload

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NetworkConfig, NotificationConfig
from src.server.services.credential_service import credential_service

logger = get_logger(__name__)


class YouTubeUploadResult(TypedDict):
    video_id: str
    watch_url: str
    studio_url: str
    privacy_status: str


async def _load_youtube_credentials() -> Credentials:
    """Load and refresh YouTube OAuth credentials from SSOT credential_service."""
    client_id = (await credential_service.get_credential("YOUTUBE_CLIENT_ID")) or (
        await credential_service.get_credential("GOOGLE_DRIVE_CLIENT_ID")
    )
    client_secret = (await credential_service.get_credential("YOUTUBE_CLIENT_SECRET")) or (
        await credential_service.get_credential("GOOGLE_DRIVE_CLIENT_SECRET")
    )
    refresh_token = await credential_service.get_credential("YOUTUBE_REFRESH_TOKEN")
    if not client_id or not client_secret or not refresh_token:
        raise RuntimeError("Missing YouTube OAuth credentials (YOUTUBE_CLIENT_ID / SECRET / REFRESH_TOKEN).")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=NetworkConfig().google_oauth_token_uri,
        client_id=client_id,
        client_secret=client_secret,
    )
    await asyncio.to_thread(creds.refresh, Request())
    return creds


def _normalize_shorts_title(title: str) -> str:
    clean = " ".join(title.split()).strip() or "Archon B2B Advisory #Shorts"
    if "#shorts" not in clean.lower():
        clean = f"{clean[:85]} #Shorts".strip()
    return clean[:100]


async def upload_youtube_short(
    *,
    video_bytes: bytes,
    title: str,
    description: str,
    tags: list[str] | None = None,
    config: NotificationConfig | None = None,
) -> YouTubeUploadResult:
    """Upload a vertical MP4 video to YouTube Data API v3 as a YouTube Short."""
    if not video_bytes:
        raise ValueError("Cannot upload empty video_bytes to YouTube.")

    cfg = config or NotificationConfig()
    creds = await _load_youtube_credentials()
    safe_title = _normalize_shorts_title(title)
    safe_desc = description.strip()
    if "#shorts" not in safe_desc.lower():
        safe_desc = f"{safe_desc}\n\n#Shorts".strip()

    privacy = cfg.youtube_privacy_status.strip().lower() or "private"
    body: dict[str, Any] = {
        "snippet": {
            "title": safe_title,
            "description": safe_desc[:5000],
            "tags": (tags or ["AI落地", "B2B顧問", "Shorts"])[:15],
            "categoryId": cfg.youtube_category_id,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    def _sync_insert() -> str:
        youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
        media = MediaInMemoryUpload(video_bytes, mimetype="video/mp4", chunksize=1024 * 1024, resumable=True)
        request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        while response is None:
            _, response = request.next_chunk()
        vid = str((response or {}).get("id") or "").strip()
        if not vid:
            raise RuntimeError(f"YouTube upload returned empty video id: {response!r}")
        return vid

    video_id = await asyncio.to_thread(_sync_insert)
    logger.info("YouTubeUploadService: Uploaded Short %s (privacy=%s)", video_id, privacy)
    return {
        "video_id": video_id,
        "watch_url": f"https://youtube.com/shorts/{video_id}",
        "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
        "privacy_status": privacy,
    }


async def backup_promo_video_to_storage(
    sb: Any,
    post_id: str,
    video_bytes: bytes,
    config: NotificationConfig | None = None,
) -> str | None:
    """Persist a promo MP4 copy to Supabase Storage so generated videos are never lost."""
    if not sb or not video_bytes:
        return None
    cfg = config or NotificationConfig()
    object_path = f"promo_videos/bob_promo_{post_id[:8]}.mp4"
    try:
        await asyncio.to_thread(
            lambda: sb.storage.from_(cfg.youtube_storage_bucket).upload(
                object_path,
                video_bytes,
                {"content-type": "video/mp4", "upsert": "true"},
            )
        )
        return f"{cfg.youtube_storage_bucket}/{object_path}"
    except Exception as exc:
        logger.warning(f"YouTubeUploadService: Storage backup failed for {post_id}: {exc}")
        return None


async def execute_promo_video_callback(
    *,
    sb: Any,
    post_id: str,
    post_title: str,
    post_content: str,
    chat_id: int | str,
    config: NotificationConfig,
    post_api_fn: Any,
) -> dict[str, Any]:
    """Generate B2B promo video, send Telegram preview, back up to Storage, and optionally upload to YouTube."""
    from .promo_video_service import generate_promo_video
    from .telegram_service import telegram_service

    try:
        video_res = await generate_promo_video(
            post_title, post_content, config=config, include_youtube_hd=config.youtube_upload_enabled
        )
        size_mb = video_res["video_size_bytes"] / (1024 * 1024)
        caption = (
            f"🎬 B2B 行銷短片（9:16）｜{post_title}\n"
            f"大小：{size_mb:.2f} MB｜Tokens：{video_res['llm_input_tokens']}+{video_res['llm_output_tokens']}"
        )
        sent = await telegram_service.send_video(
            video_res["video_bytes"], caption=caption, filename=f"bob_promo_{post_id[:8]}.mp4", parse_mode=""
        )
        hd_bytes = video_res.get("hd_video_bytes") or video_res["video_bytes"]
        backup_path = await backup_promo_video_to_storage(sb, post_id, hd_bytes, config=config)
        yt_res: YouTubeUploadResult | None = None
        if config.youtube_upload_enabled:
            uploaded = await upload_youtube_short(
                video_bytes=hd_bytes,
                title=video_res.get("yt_title") or post_title,
                description=video_res.get("yt_description") or video_res["voiceover"],
                tags=video_res.get("yt_tags"),
                config=config,
            )
            yt_res = uploaded
            await post_api_fn(
                "sendMessage",
                {
                    "chat_id": str(chat_id),
                    "text": (
                        f"📺 YouTube Shorts 已上傳（{uploaded['privacy_status']}）\n"
                        f"• 觀看：{uploaded['watch_url']}\n• Studio：{uploaded['studio_url']}"
                        + (f"\n• Storage 備份：{backup_path}" if backup_path else "")
                    ),
                },
                config,
            )
        return {
            "status": "processed" if sent else "failed",
            "action": "bg_vid",
            "post_id": post_id,
            "youtube": yt_res,
            "backup_path": backup_path,
        }
    except Exception as exc:
        logger.error(f"YouTubeUploadService: Promo video failed for {post_id}: {exc}", exc_info=True)
        await post_api_fn(
            "sendMessage",
            {"chat_id": str(chat_id), "text": f"⚠️ 行銷短片產出／上傳失敗（{post_id[:8]}）：{exc}"},
            config,
        )
        return {"status": "failed", "action": "bg_vid", "post_id": post_id, "error": str(exc)}
