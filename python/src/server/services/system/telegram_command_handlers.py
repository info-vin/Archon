"""
Telegram Inbound Command & Task Closed-Loop Handlers.

Handles `/status`, `/task`, `@agent` parsing, inbound task creation/dispatch,
and completion notifications for Telegram-originated tasks.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from src.agents.approval_manager import AgentApprovalManager
from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.schemas.settings import NotificationConfig
from src.server.services.scheduler.utils import get_default_project_id
from src.server.services.shared_constants import AI_AGENT_ROLES, AgentNames, AgentUUIDs
from src.server.utils import get_supabase_client

from .telegram_formatting import react_to_message

logger = get_logger(__name__)

TELEGRAM_TASK_PREFIX = "[Telegram]"
_NOTIFIED_COMPLETION_KEYS: deque[str] = deque(maxlen=500)

PostApiFn = Callable[[str, dict[str, Any], NotificationConfig], Awaitable[dict[str, Any]]]


def parse_task_command(text: str) -> tuple[str, str, str]:
    """Parse `/task ...` or `@agent ...` using AI_AGENT_ROLES SSOT."""
    stripped = text.strip()
    lowered = stripped.lower()
    if lowered.startswith("@"):
        mention_token = lowered.split(None, 1)[0][1:]
        for role_name, role_uuid in AI_AGENT_ROLES.items():
            base = role_name.split("(")[0].strip().lower()
            aliases = {base, base[:-3]} if base.endswith("bot") else {base}
            if mention_token in aliases:
                return role_uuid, role_name, stripped[len(mention_token) + 1 :].strip()
    if lowered.startswith("/task"):
        return AgentUUIDs.SUPERVISOR, AgentNames.SUPERVISOR, stripped[5:].strip()
    return AgentUUIDs.SUPERVISOR, AgentNames.SUPERVISOR, ""


async def create_inbound_task(
    instruction: str, assignee_id: str, assignee_name: str, feature: str | None = None
) -> str:
    """Persist an inbound Telegram task in archon_tasks and return its ID."""
    from src.server.services.shared_constants import TaskFeatureEnum

    resolved_feature = feature or (
        TaskFeatureEnum.SALES_FOLLOWUP.value if assignee_id == AgentUUIDs.MARKET_BOT else TaskFeatureEnum.GENERAL.value
    )

    def _insert() -> str:
        sb = get_supabase_client()
        repo = BaseRepository(sb)
        payload = {
            "project_id": get_default_project_id(sb),
            "title": f"{TELEGRAM_TASK_PREFIX} {instruction[:80]}",
            "description": instruction,
            "assignee": assignee_name,
            "assignee_id": assignee_id,
            "feature": resolved_feature,
            "status": "todo",
        }
        success, res = repo.execute_query(sb.table("archon_tasks").insert(payload), "Create Telegram inbound task")
        if success and res.get("data"):
            return str(res["data"][0]["id"])
        raise RuntimeError("Failed to create inbound Telegram task")

    return await asyncio.to_thread(_insert)


def dispatch_inbound_task(task_id: str, assignee_id: str) -> None:
    """Schedule background agent execution for an inbound Telegram task."""
    from src.server.services.agent_service import agent_service

    async def _run() -> None:
        try:
            await agent_service.run_agent_task(task_id=task_id, agent_id=assignee_id)
        except Exception as e:
            logger.error(f"TelegramBotGateway: Background execution failed for task {task_id}: {e}", exc_info=True)

    asyncio.create_task(_run())


async def handle_inbound_message(
    message: dict[str, Any],
    config: NotificationConfig,
    *,
    is_chat_allowed_fn: Callable[[str | int | None, NotificationConfig], bool],
    post_api_fn: PostApiFn,
    create_task_fn: Callable[[str, str, str], Awaitable[str]] = create_inbound_task,
    dispatch_task_fn: Callable[[str, str], None] = dispatch_inbound_task,
    approval_mgr: AgentApprovalManager | None = None,
) -> dict[str, Any]:
    """Process inbound `/status`, `/task`, or `@agent` text messages."""
    chat_id = message.get("chat", {}).get("id")
    if not is_chat_allowed_fn(chat_id, config):
        logger.warning(f"TelegramBotGateway: Blocked unauthorized message from chat_id={chat_id}")
        return {"status": "unauthorized"}

    text = str(message.get("text") or "").strip()
    if not text:
        return {"status": "ignored", "reason": "empty_text"}

    if text.startswith("/status"):
        mgr = approval_mgr or AgentApprovalManager()
        pending = await mgr.list_pending_approvals()
        reply = f"📊 Archon 狀態正常\n待審批項目：{len(pending)} 筆"
        send_res = await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply}, config)
        return {
            "status": "processed",
            "command": "status",
            "pending_count": len(pending),
            "reply_sent": bool(send_res.get("ok")),
        }

    assignee_id, assignee_name, task_body = parse_task_command(text)
    if not task_body:
        return {"status": "ignored", "reason": "not_a_command"}

    await react_to_message(post_api_fn, config, chat_id, message.get("message_id"), "👀")
    task_id = await create_task_fn(task_body, assignee_id, assignee_name)
    dispatch_task_fn(task_id, assignee_id)
    reply = f"📥 已建立並啟動工單 `{task_id[:8]}` 指派給 {assignee_name}：\n{task_body[:200]}"
    send_res = await post_api_fn("sendMessage", {"chat_id": str(chat_id), "text": reply}, config)
    return {
        "status": "processed",
        "command": "task",
        "task_id": task_id,
        "assignee_id": assignee_id,
        "dispatched": True,
        "reply_sent": bool(send_res.get("ok")),
    }


def _format_completion_body(raw_content: str) -> str:
    """Unwrap structured JSON agent output (e.g. deep research) into readable Markdown for Telegram HTML."""
    import json

    text = (raw_content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            data = json.loads(text)
            if isinstance(data, dict) and ("content" in data or "title" in data or "summary" in data):
                parts: list[str] = []
                if data.get("title"):
                    parts.append(f"### {str(data['title']).strip()}")
                if data.get("excerpt"):
                    parts.append(f"> {str(data['excerpt']).strip()}")
                body_val = data.get("content") or data.get("summary")
                if body_val:
                    parts.append(str(body_val).strip())
                refs = data.get("used_references")
                if isinstance(refs, list) and refs:
                    parts.append("參考來源：" + "、".join(str(r).strip() for r in refs[:5] if str(r).strip()))
                return "\n\n".join(parts)
        except (ValueError, TypeError):
            pass
    return raw_content


def _claim_completion_notification_slot(dedup_key: str, task_id: str, success: bool) -> bool:
    """Cross-instance dedup via Supabase archon_logs; fail-open on DB unavailability."""
    try:
        from src.server.repositories.base_repository import BaseRepository

        sb = get_supabase_client()
        repo = BaseRepository(sb)
        ok, res = repo.execute_query(
            sb.table("archon_logs")
            .select("id")
            .eq("source", "telegram-completion-dedup")
            .filter("details->>dedup_key", "eq", dedup_key)
            .limit(1),
            "Check cross-instance completion notification dedup",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        if isinstance(rows, list) and rows:
            return False
        repo.execute_query(
            sb.table("archon_logs").insert(
                {
                    "source": "telegram-completion-dedup",
                    "level": "INFO",
                    "message": f"Notified completion for {task_id[:8]}",
                    "details": {"dedup_key": dedup_key, "task_id": task_id, "success": success},
                }
            ),
            "Record cross-instance completion notification",
        )
    except Exception as exc:
        logger.warning(f"TelegramCommandHandlers: Cross-instance dedup check failed (continuing): {exc}")
    return True


async def send_task_completion_notification(
    task_id: str,
    task_title: str,
    content: str,
    *,
    success: bool,
    config: NotificationConfig,
    post_api_fn: PostApiFn,
) -> bool:
    """Push completion/failure summary back to Telegram for `[Telegram]` tasks."""
    if not task_title.startswith(TELEGRAM_TASK_PREFIX) or not config.telegram_chat_id:
        return False
    dedup_key = f"{task_id}:{int(success)}"
    if dedup_key in _NOTIFIED_COMPLETION_KEYS:
        logger.debug(f"TelegramCommandHandlers: Skipping duplicate completion notification for {task_id}")
        return True
    _NOTIFIED_COMPLETION_KEYS.append(dedup_key)
    if not await asyncio.to_thread(_claim_completion_notification_slot, dedup_key, task_id, success):
        logger.info(f"TelegramCommandHandlers: Skipping cross-instance duplicate notification for {task_id}")
        return True

    from src.server.services.guardrail_service import GuardrailService

    from .telegram_formatting import markdown_report_to_telegram_html
    from .telegram_service import telegram_service

    icon = "✅" if success else "❌"
    status_label = "已完成" if success else "執行失敗"
    clean_title = task_title.replace(TELEGRAM_TASK_PREFIX, "", 1).strip()
    formatted_body = _format_completion_body(content)
    red_flags = GuardrailService.find_red_flags(formatted_body, config.blog_forbidden_terms)
    flag_banner = f"\n🚩 紅旗檢出：{', '.join(red_flags)}" if red_flags else ""
    score_banner = ""
    if success:
        from src.server.schemas.blog_quality_settings import BlogQualityConfig
        from src.server.services.settings_service import load_settings_model

        try:
            blog_cfg = load_settings_model(BlogQualityConfig, get_supabase_client())
        except Exception:
            blog_cfg = BlogQualityConfig()
        score, score_reasons = GuardrailService.score_b2b_article(clean_title, formatted_body, config=blog_cfg)
        if score < blog_cfg.blog_min_send_score:
            reason_preview = "；".join(score_reasons[:2]) if score_reasons else "未達品質標準"
            score_banner = f"\n⚠️ 品質評分 {score}/100（未達 {blog_cfg.blog_min_send_score} 分門檻，建議補強後再對外使用）：{reason_preview}"
    markdown_msg = f"{icon} **工單 `{task_id[:8]}` {status_label}**\n主題：{clean_title[:100]}{flag_banner}{score_banner}\n\n{formatted_body}"
    html_chunks = telegram_service.split_message_chunks(markdown_report_to_telegram_html(markdown_msg))
    overall_ok = True
    for chunk in html_chunks:
        res = await post_api_fn(
            "sendMessage",
            {"chat_id": str(config.telegram_chat_id), "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True},
            config,
        )
        if not res.get("ok"):
            overall_ok = False
    return overall_ok


async def poll_missed_updates_flow(
    config: NotificationConfig,
    *,
    last_update_setting_key: str,
    post_api_fn: PostApiFn,
    handle_update_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
) -> int:
    """HF Space wake-up recovery: polls missed updates with persisted offset to prevent replays."""
    if not config.telegram_token:
        return 0

    from src.server.services.settings_service import SettingsService

    def _get_last_offset() -> int:
        try:
            raw = SettingsService(get_supabase_client()).get_setting(last_update_setting_key)
            return int(raw) + 1 if raw else 0
        except Exception:
            return 0

    def _save_last_update_id(max_id: int) -> None:
        try:
            SettingsService(get_supabase_client()).set_setting(last_update_setting_key, str(max_id))
        except Exception as e:
            logger.warning(f"TelegramCommandHandlers: Failed to persist {last_update_setting_key}: {e}")

    offset = await asyncio.to_thread(_get_last_offset)
    payload: dict[str, Any] = {"timeout": 1, "limit": 20}
    if offset > 0:
        payload["offset"] = offset
    res = await post_api_fn("getUpdates", payload, config)
    updates = res.get("result")
    if not isinstance(updates, list):
        return 0

    processed, max_seen = 0, 0
    for upd in updates:
        if isinstance(upd, dict):
            uid = upd.get("update_id")
            if isinstance(uid, int) and uid > max_seen:
                max_seen = uid
            await handle_update_fn(upd)
            processed += 1
    if max_seen > 0:
        await asyncio.to_thread(_save_last_update_id, max_seen)
    return processed
