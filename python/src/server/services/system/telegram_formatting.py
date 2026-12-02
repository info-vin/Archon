"""
Pure formatting, chunking, response parsing, and media payload builders for TelegramService.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx


def sanitize_markdown_snippet(text: str, max_length: int = 150) -> str:
    """Sanitizes text for safe Markdown parsing and truncates to a snippet."""
    if not text:
        return ""
    text = re.sub(r"http[s]?://\S+", "", text)
    text = re.sub(r"[*_`\[\]()#]", "", text)
    text = " ".join(text.split())
    if len(text) > max_length:
        return text[:max_length].strip() + "..."
    return text


def extract_message_id_from_response(response: httpx.Response) -> int | str | None:
    """Returns Telegram result.message_id, or None when the body cannot be read."""
    try:
        body = response.json()
    except Exception:
        return None
    result = body.get("result") if isinstance(body, dict) else None
    if not isinstance(result, dict):
        return None
    message_id = result.get("message_id")
    if isinstance(message_id, bool) or not isinstance(message_id, int | str):
        return None
    return message_id


def split_message_chunks(text: str, max_chunk_size: int = 3800) -> list[str]:
    """Splits long text into chunks safely within Telegram's 4096-char limit."""
    if not text:
        return []
    if len(text) <= max_chunk_size:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chunk_size:
            chunks.append(remaining)
            break
        split_idx = remaining.rfind("\n\n", 0, max_chunk_size)
        if split_idx == -1 or split_idx < max_chunk_size // 3:
            split_idx = remaining.rfind("\n", 0, max_chunk_size)
        if split_idx == -1 or split_idx < max_chunk_size // 3:
            split_idx = remaining.rfind(" ", 0, max_chunk_size)
        if split_idx == -1 or split_idx < max_chunk_size // 3:
            split_idx = max_chunk_size
        chunk = remaining[:split_idx].strip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[split_idx:].lstrip()

    total = len(chunks)
    if total > 1:
        return [f"📄 [{i + 1}/{total}]\n{chunk}" for i, chunk in enumerate(chunks)]
    return chunks


def build_media_proxy_payload(
    *,
    bot_token: str,
    chat_id: str,
    proxy_b64_key: str,
    media_bytes: bytes,
    filename: str,
    caption: str | None,
    parse_mode: str,
    reply_markup: dict[str, Any] | None,
) -> dict[str, Any]:
    """Builds JSON payload for Vercel Telegram proxy media uploads."""
    payload: dict[str, Any] = {
        "bot_token": bot_token,
        "chat_id": str(chat_id),
        proxy_b64_key: base64.b64encode(media_bytes).decode("ascii"),
        "filename": filename,
    }
    if caption:
        payload["caption"] = caption
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return payload


def build_media_direct_form(
    *,
    chat_id: str,
    caption: str | None,
    parse_mode: str,
    reply_markup: dict[str, Any] | None,
) -> dict[str, str]:
    """Builds multipart form fields for direct Telegram Bot API media uploads."""
    form: dict[str, str] = {"chat_id": str(chat_id)}
    if caption:
        form["caption"] = caption
        if parse_mode:
            form["parse_mode"] = parse_mode
    if reply_markup:
        form["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    return form
