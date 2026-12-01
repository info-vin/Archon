import asyncio
import base64
import json
import re
from enum import StrEnum
from typing import Any

import httpx

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NotificationConfig
from src.server.services.settings_service import SettingsService
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


class TelegramProxyMethod(StrEnum):
    SEND_MESSAGE = "sendMessage"
    ANSWER_CALLBACK_QUERY = "answerCallbackQuery"
    GET_UPDATES = "getUpdates"


class TelegramService:
    def __init__(self) -> None:
        pass

    @staticmethod
    def sanitize_markdown_snippet(text: str, max_length: int = 150) -> str:
        """Sanitizes text for safe Markdown parsing and truncates to a snippet."""
        if not text:
            return ""
        text = re.sub(r'http[s]?://\S+', '', text)
        text = re.sub(r'[*_`\[\]()#]', '', text)
        text = ' '.join(text.split())
        if len(text) > max_length:
            return text[:max_length].strip() + "..."
        return text

    async def _log_to_db(self, level: str, message: str, details: dict[str, Any] | None = None) -> None:
        """Inserts one archon_logs row. A failed insert is logged and does not propagate."""

        def _insert_log() -> None:
            try:
                from src.server.repositories.base_repository import BaseRepository

                sb = get_supabase_client()
                row: dict[str, Any] = {"source": "system-telegram", "level": level, "message": message[:500]}
                if details is not None:
                    row["details"] = details
                BaseRepository(sb).execute_query(sb.table("archon_logs").insert(row), "Failed to write to archon_logs")
            except Exception as ex:
                logger.error(f"TelegramService: Failed to write to archon_logs: {repr(ex)}")

        await asyncio.to_thread(_insert_log)

    @staticmethod
    def _message_id_from_response(response: httpx.Response) -> int | str | None:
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

    async def _log_delivery_success(self, response: httpx.Response, record_delivery: bool) -> None:
        """Records a successful daily-summary delivery. Logging never fails the send."""
        if not record_delivery:
            return
        await self._log_to_db(
            "INFO",
            "TelegramService: daily summary delivered",
            {"message_id": self._message_id_from_response(response)},
        )

    async def _get_config_async(self) -> NotificationConfig:
        def _fetch_db_sync() -> dict[str, str]:
            return SettingsService(get_supabase_client()).get_all_settings()

        max_retries = 3
        for attempt in range(max_retries):
            try:
                raw_settings = await asyncio.to_thread(_fetch_db_sync)
                return NotificationConfig.model_validate(raw_settings)
            except Exception as e:
                logger.warning(f"TelegramService: Failed to fetch settings from DB (Attempt {attempt + 1}/{max_retries}): {repr(e)}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(2)  # 合法

        await self._log_to_db("ERROR", "TelegramService: Failed to fetch TELEGRAM_TOKEN from Database after 3 retries (Timeout or network drop).")
        return NotificationConfig()

    async def get_config(self) -> NotificationConfig:
        """Public alias to load NotificationConfig via SSOT SettingsService."""
        return await self._get_config_async()

    async def _queue_failed_message(self, text: str) -> None:
        def _insert_task() -> None:
            try:
                from src.server.repositories.base_repository import BaseRepository

                sb = get_supabase_client()
                repo = BaseRepository(sb)
                success, p_res = repo.execute_query(sb.table("archon_projects").select("id").limit(1), "Fetch project")
                if not success or not p_res.get("data"):
                    logger.error("TelegramService: No project found to attach pending task.")
                    return
                project_id = p_res["data"][0]["id"]
                query = sb.table("archon_tasks").insert({
                    "title": "[System] Pending Telegram Alert",
                    "description": json.dumps({"text": text, "parse_mode": getattr(self, "_current_parse_mode", "Markdown")}),
                    "status": "todo",
                    "project_id": project_id,
                })
                repo.execute_query(query, "Failed to write to archon_tasks")
                logger.info("📦 TelegramService: Successfully persisted failed message to archon_tasks.")
            except Exception as ex:
                logger.error(f"TelegramService: Failed to persist to archon_tasks: {repr(ex)}")

        await asyncio.to_thread(_insert_task)

    @staticmethod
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

    async def _send_single_payload(
        self,
        api_url: str,
        payload: dict[str, str],
        config: NotificationConfig,
        original_chunk: str,
        is_retry: bool = False,
        record_delivery: bool = False,
    ) -> bool:
        """Sends a single chunk payload with retries and failure persistence."""
        max_retries = config.telegram_retries
        for attempt in range(max_retries):
            try:
                async with httpx.AsyncClient(timeout=config.telegram_timeout) as client:
                    response = await client.post(api_url, json=payload)
                    response.raise_for_status()
                    logger.info("✅ TelegramService: Message chunk sent successfully.")
                    await self._log_delivery_success(response, record_delivery)
                    return True
            except httpx.RequestError as e:
                err_msg = f"TelegramService: Network error sending message (Attempt {attempt + 1}/{max_retries}): {repr(e)}"
                logger.error(f"❌ {err_msg}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(2)  # 合法
                else:
                    await self._log_to_db("ERROR", err_msg)
                    if not is_retry:
                        await self._queue_failed_message(original_chunk)
            except httpx.HTTPStatusError as e:
                err_msg = f"TelegramService: HTTP error sending message: {repr(e)} - Response: {e.response.text}"
                if e.response.status_code == 400 and payload.get("parse_mode"):
                    logger.warning("⚠️ TelegramService: 400 parse entity error detected, falling back to plain text payload.")
                    plain_payload = {k: v for k, v in payload.items() if k != "parse_mode"}
                    try:
                        async with httpx.AsyncClient(timeout=config.telegram_timeout) as client:
                            resp_fallback = await client.post(api_url, json=plain_payload)
                            resp_fallback.raise_for_status()
                            await self._log_to_db("WARNING", f"TelegramService: 400 markdown parse error recovered via plain text fallback. ({e.response.text[:100]})")
                            await self._log_delivery_success(resp_fallback, record_delivery)
                            return True
                    except Exception as fb_err:
                        fb_err_msg = f"TelegramService: Fallback plain text failed: {fb_err}"
                        logger.error(f"❌ {fb_err_msg}")
                        await self._log_to_db("ERROR", fb_err_msg)
                else:
                    logger.error(f"❌ {err_msg}")
                    await self._log_to_db("ERROR", err_msg)

                if e.response.status_code >= 500:
                    if not is_retry:
                        await self._queue_failed_message(original_chunk)
                    if attempt < max_retries - 1:
                        await asyncio.sleep(2)  # 合法
                        continue
                return False
            except Exception as e:
                err_msg = f"TelegramService: Unexpected error sending message: {repr(e)}"
                logger.error(f"❌ {err_msg}")
                await self._log_to_db("ERROR", err_msg)
                return False
        return False

    async def post_api(
        self,
        method: str,
        payload: dict[str, Any],
        config: NotificationConfig | None = None,
        http_client_cls: Any = None,
    ) -> dict[str, Any]:
        """Single outbound Bot API transport (Vercel Proxy first, direct API fallback)."""
        cfg = config or await self._get_config_async()
        if not cfg.telegram_token:
            return {"ok": False, "error": "Missing TELEGRAM_TOKEN"}

        client_cls = http_client_cls or httpx.AsyncClient
        if method in TelegramProxyMethod._value2member_map_ and cfg.telegram_proxy_url:
            proxy_payload = {"bot_token": cfg.telegram_token, "method": method, **payload}
            try:
                async with client_cls(timeout=cfg.telegram_timeout) as client:
                    resp = await client.post(cfg.telegram_proxy_url, json=proxy_payload)
                    try:
                        data = resp.json()
                    except ValueError:
                        data = {}
                    status_code = getattr(resp, "status_code", 200)
                    if isinstance(status_code, int) and status_code >= 400:
                        logger.warning(f"TelegramService: Telegram returned HTTP {status_code} via proxy for '{method}': {data}")
                        return data if isinstance(data, dict) else {"ok": False, "status_code": status_code}
                    return data if isinstance(data, dict) else {"ok": True}
            except httpx.RequestError as proxy_err:
                logger.warning(f"TelegramService: Proxy '{method}' unreachable ({proxy_err}), falling back to direct API...")

        url = f"{cfg.telegram_api_base_url.rstrip('/')}/bot{cfg.telegram_token}/{method}"
        try:
            async with client_cls(timeout=cfg.telegram_timeout) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, dict) else {"ok": True}
        except Exception as e:
            logger.error(f"TelegramService: API call '{method}' failed: {e}")
            return {"ok": False, "error": str(e)}

    async def send_message(
        self,
        text: str,
        parse_mode: str = "Markdown",
        is_retry: bool = False,
        *,
        record_delivery: bool = False,
    ) -> bool:
        """Sends a message via Telegram Bot API with safe chunking and rate spacing."""
        self._current_parse_mode = parse_mode
        config = await self._get_config_async()
        bot_token, chat_id = config.telegram_token, config.telegram_chat_id
        if not bot_token or not chat_id:
            msg = "TelegramService: TELEGRAM_TOKEN or TELEGRAM_TO not configured. Skipping alert."
            logger.warning(msg)
            await self._log_to_db("ERROR", msg)
            return False

        if config.telegram_proxy_url:
            api_url = config.telegram_proxy_url
            base_payload = {"bot_token": bot_token, "chat_id": chat_id, "parse_mode": parse_mode}
        else:
            api_url = f"{config.telegram_api_base_url.rstrip('/')}/bot{bot_token}/sendMessage"
            base_payload = {"chat_id": chat_id, "parse_mode": parse_mode}

        chunks = self.split_message_chunks(text)
        if not chunks:
            return True

        overall_success = True
        for i, chunk in enumerate(chunks):
            chunk_success = await self._send_single_payload(
                api_url=api_url,
                payload={**base_payload, "text": chunk},
                config=config,
                original_chunk=chunk,
                is_retry=is_retry,
                record_delivery=record_delivery,
            )
            if not chunk_success:
                overall_success = False
                logger.error(f"❌ TelegramService: Failed sending chunk {i + 1}/{len(chunks)}. Aborting further chunks.")
                break
            if i < len(chunks) - 1:
                await asyncio.sleep(0.5)  # 合法
        return overall_success

    async def _send_media(
        self, *, endpoint: str, field_name: str, proxy_b64_key: str, mime_type: str,
        media_bytes: bytes, filename: str, caption: str | None = None,
        parse_mode: str = "Markdown", reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        """Shared proxy-first + direct-fallback media uploader for sendVoice / sendPhoto."""
        config = await self._get_config_async()
        bot_token, chat_id = config.telegram_token, config.telegram_chat_id
        if not bot_token or not chat_id:
            msg = f"TelegramService: TELEGRAM_TOKEN or TELEGRAM_TO not configured. Skipping {endpoint}."
            logger.warning(msg)
            await self._log_to_db("ERROR", msg)
            return False

        direct_url = f"{config.telegram_api_base_url.rstrip('/')}/bot{bot_token}/{endpoint}"
        proxy_url = config.telegram_proxy_url
        short_cap = caption[:1024] if caption else None
        for attempt in range(config.telegram_retries):
            try:
                async with httpx.AsyncClient(timeout=config.telegram_timeout) as client:
                    if proxy_url:
                        try:
                            p_body: dict[str, Any] = {"bot_token": bot_token, "chat_id": str(chat_id), proxy_b64_key: base64.b64encode(media_bytes).decode("ascii"), "filename": filename}
                            if short_cap:
                                p_body["caption"] = short_cap
                            if parse_mode:
                                p_body["parse_mode"] = parse_mode
                            if reply_markup:
                                p_body["reply_markup"] = reply_markup
                            p_resp = await client.post(proxy_url, json=p_body)
                            if p_resp.status_code == 400 and parse_mode:
                                p_body.pop("parse_mode", None)
                                p_resp = await client.post(proxy_url, json=p_body)
                            p_resp.raise_for_status()
                            return True
                        except (httpx.RequestError, httpx.HTTPStatusError) as proxy_err:
                            logger.warning(f"TelegramService: Proxy {endpoint} failed ({proxy_err}), falling back to Direct...")

                    form: dict[str, str] = {"chat_id": str(chat_id)}
                    if short_cap:
                        form["caption"] = short_cap
                        if parse_mode:
                            form["parse_mode"] = parse_mode
                    if reply_markup:
                        form["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
                    resp = await client.post(direct_url, data=form, files={field_name: (filename, media_bytes, mime_type)})
                    if resp.status_code == 400 and parse_mode:
                        form.pop("parse_mode", None)
                        resp = await client.post(direct_url, data=form, files={field_name: (filename, media_bytes, mime_type)})
                    resp.raise_for_status()
                    return True
            except Exception as e:
                logger.warning(f"TelegramService: Failed {endpoint} (Attempt {attempt + 1}/{config.telegram_retries}): {repr(e)}")
                if attempt < config.telegram_retries - 1:
                    await asyncio.sleep(2)  # 合法
        await self._log_to_db("ERROR", f"TelegramService: Exhausted retries for {endpoint}.")
        if caption:
            await self.send_message(caption, parse_mode=parse_mode)
        return False

    async def send_voice(
        self, voice_bytes: bytes, caption: str | None = None, filename: str = "briefing.wav", parse_mode: str = "Markdown"
    ) -> bool:
        """Sends a native Telegram voice bubble (sendVoice) with proxy-first and direct fallback."""
        return await self._send_media(
            endpoint="sendVoice", field_name="voice", proxy_b64_key="voice_base64", mime_type="audio/wav",
            media_bytes=voice_bytes, filename=filename, caption=caption, parse_mode=parse_mode,
        )

    async def send_photo(
        self, photo_bytes: bytes, caption: str | None = None, filename: str = "executive_card.png",
        parse_mode: str = "Markdown", reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        """Sends a PNG photo card (sendPhoto) with optional inline keyboard buttons."""
        return await self._send_media(
            endpoint="sendPhoto", field_name="photo", proxy_b64_key="photo_base64", mime_type="image/png",
            media_bytes=photo_bytes, filename=filename, caption=caption, parse_mode=parse_mode, reply_markup=reply_markup,
        )


telegram_service = TelegramService()
