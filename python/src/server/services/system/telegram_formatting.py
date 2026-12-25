"""
Pure formatting, chunking, response parsing, and media payload builders for TelegramService.
"""

from __future__ import annotations

import base64
import io
import json
import re
import wave
from collections.abc import Awaitable, Callable
from html import escape
from typing import Any

import httpx

from src.server.config.logfire_config import get_logger

logger = get_logger(__name__)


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


def extract_wav_duration_seconds(audio_bytes: bytes) -> int | None:
    """Return integer duration in seconds from a WAV header when valid, else None."""
    if not audio_bytes or len(audio_bytes) < 44:
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            rate = wf.getframerate()
            return max(1, round(wf.getnframes() / rate)) if rate > 0 else None
    except Exception:
        return None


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
    extra_fields: dict[str, Any] | None = None,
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
    if extra_fields:
        for k, v in extra_fields.items():
            if v is not None:
                payload[k] = v
    return payload


def build_media_direct_form(
    *,
    chat_id: str,
    caption: str | None,
    parse_mode: str,
    reply_markup: dict[str, Any] | None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Builds multipart form fields for direct Telegram Bot API media uploads."""
    form: dict[str, str] = {"chat_id": str(chat_id)}
    if caption:
        form["caption"] = caption
        if parse_mode:
            form["parse_mode"] = parse_mode
    if reply_markup:
        form["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    if extra_fields:
        for k, v in extra_fields.items():
            if v is not None:
                form[k] = str(v)
    return form


def _format_inline_telegram_html(escaped_line: str) -> str:
    """Convert markdown inline bold, code, and links on an HTML-escaped line."""
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', escaped_line)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return out


def markdown_report_to_telegram_html(text: str) -> str:
    """Convert Markdown executive reports (headings, bold, GFM tables) to clean Telegram HTML."""
    if not text:
        return ""

    out_lines: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            out_lines.append("")
            continue
        if re.match(r"^[-_*]{3,}$", stripped):
            continue
        if re.match(r"^\|[\s:\-|]+\|$", stripped):
            continue

        heading_match = re.match(r"^#{1,6}\s+(.+)$", stripped)
        if heading_match:
            clean_heading = heading_match.group(1).replace("**", "").strip()
            out_lines.append(f"<b>{escape(clean_heading, quote=False)}</b>")
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.replace("**", "").strip() for c in stripped.strip("|").split("|")]
            cells = [c for c in cells if c]
            if not cells:
                continue
            if len(cells) == 1:
                out_lines.append(f"• {escape(cells[0], quote=False)}")
            elif len(cells) == 2:
                out_lines.append(f"• <b>{escape(cells[0], quote=False)}</b>：{escape(cells[1], quote=False)}")
            else:
                rest = "｜".join(escape(c, quote=False) for c in cells[1:])
                out_lines.append(f"• <b>{escape(cells[0], quote=False)}</b>：{rest}")
            continue

        escaped = escape(raw_line, quote=False)
        out_lines.append(_format_inline_telegram_html(escaped))

    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines))
    return collapsed.strip()


async def react_to_message(
    post_api_fn: Callable[[str, dict[str, Any], Any], Awaitable[dict[str, Any]]],
    config: Any,
    chat_id: int | str,
    message_id: int | str | None,
    emoji: str = "👀",
) -> None:
    """Fail-open Telegram setMessageReaction helper for zero-noise command acknowledgement."""
    if message_id is None:
        return
    try:
        await post_api_fn(
            "setMessageReaction",
            {"chat_id": str(chat_id), "message_id": message_id, "reaction": [{"type": "emoji", "emoji": emoji}]},
            config,
        )
    except Exception as exc:
        logger.debug("TelegramFormatting: setMessageReaction skipped: %s", exc)


async def send_photo_with_overflow_text(
    telegram_svc: Any,
    png_bytes: bytes,
    *,
    caption: str,
    filename: str,
    parse_mode: str = "",
    reply_markup: dict[str, Any] | None = None,
    config: Any = None,
) -> bool:
    """Send a PNG card and follow up with full text only when caption exceeds Telegram's 1024-char limit."""
    sent = await telegram_svc.send_photo(
        png_bytes, caption=caption, filename=filename, parse_mode=parse_mode, reply_markup=reply_markup, config=config
    )
    if sent and len(caption) > 1024:
        await telegram_svc.send_message(caption, parse_mode=parse_mode)
    return bool(sent)


async def reply_callback_and_message(
    post_api_fn: Callable[[str, dict[str, Any], Any], Awaitable[dict[str, Any]]],
    config: Any,
    chat_id: int | str,
    callback_id: str,
    callback_text: str,
    message_text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
    disable_preview: bool = False,
    message_id: int | str | None = None,
    clear_markup: bool = False,
    edit_in_place: bool = False,
) -> None:
    """Acknowledge a Telegram callback query, clear stale buttons, and stamp in-place or send a reply."""
    if callback_id:
        await post_api_fn("answerCallbackQuery", {"callback_query_id": callback_id, "text": callback_text}, config)
    if clear_markup and message_id is not None:
        try:
            await post_api_fn(
                "editMessageReplyMarkup",
                {"chat_id": str(chat_id), "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
                config,
            )
        except Exception as exc:
            logger.debug("TelegramFormatting: Failed to clear stale inline markup: %s", exc)
    if edit_in_place and message_id is not None:
        for method, field in (("editMessageText", "text"), ("editMessageCaption", "caption")):
            try:
                edit_res = await post_api_fn(
                    method, {"chat_id": str(chat_id), "message_id": message_id, field: message_text}, config
                )
                if isinstance(edit_res, dict) and edit_res.get("ok"):
                    return
            except Exception as exc:
                logger.debug("TelegramFormatting: %s skipped: %s", method, exc)
    payload: dict[str, Any] = {"chat_id": str(chat_id), "text": message_text}
    if disable_preview:
        payload["disable_web_page_preview"] = True
    if reply_markup:
        payload["reply_markup"] = reply_markup
    await post_api_fn("sendMessage", payload, config)


async def post_with_parse_fallback(
    client: httpx.AsyncClient,
    url: str,
    *,
    parse_mode: str,
    json_body: dict[str, Any] | None = None,
    form_data: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
) -> tuple[httpx.Response, bool, str]:
    """POST payload and strip parse_mode once on HTTP 400 parse errors."""
    async def _send() -> httpx.Response:
        if json_body is not None:
            return await client.post(url, json=json_body)
        return await client.post(url, data=form_data, files=files)

    try:
        resp = await _send()
        if resp.status_code == 400 and parse_mode:
            raise httpx.HTTPStatusError("400", request=resp.request, response=resp)
        resp.raise_for_status()
        return resp, False, ""
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 400 or not parse_mode:
            raise
        err_txt = exc.response.text
        if json_body is not None:
            json_body.pop("parse_mode", None)
        elif form_data is not None:
            form_data.pop("parse_mode", None)
        resp = await _send()
        resp.raise_for_status()
        return resp, True, err_txt


_INLINE_MD_RE = re.compile(
    r"\[([^\]]+)\]\((https?://[^\s)]+)\)|\*\*(.+?)\*\*|`([^`]+)`|\*([^*\n]+)\*"
)


def _parse_telegraph_inline(text: str) -> list[Any]:
    """Convert inline markdown (**bold**, *italic*, `code`, [text](url)) to Telegraph DOM children."""
    cleaned = text.replace(r"\$", "$")
    children: list[Any] = []
    pos = 0
    for m in _INLINE_MD_RE.finditer(cleaned):
        if m.start() > pos:
            children.append(cleaned[pos : m.start()])
        label, url, bold, code, italic = m.groups()
        if label is not None and url is not None:
            children.append({"tag": "a", "attrs": {"href": url}, "children": [label]})
        elif bold is not None:
            children.append({"tag": "strong", "children": [bold]})
        elif code is not None:
            children.append({"tag": "code", "children": [code]})
        elif italic is not None:
            children.append({"tag": "em", "children": [italic]})
        pos = m.end()
    if pos < len(cleaned):
        children.append(cleaned[pos:])
    return children or [cleaned]


def markdown_to_telegraph_nodes(content: str, *, skip_title: str = "") -> list[dict[str, Any]]:
    """Convert Markdown article content into valid Telegraph DOM nodes (figures, headings, lists, blockquotes)."""
    nodes: list[dict[str, Any]] = []
    lines, title_norm, i = content.splitlines(), skip_title.strip(), 0
    while i < len(lines):
        raw = lines[i].strip()
        if not raw or (i == 0 and raw.startswith("# ") and title_norm and raw[2:].strip() == title_norm):
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,})", raw):
            nodes.append({"tag": "hr"})
            i += 1
            continue
        if img_m := re.fullmatch(r"!\[([^\]]*)\]\((https?://[^\s)]+)\)", raw):
            alt, img_url = img_m.groups()
            fig: list[dict[str, Any]] = [{"tag": "img", "attrs": {"src": img_url}}]
            if alt.strip():
                fig.append({"tag": "figcaption", "children": [alt.strip()]})
            nodes.append({"tag": "figure", "children": fig})
            i += 1
            continue
        if heading_m := re.match(r"^(#{1,4})\s+(.+)$", raw):
            tag = "h3" if len(heading_m.group(1)) <= 2 else "h4"
            nodes.append({"tag": tag, "children": _parse_telegraph_inline(heading_m.group(2))})
            i += 1
            continue
        if raw.startswith(">"):
            q_children: list[Any] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q_line = re.sub(r"^#{1,4}\s+", "", re.sub(r"^>\s*", "", lines[i].strip()))
                if q_children and q_line:
                    q_children.append({"tag": "br"})
                if q_line:
                    q_children.extend(_parse_telegraph_inline(q_line))
                i += 1
            if q_children:
                nodes.append({"tag": "blockquote", "children": q_children})
            continue
        list_pat = r"^[-*]\s+" if re.match(r"^[-*]\s+", raw) else (r"^\d+\.\s+" if re.match(r"^\d+\.\s+", raw) else "")
        if list_pat:
            list_tag = "ul" if list_pat.startswith("^[-") else "ol"
            items: list[dict[str, Any]] = []
            while i < len(lines) and re.match(list_pat, lines[i].strip()):
                items.append({"tag": "li", "children": _parse_telegraph_inline(re.sub(list_pat, "", lines[i].strip()))})
                i += 1
            nodes.append({"tag": list_tag, "children": items})
            continue
        nodes.append({"tag": "p", "children": _parse_telegraph_inline(raw)})
        i += 1
    return nodes
