from typing import Any

from supabase import Client

from ..config.logfire_config import (
    build_safe_exc_info,
    extract_safe_error_meta,
    get_logger,
    summarize_log_id,
)
from ..services.client_manager import create_supabase_auth_client, get_supabase_client

logger = get_logger(__name__)


class BaseRepository:
    def __init__(self, supabase_client: Client | None = None):
        self.supabase_client = supabase_client or get_supabase_client()
        self._token: str | None = None
        self._has_isolated_user_client = False

    def set_user_context(self, token: str) -> "BaseRepository":
        """
        注入使用者的 JWT Token，確保後續查詢能觸發資料庫層的 RLS。
        首次切換身分一律改用獨立不快取 Client，避免污染共用或外部傳入的 service_role Client。
        """
        if token:
            self._token = token
            if not getattr(self, "_has_isolated_user_client", False):
                self.supabase_client = create_supabase_auth_client()
                self._has_isolated_user_client = True
            # 物理加固：更新獨立 Supabase Client 的 Authorization 標頭
            self.supabase_client.postgrest.auth(token)
        return self


    async def execute_query_async(
        self, query_func: Any, error_context: str = "Query failed", require_data: bool = False, max_retries: int = 1
    ) -> tuple[bool, Any]:
        """
        非同步版本的 execute_query，使用 asyncio.to_thread 防止阻塞 Event Loop。
        """
        import asyncio
        return await asyncio.to_thread(self.execute_query, query_func, error_context, require_data, max_retries)

    def execute_query(
        self, query_func: Any, error_context: str = "Query failed", require_data: bool = False, max_retries: int = 1
    ) -> tuple[bool, dict[str, Any]]:
        """
        封裝 Supabase 查詢，提供標準化的錯誤處理與資料驗證機制。包含對 ConnectionTerminated 的自動重試 (自癒)。
        支援直接傳入 query builder 或是 closure。

        Args:
            query_obj_or_func: Supabase 查詢物件 (e.g. table("x").select("*")) 或一個無參數 closure。
            error_context: 錯誤紀錄時的上下文描述 (供前端介面與後端 Log 辨識)
            require_data: 如果此為 True，必定要求 response.data 不為空，否則視為 False
            max_retries: 遇到錯誤時的最多重試次數

        Returns:
            Tuple[bool, dict]: (成功與否, {"data": list/dict} 或 {"error": str})
        """
        import time

        last_exception = None
        for attempt in range(max_retries + 1):
            try:
                # Support both functions (legacy) and objects (new DRY)
                response = query_func.execute() if hasattr(query_func, "execute") else query_func()

                # Check for explicit failure markers like status=False from the response object
                if hasattr(response, "status") and response.status is False:
                    return False, {"error": f"{error_context}"}

                if require_data and not response.data:
                    return False, {"error": f"{error_context}"}

                # Include count metadata if available in the response
                result = {"data": response.data}
                if hasattr(response, "count") and response.count is not None:
                    result["count"] = response.count

                return True, result
            except Exception as e:
                last_exception = e
                # Only retry on connection terminated or similar network/server errors
                error_str = str(e)
                if attempt < max_retries and ("ConnectionTerminated" in error_str or "RemoteProtocolError" in error_str or "ReadTimeout" in error_str):
                    logger.warning(f"⚠️ {error_context}: Connection dropped (attempt {attempt + 1}). Retrying...")
                    time.sleep(0.5)
                    continue
                break

        if last_exception is not None:
            error_type, error_code = extract_safe_error_meta(last_exception)
            logger.error(
                "Repository query failed: context=%s error_type=%s error_code=%s",
                summarize_log_id(error_context),
                error_type,
                error_code,
                exc_info=build_safe_exc_info(
                    last_exception,
                    summary=f"operation=execute_query error_type={error_type} error_code={error_code}",
                ),
            )
        return False, {"error": f"{error_context}: {str(last_exception)}"}
