"""Single domain state machine for blog_posts lifecycle transitions (Phase 7.1 Wave 1)."""

from datetime import UTC, datetime
from typing import Any

from ...repositories.base_repository import BaseRepository
from ...schemas.blog_quality_settings import BlogQualityConfig
from ..guardrail_service import GuardrailService
from ..settings_service import load_settings_model
from ..shared_constants import BlogStatusEnum

_VALID_BLOG_STATUSES: frozenset[str] = frozenset(item.value for item in BlogStatusEnum)


class BlogLifecycleService(BaseRepository):
    """Sole authorized state-transition writer for public.blog_posts."""

    def __init__(self, supabase_client: Any) -> None:
        super().__init__(supabase_client)

    @staticmethod
    def validate_status(status: str) -> str:
        """Validate a blog status against BlogStatusEnum SSOT (fail-fast on unknown values)."""
        normalized = str(status or "").strip().lower()
        if normalized not in _VALID_BLOG_STATUSES:
            raise ValueError(f"Invalid blog_posts status '{status}'. Allowed: {sorted(_VALID_BLOG_STATUSES)}")
        return normalized

    def load_quality_config(self) -> BlogQualityConfig:
        """Load live BlogQualityConfig from archon_settings SSOT."""
        return load_settings_model(BlogQualityConfig, self.supabase_client)

    def resolve_status_for_score(
        self,
        score: int,
        *,
        low_status: BlogStatusEnum | str = BlogStatusEnum.DRAFT,
    ) -> str:
        """Resolve draft/changes_requested vs review based on live blog_min_send_score."""
        low_val = self.validate_status(str(low_status))
        cfg = self.load_quality_config()
        return low_val if score < cfg.blog_min_send_score else BlogStatusEnum.REVIEW.value

    def evaluate_publish_gate(
        self,
        *,
        title: str,
        content: str,
        image_url: str | None,
        fallback_score: int = 0,
    ) -> tuple[bool, int, list[str], int]:
        """Evaluate whether a blog post passes the live quality gate and cover-image check."""
        cfg = self.load_quality_config()
        has_cover = bool(str(image_url or "").strip())
        if content.strip():
            score, reasons = GuardrailService.score_b2b_article(title, content, config=cfg)
        else:
            score = int(fallback_score or 0)
            reasons = ["缺少文章正文內容"]
        if not has_cover:
            reasons = [*reasons, "缺少封面圖 image_url"]
        passed = score >= cfg.blog_min_send_score and has_cover
        return passed, score, reasons, cfg.blog_min_send_score

    def _prepare_update_payload(self, fields: dict[str, Any]) -> dict[str, Any]:
        """Sanitize and enforce invariants on blog_posts update payloads."""
        if "publish_at" in fields:
            raise ValueError("Deprecated column 'publish_at' is forbidden on blog_posts; use 'publish_date'.")
        payload = dict(fields)
        if "status" in payload and payload["status"] is not None:
            payload["status"] = self.validate_status(str(payload["status"]))
            if payload["status"] == BlogStatusEnum.PUBLISHED.value and not payload.get("publish_date"):
                payload["publish_date"] = datetime.now(UTC).isoformat()
        return payload

    def update_post_fields(
        self,
        post_id: str,
        fields: dict[str, Any],
        *,
        context: str = "Update blog post",
    ) -> tuple[bool, dict[str, Any]]:
        """Synchronously update blog_posts fields with status & publish_date invariants."""
        payload = self._prepare_update_payload(fields)
        return self.execute_query(
            self.supabase_client.table("blog_posts").update(payload).eq("id", post_id),  # 合法
            context,
        )

    async def update_post_fields_async(
        self,
        post_id: str,
        fields: dict[str, Any],
        *,
        context: str = "Update blog post",
    ) -> tuple[bool, dict[str, Any]]:
        """Asynchronously update blog_posts fields with status & publish_date invariants."""
        payload = self._prepare_update_payload(fields)
        return await self.execute_query_async(
            self.supabase_client.table("blog_posts").update(payload).eq("id", post_id),  # 合法
            context,
        )

    def submit_for_review(self, post_id: str, *, score: int) -> tuple[bool, str, dict[str, Any]]:
        """Transition a blog post to review or changes_requested using live SSOT threshold."""
        target_status = self.resolve_status_for_score(score, low_status=BlogStatusEnum.CHANGES_REQUESTED)
        ok, res = self.update_post_fields(
            post_id,
            {"status": target_status, "ai_score": score},
            context="Update post status",
        )
        return ok, target_status, res

    def approve_and_publish(
        self,
        post_id: str,
        *,
        notes: str | None = None,
        score: int | None = None,
        publish_date: str | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Approve and publish a blog post with SSOT publish_date."""
        payload: dict[str, Any] = {
            "status": BlogStatusEnum.PUBLISHED.value,
            "publish_date": publish_date or datetime.now(UTC).isoformat(),
        }
        if notes is not None:
            payload["review_notes"] = notes
        if score is not None:
            payload["ai_score"] = score
        return self.update_post_fields(post_id, payload, context=f"Publish blog post {post_id}")

    def request_changes(self, post_id: str, *, notes: str | None = None) -> tuple[bool, dict[str, Any]]:
        """Transition a blog post to changes_requested with reviewer feedback."""
        payload: dict[str, Any] = {"status": BlogStatusEnum.CHANGES_REQUESTED.value, "review_notes": notes}
        return self.update_post_fields(post_id, payload, context=f"Request changes on blog post {post_id}")

    def apply_revision_result(self, post_id: str, *, payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        """Persist an automated rewrite result via the lifecycle state machine."""
        return self.update_post_fields(post_id, payload, context=f"Update revised blog post {post_id}")

    def archive_post(self, post_id: str, *, notes: str | None = None) -> tuple[bool, dict[str, Any]]:
        """Archive a blog post so it is excluded from public /blog and active pipelines."""
        payload: dict[str, Any] = {"status": BlogStatusEnum.ARCHIVED.value}
        if notes is not None:
            payload["review_notes"] = notes
        return self.update_post_fields(post_id, payload, context=f"Archive blog post {post_id}")

    def record_telegram_card(self, post_id: str, *, chat_id: str | int, message_id: int | str) -> bool:
        """Persist Telegram approval card coordinates in existing generation_metadata JSONB."""
        ok, res = self.execute_query(
            self.supabase_client.table("blog_posts").select("generation_metadata").eq("id", post_id).limit(1),  # 合法
            f"Read blog metadata for Telegram card {post_id}",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        raw_meta = rows[0].get("generation_metadata") if rows and isinstance(rows[0], dict) else {}
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        meta["telegram_card"] = {"chat_id": str(chat_id), "message_id": int(message_id)}
        upd_ok, _ = self.update_post_fields(post_id, {"generation_metadata": meta}, context="Record Telegram approval card")
        return upd_ok

    def get_telegram_card(self, post_id: str) -> tuple[str, int] | None:
        """Return persisted (chat_id, message_id) for a blog post's Telegram approval card, if any."""
        ok, res = self.execute_query(
            self.supabase_client.table("blog_posts").select("generation_metadata").eq("id", post_id).limit(1),  # 合法
            f"Fetch blog Telegram card {post_id}",
        )
        rows = res.get("data", []) if ok and isinstance(res, dict) else []
        raw_meta = rows[0].get("generation_metadata") if rows and isinstance(rows[0], dict) else {}
        card = raw_meta.get("telegram_card") if isinstance(raw_meta, dict) else None
        if isinstance(card, dict) and card.get("chat_id") and card.get("message_id"):
            return str(card["chat_id"]), int(card["message_id"])
        return None


async def record_telegram_card_safe(post_id: str, chat_id: str | int, message_id: int | str) -> bool:
    """Fail-open async helper to persist Telegram approval card coordinates."""
    try:
        import asyncio

        from ..client_manager import get_supabase_client

        sb = await asyncio.to_thread(get_supabase_client)
        return await asyncio.to_thread(
            BlogLifecycleService(sb).record_telegram_card, post_id, chat_id=chat_id, message_id=message_id
        )
    except Exception:
        return False


async def sync_blog_approval_to_telegram(post_id: str, action: str, notes: str | None = None) -> bool:
    """Clear stale Telegram inline buttons after a Web /approvals decision (fail-open)."""
    try:
        import asyncio

        from ..client_manager import get_supabase_client
        from ..system.telegram_bot_gateway import telegram_bot_gateway

        sb = await asyncio.to_thread(get_supabase_client)
        coords = await asyncio.to_thread(BlogLifecycleService(sb).get_telegram_card, post_id)
        if not coords:
            return False
        chat_id, message_id = coords
        cfg = await telegram_bot_gateway.get_config()
        await telegram_bot_gateway._post_telegram_api(
            "editMessageReplyMarkup",
            {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
            cfg,
        )
        badge = "✅ 已於 Web 核准發布" if action == "approve" else f"🔄 已於 Web 退回修改：{notes or '待修訂'}"
        await telegram_bot_gateway._post_telegram_api(
            "sendMessage",
            {"chat_id": chat_id, "text": f"{badge}（Post {post_id[:8]}）", "reply_to_message_id": message_id},
            cfg,
        )
        return True
    except Exception:
        return False


async def generate_branded_cover_url(
    supabase_client: Any,
    title: str,
    excerpt: str,
    *,
    fallback_url: str,
) -> str:
    """Render a branded Editorial cover PNG via briefing_renderer and upload to Supabase Storage."""
    if not supabase_client:
        return fallback_url
    try:
        import asyncio
        import hashlib

        from ...schemas.settings import NotificationConfig
        from ..system.briefing_renderer import BriefingDeckPayload, BriefingTheme, render_briefing_assets

        digest = hashlib.sha256(f"{title}:{excerpt}".encode()).hexdigest()[:12]
        object_path = f"blog_covers/cover_{digest}.png"
        payload: BriefingDeckPayload = {
            "masthead_left": "ARCHON ADVISORY",
            "masthead_right": "INDUSTRY BRIEF",
            "kicker": "台灣企業 AI 落地與流程自動化",
            "headline": title[:64],
            "subtitle": excerpt[:120] or "台灣企業 AI 落地與流程自動化實戰觀察",
            "columns": [{"index_label": "01", "title": "核心洞察", "body": excerpt[:180] or title}],
            "footer_left": "Archon Advisory",
            "footer_right": "B2B Research",
        }
        png_bytes, _ = await render_briefing_assets(payload, BriefingTheme.EDITORIAL)
        if not png_bytes:
            return fallback_url
        from ..settings_service import load_settings_model

        bucket = load_settings_model(NotificationConfig, supabase_client).blog_assets_bucket
        await asyncio.to_thread(
            lambda: supabase_client.storage.from_(bucket).upload(
                object_path, png_bytes, {"content-type": "image/png", "upsert": "true"}
            )
        )
        public_url = await asyncio.to_thread(lambda: supabase_client.storage.from_(bucket).get_public_url(object_path))
        if isinstance(public_url, str) and public_url.startswith("http"):
            return public_url
        if isinstance(public_url, dict):
            url_val = str(public_url.get("publicUrl") or public_url.get("public_url") or "")
            if url_val.startswith("http"):
                return url_val
        return fallback_url
    except Exception:
        return fallback_url


def schedule_verified_case_archive(
    supabase_client: Any,
    post_id: str,
    post_data: dict[str, Any] | None = None,
    *,
    score: int | None = None,
    human_approved: bool = False,
) -> bool:
    """DRY SSOT helper: schedule RAG verified_case_study archival; human approvals override auto threshold."""
    try:
        import asyncio

        from ...schemas.settings import RagConfig
        from ..librarian_service import LibrarianService
        from ..settings_service import load_settings_model

        data = post_data if isinstance(post_data, dict) else {}
        if not human_approved:
            rag_cfg = load_settings_model(RagConfig, supabase_client)
            effective_score = score if score is not None else data.get("ai_score")
            if effective_score is not None and int(effective_score) < rag_cfg.knowledge_auto_archive_min_score:
                return False
        asyncio.create_task(
            LibrarianService(supabase_client).archive_verified_case_study(
                post_id=post_id,
                title=str(data.get("title") or "Untitled"),
                content=str(data.get("content") or ""),
                excerpt=str(data.get("excerpt") or ""),
            )
        )
        return True
    except Exception:
        return False
