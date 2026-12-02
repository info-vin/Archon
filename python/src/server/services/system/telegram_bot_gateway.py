"""
Bidirectional Telegram Bot Gateway.

Routes inbound webhooks (/status, /task, @agent, inline approval & lead callbacks)
while sharing config & outbound transport with telegram_service (SSOT).
"""

from __future__ import annotations

import asyncio
import hmac
from collections import deque
from enum import StrEnum
from typing import Any

import httpx

from src.agents.approval_manager import AgentApprovalManager
from src.agents.workflow import WorkflowEngine
from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NetworkConfig, NotificationConfig
from src.server.services.guardrail_service import GuardrailService
from src.server.services.settings_service import SettingsService
from src.server.utils import get_supabase_client

from .telegram_command_handlers import (
    create_inbound_task,
    dispatch_inbound_task,
    handle_inbound_message,
    parse_task_command,
    send_task_completion_notification,
)
from .telegram_executive_card import handle_executive_decision_callback, is_executive_decision_callback
from .telegram_lead_handlers import (
    build_blog_card_payload,
    build_lead_card_payload,
    create_telegraph_preview,
    handle_blog_callback_query,
    handle_lead_callback_query,
    is_blog_callback,
    is_lead_callback,
)
from .telegram_service import telegram_service

logger = get_logger(__name__)

_LAST_UPDATE_SETTING_KEY = "TELEGRAM_LAST_UPDATE_ID"


class TelegramApprovalAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class TelegramBotGateway:
    """Bidirectional Telegram command, HITL approval, and lead closed-loop gateway."""

    def __init__(self, max_dedup_ids: int = 500) -> None:
        self._processed_update_ids: deque[int] = deque(maxlen=max_dedup_ids)

    async def get_config(self) -> NotificationConfig:
        try:
            return await telegram_service.get_config()
        except Exception as e:
            logger.warning(f"TelegramBotGateway: Failed to load NotificationConfig: {e}")
            return NotificationConfig()

    @staticmethod
    def verify_webhook_secret(header_secret: str | None, config: NotificationConfig) -> bool:
        """Fail-closed verification of X-Telegram-Bot-Api-Secret-Token."""
        expected = (config.telegram_webhook_secret or "").strip()
        if not expected or not header_secret:
            return False
        return hmac.compare_digest(header_secret.strip(), expected)

    @staticmethod
    def is_chat_allowed(chat_id: str | int | None, config: NotificationConfig) -> bool:
        """Checks whether the sender chat_id is in the configured allowlist."""
        if chat_id is None:
            return False
        allowed: set[str] = set()
        if config.telegram_chat_id:
            allowed.add(str(config.telegram_chat_id).strip())
        if config.telegram_allowed_chat_ids:
            for item in config.telegram_allowed_chat_ids.split(","):
                if item.strip():
                    allowed.add(item.strip())
        return str(chat_id).strip() in allowed

    async def _post_telegram_api(
        self, method: str, payload: dict[str, Any], config: NotificationConfig
    ) -> dict[str, Any]:
        # Pass gateway module's httpx.AsyncClient so tests patching telegram_bot_gateway.httpx.AsyncClient work cleanly.
        return await telegram_service.post_api(method, payload, config, http_client_cls=httpx.AsyncClient)

    async def send_approval_card(
        self,
        approval_id: str,
        title: str,
        summary: str,
        chat_id: str | None = None,
        config: NotificationConfig | None = None,
    ) -> bool:
        """Sends an interactive Telegram approval card with Approve/Reject inline buttons."""
        cfg = config or await self.get_config()
        target_chat = chat_id or cfg.telegram_chat_id
        if not target_chat:
            logger.warning("TelegramBotGateway: No target chat_id configured for approval card.")
            return False

        payload: dict[str, Any] = {
            "chat_id": str(target_chat),
            "text": f"🛡️ *待審批動作*\n*{title}*\n\n{summary[:800]}",
            "parse_mode": "Markdown",
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {"text": "✅ 核准執行", "callback_data": f"approve:{approval_id}"},
                        {"text": "❌ 退回取消", "callback_data": f"reject:{approval_id}"},
                    ]
                ]
            },
        }
        res = await self._post_telegram_api("sendMessage", payload, cfg)
        return bool(res.get("ok"))

    async def send_lead_action_card(
        self,
        lead: dict[str, Any],
        chat_id: str | None = None,
        config: NotificationConfig | None = None,
    ) -> bool:
        """Push an interactive dual-track lead card with inline URL & action buttons."""
        cfg = config or await self.get_config()
        target_chat = chat_id or cfg.telegram_chat_id
        if not target_chat:
            logger.warning("TelegramBotGateway: No target chat_id configured for lead card.")
            return False
        payload = build_lead_card_payload(lead, str(target_chat))
        res = await self._post_telegram_api("sendMessage", payload, cfg)
        return bool(res.get("ok"))

    async def send_blog_approval_card(
        self,
        post_id: str,
        title: str,
        excerpt: str = "",
        *,
        content: str = "",
        ai_score: int | None = None,
        key_points: list[str] | None = None,
        used_references: list[str] | None = None,
    ) -> bool:
        """Send an A+B hybrid Telegram approval card with red-flag audit and Instant View preview."""
        cfg = await self.get_config()
        target_chat = cfg.telegram_chat_id
        if not target_chat:
            logger.warning("TelegramBotGateway: No target chat_id configured for blog approval card.")
            return False
        red_flags = GuardrailService.find_red_flags(f"{title}\n{excerpt}\n{content}", cfg.blog_forbidden_terms)
        preview_url = (
            await create_telegraph_preview(title, content, cfg) if (content and not red_flags) else None
        )
        edit_url = f"{NetworkConfig().frontend_url.rstrip('/')}/brand"
        payload = build_blog_card_payload(
            post_id,
            title,
            excerpt,
            str(target_chat),
            ai_score=ai_score,
            word_count=len(content) if content else None,
            key_points=key_points,
            used_references=used_references,
            red_flags=red_flags,
            preview_url=preview_url,
            edit_url=edit_url,
        )
        res = await self._post_telegram_api("sendMessage", payload, cfg)
        return bool(res.get("ok"))

    async def _handle_callback_query(
        self,
        callback: dict[str, Any],
        config: NotificationConfig,
        approval_mgr: AgentApprovalManager | None = None,
        workflow_engine: WorkflowEngine | None = None,
    ) -> dict[str, Any]:
        chat_id = callback.get("message", {}).get("chat", {}).get("id")
        if not self.is_chat_allowed(chat_id, config):
            logger.warning(f"TelegramBotGateway: Blocked unauthorized callback from chat_id={chat_id}")
            return {"status": "unauthorized"}

        data = str(callback.get("data") or "").strip()
        callback_id = str(callback.get("id") or "")
        if ":" not in data:
            return {"status": "ignored", "reason": "invalid_callback_data"}

        action_raw, item_id = data.split(":", 1)
        if is_lead_callback(data):
            return await handle_lead_callback_query(
                action_raw=action_raw,
                lead_id=item_id,
                chat_id=chat_id,
                callback_id=callback_id,
                config=config,
                post_api_fn=self._post_telegram_api,
            )
        if is_executive_decision_callback(data):
            return await handle_executive_decision_callback(
                action_raw=action_raw,
                decision_id=item_id,
                chat_id=chat_id,
                callback_id=callback_id,
                config=config,
                post_api_fn=self._post_telegram_api,
            )
        if is_blog_callback(data):
            return await handle_blog_callback_query(
                action_raw=action_raw,
                post_id=item_id,
                chat_id=chat_id,
                callback_id=callback_id,
                config=config,
                post_api_fn=self._post_telegram_api,
            )

        try:
            action = TelegramApprovalAction(action_raw)
        except ValueError:
            return {"status": "ignored", "reason": "unknown_action"}
        if not item_id:
            return {"status": "ignored", "reason": "missing_approval_id"}

        mgr = approval_mgr or AgentApprovalManager()
        approved = action == TelegramApprovalAction.APPROVE
        try:
            dto = await mgr.review_approval(
                approval_id=item_id,
                approved=approved,
                reviewer_id=f"telegram:{chat_id}",
                reason="Approved via Telegram" if approved else "Rejected via Telegram",
            )
        except ValueError:
            msg = f"⚠️ 審批單 ({item_id[:8]}) 不存在或已失效。"
            if callback_id:
                await self._post_telegram_api("answerCallbackQuery", {"callback_query_id": callback_id, "text": msg}, config)
            return {"status": "not_found", "approval_id": item_id}

        resumed = False
        if approved and dto.conversation_id:
            engine = workflow_engine or WorkflowEngine()
            resume_res = await engine.resume_from_checkpoint(dto.conversation_id)
            resumed = bool(resume_res.get("success"))

        reply_text = (
            f"✅ 已核准 ({item_id[:8]})" + ("，流程已續跑完成。" if resumed else "，狀態已更新。")
            if approved
            else f"❌ 已退回 ({item_id[:8]})。"
        )
        if callback_id:
            await self._post_telegram_api("answerCallbackQuery", {"callback_query_id": callback_id, "text": reply_text}, config)
        await self._post_telegram_api("sendMessage", {"chat_id": str(chat_id), "text": reply_text}, config)
        return {"status": "processed", "action": action.value, "approval_id": item_id, "resumed": resumed}

    async def _handle_message(
        self,
        message: dict[str, Any],
        config: NotificationConfig,
        approval_mgr: AgentApprovalManager | None = None,
    ) -> dict[str, Any]:
        return await handle_inbound_message(
            message,
            config,
            is_chat_allowed_fn=self.is_chat_allowed,
            post_api_fn=self._post_telegram_api,
            create_task_fn=self._create_inbound_task,
            dispatch_task_fn=self._dispatch_inbound_task,
            approval_mgr=approval_mgr,
        )

    async def handle_update(
        self,
        update: dict[str, Any],
        config: NotificationConfig | None = None,
        approval_mgr: AgentApprovalManager | None = None,
        workflow_engine: WorkflowEngine | None = None,
    ) -> dict[str, Any]:
        """Processes a single Telegram update (message or callback_query) idempotently."""
        update_id = update.get("update_id")
        if isinstance(update_id, int):
            if update_id in self._processed_update_ids:
                return {"status": "duplicate_ignored", "update_id": update_id}
            self._processed_update_ids.append(update_id)

        cfg = config or await self.get_config()
        if "callback_query" in update and isinstance(update["callback_query"], dict):
            return await self._handle_callback_query(update["callback_query"], cfg, approval_mgr=approval_mgr, workflow_engine=workflow_engine)
        if "message" in update and isinstance(update["message"], dict):
            return await self._handle_message(update["message"], cfg, approval_mgr=approval_mgr)
        return {"status": "ignored", "reason": "unsupported_update_type"}

    async def _create_inbound_task(self, instruction: str, assignee_id: str, assignee_name: str) -> str:
        return await create_inbound_task(instruction, assignee_id, assignee_name)

    @staticmethod
    def _dispatch_inbound_task(task_id: str, assignee_id: str) -> None:
        dispatch_inbound_task(task_id, assignee_id)

    @staticmethod
    def _parse_task_command(text: str) -> tuple[str, str, str]:
        return parse_task_command(text)

    async def poll_missed_updates(self, config: NotificationConfig | None = None) -> int:
        """HF Space wake-up recovery: polls missed updates with persisted offset to prevent replays."""
        cfg = config or await self.get_config()
        if not cfg.telegram_token:
            return 0

        def _get_last_offset() -> int:
            try:
                raw = SettingsService(get_supabase_client()).get_setting(_LAST_UPDATE_SETTING_KEY)
                return int(raw) + 1 if raw else 0
            except Exception:
                return 0

        def _save_last_update_id(max_id: int) -> None:
            try:
                SettingsService(get_supabase_client()).set_setting(_LAST_UPDATE_SETTING_KEY, str(max_id))
            except Exception as e:
                logger.warning(f"TelegramBotGateway: Failed to persist {_LAST_UPDATE_SETTING_KEY}: {e}")

        offset = await asyncio.to_thread(_get_last_offset)
        payload: dict[str, Any] = {"timeout": 1, "limit": 20}
        if offset > 0:
            payload["offset"] = offset
        res = await self._post_telegram_api("getUpdates", payload, cfg)
        updates = res.get("result")
        if not isinstance(updates, list):
            return 0

        processed, max_seen = 0, 0
        for upd in updates:
            if isinstance(upd, dict):
                uid = upd.get("update_id")
                if isinstance(uid, int) and uid > max_seen:
                    max_seen = uid
                await self.handle_update(upd, config=cfg)
                processed += 1
        if max_seen > 0:
            await asyncio.to_thread(_save_last_update_id, max_seen)
        return processed

    async def notify_task_completion(
        self,
        task_id: str,
        task_title: str,
        content: str,
        success: bool = True,
        config: NotificationConfig | None = None,
    ) -> bool:
        """Pushes completion/failure summary back to Telegram for tasks created via Telegram."""
        cfg = config or await self.get_config()
        return await send_task_completion_notification(
            task_id, task_title, content, success=success, config=cfg, post_api_fn=self._post_telegram_api
        )


telegram_bot_gateway = TelegramBotGateway()
