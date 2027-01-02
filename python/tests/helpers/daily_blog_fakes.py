"""Shared relational test double for blog_daily_candidate_receipts & legacy blog_posts tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock


class UniqueViolationError(Exception):
    """Simulates PostgreSQL 23505 unique_violation on PRIMARY KEY (task_id, candidate_key)."""

    def __init__(self, message: str = "duplicate key value violates unique constraint") -> None:
        super().__init__(message)
        self.code = "23505"


class _ReceiptTableQuery:
    def __init__(self, store: InMemoryDailyReceiptStore, op: str, payload: dict[str, Any] | None = None) -> None:
        self._store = store
        self._op = op
        self._payload = payload or {}
        self._filters: dict[str, Any] = {}
        self._is_filters: dict[str, str] = {}
        self._in_filters: dict[str, list[Any]] = {}
        self._limit: int | None = None
        self._order_by: str | None = None

    def eq(self, col: str, val: Any) -> _ReceiptTableQuery:
        self._filters[col] = val
        return self

    def is_(self, col: str, val: str) -> _ReceiptTableQuery:
        self._is_filters[col] = str(val).lower()
        return self

    def in_(self, col: str, vals: list[Any]) -> _ReceiptTableQuery:
        self._in_filters[col] = list(vals)
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        if not all(row.get(k) == v for k, v in self._filters.items()):
            return False
        for k, v in self._is_filters.items():
            if v == "null" and row.get(k) is not None:
                return False
            if v == "not.null" and row.get(k) is None:
                return False
        return all(row.get(k) in vals for k, vals in self._in_filters.items())

    def limit(self, n: int) -> _ReceiptTableQuery:
        self._limit = n
        return self

    def order(self, col: str, desc: bool = False) -> _ReceiptTableQuery:
        self._order_by = col
        return self

    def execute(self) -> SimpleNamespace:
        if self._op == "insert":
            if self._store.fail_on_claim is not None:
                raise self._store.fail_on_claim
            key = (str(self._payload["task_id"]), str(self._payload["candidate_key"]))
            if key in self._store.receipts:
                raise UniqueViolationError(f"duplicate key ({key[0]}, {key[1]})")
            row = {
                "blog_post_id": None,
                "ai_score": None,
                "reasons": [],
                "skip_reason": None,
                "usage_summary": None,
                "draft_checkpoint": None,
                "checkpoint_stage": None,
                "recovery_lock_owner": None,
                "recovery_claimed_at": None,
                **self._payload,
            }
            self._store.receipts[key] = row
            return SimpleNamespace(data=[dict(row)])

        if self._op == "update":
            if self._store.fail_on_update is not None:
                raise self._store.fail_on_update
            updated: list[dict[str, Any]] = []
            for row in self._store.receipts.values():
                if self._matches(row):
                    row.update(self._payload)
                    updated.append(dict(row))
            return SimpleNamespace(data=updated)

        if self._store.fail_on_read is not None:
            raise self._store.fail_on_read
        matched = [dict(row) for row in self._store.receipts.values() if self._matches(row)]
        if self._order_by:
            matched.sort(key=lambda r: r.get(self._order_by) if r.get(self._order_by) is not None else 0)
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=matched)


class _ReceiptTableProxy:
    def __init__(self, store: InMemoryDailyReceiptStore) -> None:
        self._store = store

    def insert(self, payload: dict[str, Any]) -> _ReceiptTableQuery:
        return _ReceiptTableQuery(self._store, "insert", payload)

    def select(self, *_args: Any, **_kwargs: Any) -> _ReceiptTableQuery:
        return _ReceiptTableQuery(self._store, "select")

    def update(self, payload: dict[str, Any]) -> _ReceiptTableQuery:
        return _ReceiptTableQuery(self._store, "update", payload)


class _LegacyBlogSelectQuery:
    def __init__(self, store: InMemoryDailyReceiptStore) -> None:
        self._store = store
        self._eq_filters: dict[str, Any] = {}
        self._neq_filters: dict[str, Any] = {}
        self._in_filters: dict[str, list[Any]] = {}
        self._limit: int | None = None

    def eq(self, col: str, val: Any) -> _LegacyBlogSelectQuery:
        self._eq_filters[col] = val
        return self

    def neq(self, col: str, val: Any) -> _LegacyBlogSelectQuery:
        self._neq_filters[col] = val
        return self

    def in_(self, col: str, vals: list[Any]) -> _LegacyBlogSelectQuery:
        self._in_filters[col] = list(vals)
        return self

    def gte(self, _col: str, _val: Any) -> _LegacyBlogSelectQuery:
        return self

    def limit(self, n: int) -> _LegacyBlogSelectQuery:
        self._limit = n
        return self

    def execute(self) -> SimpleNamespace:
        rows: list[dict[str, Any]] = []
        for post in self._store.blog_posts:
            ok = True
            for k, v in self._eq_filters.items():
                if k == "generation_metadata->>task_id":
                    meta = post.get("generation_metadata") if isinstance(post.get("generation_metadata"), dict) else {}
                    if str(meta.get("task_id") or "") != str(v):
                        ok = False
                elif post.get(k) != v:
                    ok = False
            for k, v in self._neq_filters.items():
                if post.get(k) == v:
                    ok = False
            for k, vals in self._in_filters.items():
                if post.get(k) not in vals:
                    ok = False
            if ok:
                rows.append(dict(post))
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=rows)


class _TokenUsageSelectQuery:
    def __init__(self, store: InMemoryDailyReceiptStore) -> None:
        self._store = store
        self._filters: dict[str, Any] = {}

    def eq(self, col: str, val: Any) -> _TokenUsageSelectQuery:
        self._filters[col] = val
        return self

    def order(self, _col: str, desc: bool = False) -> _TokenUsageSelectQuery:
        return self

    def execute(self) -> SimpleNamespace:
        rows = [dict(r) for r in self._store.token_usage if all(r.get(k) == v for k, v in self._filters.items())]
        return SimpleNamespace(data=rows)


class _TokenUsageTableProxy:
    def __init__(self, store: InMemoryDailyReceiptStore) -> None:
        self._store = store

    def select(self, *_args: Any, **_kwargs: Any) -> _TokenUsageSelectQuery:
        return _TokenUsageSelectQuery(self._store)

    def insert(self, payload: dict[str, Any]) -> MagicMock:
        row = dict(payload)
        self._store.token_usage.append(row)
        q = MagicMock()
        q.execute.return_value = SimpleNamespace(data=[row])
        return q


class InMemoryDailyReceiptStore:
    """In-memory store enforcing PK (task_id, candidate_key) uniqueness and tracking blog_posts & token_usage."""

    def __init__(
        self,
        *,
        legacy_posts: list[dict[str, Any]] | None = None,
        token_usage: list[dict[str, Any]] | None = None,
        fail_on_claim: Exception | None = None,
        fail_on_update: Exception | None = None,
        fail_on_read: Exception | None = None,
    ) -> None:
        self.receipts: dict[tuple[str, str], dict[str, Any]] = {}
        self.blog_posts: list[dict[str, Any]] = [dict(p) for p in (legacy_posts or [])]
        self.token_usage: list[dict[str, Any]] = [dict(u) for u in (token_usage or [])]
        self.fail_on_claim = fail_on_claim
        self.fail_on_update = fail_on_update
        self.fail_on_read = fail_on_read


def make_daily_blog_supabase(
    *,
    legacy_posts: list[dict[str, Any]] | None = None,
    store: InMemoryDailyReceiptStore | None = None,
    fail_on_claim: Exception | None = None,
    fail_on_update: Exception | None = None,
    record_inserted_posts: bool = False,
) -> MagicMock:
    """Build a table-routing Supabase mock with real PK receipt semantics and inspectable blog_posts table."""
    st = store or InMemoryDailyReceiptStore(
        legacy_posts=legacy_posts, fail_on_claim=fail_on_claim, fail_on_update=fail_on_update
    )
    blog_table = MagicMock()
    blog_table.select.side_effect = lambda *_a, **_kw: _LegacyBlogSelectQuery(st)

    def _blog_insert(payload: dict[str, Any]) -> MagicMock:
        row = dict(payload)
        row.setdefault("id", f"post-{len(st.blog_posts) + 1}")
        if record_inserted_posts:
            st.blog_posts.append(row)
        q = MagicMock()
        q.execute.return_value = SimpleNamespace(data=[row])
        return q

    blog_table.insert.side_effect = _blog_insert
    settings_table = MagicMock()
    settings_table.select.return_value.execute.return_value = SimpleNamespace(data=[])
    fallback_table = MagicMock()
    fallback_table.select.return_value.execute.return_value = SimpleNamespace(data=[])

    sb = MagicMock()
    sb.receipt_store = st
    sb.blog_table = blog_table
    sb.table.return_value = blog_table

    def _route(name: str) -> Any:
        if name == "blog_daily_candidate_receipts":
            return _ReceiptTableProxy(st)
        if name == "blog_posts":
            return blog_table
        if name == "token_usage":
            return _TokenUsageTableProxy(st)
        if name == "archon_settings":
            return settings_table
        return fallback_table

    sb.table.side_effect = _route
    return sb
