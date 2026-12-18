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
