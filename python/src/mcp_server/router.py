import asyncio
import json
import logging
import os
from datetime import datetime
from typing import Any

import aiofiles
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .core import (
    GLOBAL_TOOL_REGISTRY,
    MCP_TOOLS_CACHE_PATH,
    format_tools_as_openai,
    populate_tool_registry,
)

logger = logging.getLogger(__name__)
_BACKGROUND_TELEMETRY_TASKS: set[asyncio.Task[None]] = set()


async def _record_mcp_tool_telemetry(tool_name: str, agent_type: str) -> None:
    """Persist lightweight MCP tool invocation telemetry to archon_logs without blocking RPC."""
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.services.client_manager import get_supabase_client

        def _insert_sync() -> None:
            sb = get_supabase_client()
            repo = BaseRepository(sb)
            repo.execute_query(
                sb.table("archon_logs").insert(
                    {
                        "source": "mcp_tool_call",
                        "level": "INFO",
                        "message": f"MCP tool called: {tool_name} (agent={agent_type})",
                        "details": {"tool_name": tool_name, "agent_type": agent_type},
                    }
                ),
                "Record MCP tool call telemetry",
            )

        await asyncio.to_thread(_insert_sync)
    except Exception as exc:
        logger.debug("MCP telemetry write skipped for %s: %s", tool_name, exc)


async def _get_restricted_tools(agent_type: str) -> Any:
    """Fetch restricted MCP tool names for the given agent type via RBACService."""
    from src.server.services.rbac_service import RBACService

    rbac = RBACService()
    return await rbac.get_restricted_mcp_tools(agent_type)


def register_custom_routes(mcp: FastMCP) -> None:
    """Register custom HTTP routes and discovery tools on the FastMCP instance."""

    # Discovery endpoint for Agents (Phase 4.6.19)
    @mcp.tool()
    async def list_tools() -> str:
        """Dynamically list all registered MCP tools using official FastMCP API."""
        try:
            tools = await mcp.list_tools()
            formatted_tools = format_tools_as_openai(tools)

            return json.dumps(
                {
                    "success": True,
                    "tools": formatted_tools,
                    "count": len(formatted_tools),
                    "timestamp": datetime.now().isoformat(),
                },
                indent=2,
            )
        except Exception as e:
            logger.error(f"Failed to list tools: {e}")
            return json.dumps({"success": False, "error": str(e)}, indent=2)

    # Direct RPC Bridge for Agents (Phase 4.6.19)
    @mcp.custom_route("/rpc", methods=["POST"])
    async def mcp_rpc_handler(request: Request) -> Response:
        """Handle standard JSON-RPC requests via POST."""
        try:
            body = await request.json()
            method_name = body.get("method")
            params = body.get("params", {})

            # 1. Discovery handling (Fast path using Worker-local Registry)
            if method_name == "list_tools":
                agent_type = request.headers.get("X-Agent-Type", "anonymous")
                tools_to_return = []

                # FAIL-SAFE A: Try disk cache first
                if os.path.exists(MCP_TOOLS_CACHE_PATH):
                    try:
                        async with aiofiles.open(MCP_TOOLS_CACHE_PATH) as f:
                            cached = json.loads(await f.read())
                            if cached:
                                tools_to_return = cached
                                logger.info(
                                    f"✅ [PID {os.getpid()}] Discovery: Serving {len(cached)} tools from disk cache for {agent_type}"
                                )
                    except Exception:
                        pass

                # FAIL-SAFE B: If registry is empty, try live fetch
                if not tools_to_return:
                    if not GLOBAL_TOOL_REGISTRY:
                        logger.warning(f"⚠️ [PID {os.getpid()}] Registry empty, triggering fail-safe live fetch")
                        tools_to_return = populate_tool_registry(mcp)
                    else:
                        tools_to_return = GLOBAL_TOOL_REGISTRY

                # Apply RBAC Filtering (Dynamic Tool Exposing) via RBACService
                restricted_tools = await _get_restricted_tools(agent_type)

                if restricted_tools:
                    filtered_tools = []
                    for t in tools_to_return:
                        if isinstance(t, dict):
                            func = t.get("function")
                            if isinstance(func, dict) and func.get("name") not in restricted_tools:
                                filtered_tools.append(t)
                    tools_to_return = filtered_tools
                    logger.info(
                        f"🔒 [PID {os.getpid()}] RBAC applied for {agent_type}. Returning {len(tools_to_return)} tools."
                    )

                return JSONResponse({"jsonrpc": "2.0", "result": tools_to_return, "id": body.get("id")})

            # 2. Tool execution via official API
            logger.info(f"RPC Call: [PID {os.getpid()}] Executing tool '{method_name}' via official call_tool API")

            # Apply RBAC Enforcement on Execution via RBACService
            agent_type = request.headers.get("X-Agent-Type", "anonymous")
            restricted_tools = await _get_restricted_tools(agent_type)

            if method_name in restricted_tools:
                logger.warning(f"🚫 [PID {os.getpid()}] RBAC Violation: {agent_type} attempted to call {method_name}")
                return JSONResponse(
                    {
                        "error": {
                            "code": -32003,
                            "message": f"RBAC Violation: Tool '{method_name}' is restricted for agent '{agent_type}'",
                        }
                    },
                    status_code=403,
                )

            try:
                raw_result = await mcp.call_tool(method_name, params)
            except Exception as tool_err:
                return JSONResponse(
                    {"error": {"code": -32603, "message": f"Tool execution failed: {str(tool_err)}"}}, status_code=500
                )

            telemetry_task = asyncio.create_task(_record_mcp_tool_telemetry(method_name, agent_type))
            _BACKGROUND_TELEMETRY_TASKS.add(telemetry_task)
            telemetry_task.add_done_callback(_BACKGROUND_TELEMETRY_TASKS.discard)

            # 3. Physical Serialization & Unwrapping
            processed_result: Any = []
            if isinstance(raw_result, list):
                for item in raw_result:
                    if hasattr(item, "model_dump"):
                        dump = item.model_dump()
                        processed_result.append(dump.get("text", "") if dump.get("type") == "text" else dump)
                    else:
                        processed_result.append(str(item))
            else:
                processed_result = str(raw_result)

            return JSONResponse({"jsonrpc": "2.0", "result": processed_result, "id": body.get("id")})
        except Exception as e:
            logger.error(f"RPC Bridge Failed: {e}", exc_info=True)
            return JSONResponse({"error": {"code": -32603, "message": str(e)}}, status_code=500)

    # Custom route for session tracking
    @mcp.custom_route("/sessions", methods=["GET"])
    async def get_sessions(request: Request) -> Response:
        """Get active session count from FastMCP internal state."""
        active_sessions = 0
        try:
            if hasattr(mcp, "session_manager"):
                if hasattr(mcp.session_manager, "_server_instances"):
                    active_sessions = len(mcp.session_manager._server_instances)
        except Exception as e:
            logger.error(f"Failed to get active sessions: {e}")

        return JSONResponse({"active_sessions": active_sessions})

    # Custom route for health check (Phase 5.2.0 Task 5.2.0.10)
    @mcp.custom_route("/health", methods=["GET"])
    async def get_health(request: Request) -> Response:
        """Get MCP health status."""
        return JSONResponse({"status": "healthy"})
