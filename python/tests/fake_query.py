"""Chainable stand-in for the Supabase query builder used by unit tests."""

from __future__ import annotations


class QueryChain:
    def __init__(self, table_name: str, ops: tuple[tuple[str, object], ...] = ()) -> None:
        self.table_name = table_name
        self.ops = ops

    def _next(self, op: str, payload: object) -> QueryChain:
        return QueryChain(self.table_name, self.ops + ((op, payload),))

    def select(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("select", (args, kwargs))

    def eq(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("eq", (args, kwargs))

    def neq(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("neq", (args, kwargs))

    def gt(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("gt", (args, kwargs))

    def gte(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("gte", (args, kwargs))

    def lt(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("lt", (args, kwargs))

    def lte(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("lte", (args, kwargs))

    def or_(self, filters: str) -> QueryChain:
        return self._next("or", filters)

    def order(self, column: str, **kwargs: object) -> QueryChain:
        return self._next("order", (column, kwargs))

    def range(self, start: int, end: int) -> QueryChain:
        return self._next("range", (start, end))

    def limit(self, count: int) -> QueryChain:
        return self._next("limit", count)

    def ilike(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("ilike", (args, kwargs))

    def in_(self, *args: object, **kwargs: object) -> QueryChain:
        return self._next("in", (args, kwargs))

    def insert(self, data: object) -> QueryChain:
        return self._next("insert", data)

    def update(self, data: object) -> QueryChain:
        return self._next("update", data)

    def delete(self) -> QueryChain:
        return self._next("delete", None)


class FakeSupabase:
    def table(self, name: str) -> QueryChain:
        return QueryChain(name)

    def rpc(self, name: str, params: object) -> QueryChain:
        return QueryChain(f"rpc:{name}", (("rpc", params),))


class ScriptedQuery:
    """Pop scripted ``execute_query`` results keyed by table name."""

    def __init__(self, responses: dict[str, list[tuple[bool, object]]]) -> None:
        self.responses = {key: list(value) for key, value in responses.items()}
        self.calls: list[QueryChain] = []

    def __call__(
        self,
        query: QueryChain | None = None,
        error_context: str = "",
        require_data: bool = False,
        max_retries: int = 1,
        query_func: QueryChain | None = None,
    ) -> tuple[bool, object]:
        target = query if query is not None else query_func
        if not isinstance(target, QueryChain):
            raise AssertionError("execute_query expected a query chain")
        self.calls.append(target)
        queue = self.responses.get(target.table_name)
        if not queue:
            raise AssertionError(f"unexpected table {target.table_name} ({error_context})")
        if len(queue) > 1:
            return queue.pop(0)
        return queue[0]
