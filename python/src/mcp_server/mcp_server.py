"""
MCP Server for Archon (Microservices Version)

This is the MCP server that uses HTTP calls to other services
instead of importing heavy dependencies directly. This significantly reduces
the container size from 1.66GB to ~150MB.

Modules:
- RAG Module: RAG queries, search, and source management via HTTP
- Project Module: Task and project management via HTTP
- Health & Session: Local operations

Note: Crawling and document upload operations are handled directly by the
API service and frontend, not through MCP tools.
"""

import importlib
import json
import logging
import os
import sys
import traceback
from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from mcp.server.fastmcp import FastMCP

# Add the project root to Python path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# Import Core Infrastructure (Phase 4.6.20 Slimming)
from src.mcp_server.core import (
    MCP_TOOLS_CACHE_PATH,
    format_tools_as_openai,
    lifespan,
)
from src.mcp_server.router import register_custom_routes
from src.server.config.logfire_config import setup_logfire

# Load environment variables from the project root .env file by searching upwards
load_dotenv(find_dotenv(), override=False)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

server_host = "0.0.0.0"
mcp_port = os.getenv("ARCHON_MCP_PORT", "8051")
server_port = int(mcp_port)

# Load instructions from external markdown file (Phase 5.4.1 Slimming)
instructions_path = Path(__file__).parent / "mcp_instructions.md"
MCP_INSTRUCTIONS = ""
try:
    if instructions_path.exists():
        MCP_INSTRUCTIONS = instructions_path.read_text(encoding="utf-8")
        logger.info("✓ Loaded MCP instructions from mcp_instructions.md")
    else:
        logger.warning(f"⚠️ Instructions file not found at {instructions_path}")
except Exception as e:
    logger.error(f"Failed to load MCP instructions: {e}")


# Initialize the main FastMCP server with physical instruction alignment
try:
    logger.info("🏗️ MCP SERVER INITIALIZATION:")
    logger.info("   Server Name: archon-mcp-server")

    mcp = FastMCP(
        "archon-mcp-server",
        instructions=MCP_INSTRUCTIONS,  # Correct way to pass instructions
        lifespan=lifespan,
        host=server_host,
        port=server_port,
    )
    logger.info("✓ FastMCP server instance created successfully")

except Exception as e:
    logger.error(f"✗ Failed to create FastMCP server: {e}")
    logger.error(traceback.format_exc())
    raise

# Register custom routing (Discovery, RPC Bridge, Sessions)
register_custom_routes(mcp)


_TOOL_MODULE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("src.mcp_server.features.infra_tools", "register_infra_tools", "infra tools"),
    ("src.mcp_server.features.rag", "register_rag_tools", "RAG module (HTTP-based)"),
    ("src.mcp_server.features.projects", "register_project_tools", "project tools"),
    ("src.mcp_server.features.tasks", "register_task_tools", "task tools"),
    ("src.mcp_server.features.feature_tools", "register_feature_tools", "feature tools"),
    ("src.mcp_server.features.developer", "register_developer_tools", "developer tools"),
    ("src.mcp_server.features.marketing", "register_marketing_tools", "marketing tools"),
    ("src.mcp_server.features.design", "register_design_tools", "design tools"),
    ("src.mcp_server.features.documents", "register_document_tools", "document tools"),
    ("src.mcp_server.features.documents", "register_version_tools", "version tools"),
    ("src.mcp_server.features.notebooklm", "register_notebooklm_tools", "NotebookLM tools"),
    ("src.mcp_server.features.google_drive", "register_gdrive_tools", "Google Drive tools"),
)


def persist_tools_cache(target_mcp: FastMCP, cache_path: str = MCP_TOOLS_CACHE_PATH) -> int:
    """Persist registered MCP tools in OpenAI function format to disk cache."""
    tools = target_mcp._tool_manager.list_tools()
    formatted = format_tools_as_openai(tools)
    with open(cache_path, "w") as f:
        json.dump(formatted, f)
    logger.info(f"✅ PHYSICAL TOOLS PERSISTED: {len(formatted)} tools saved to {cache_path}")
    return len(formatted)


def _module_keys(module_path: str, register_fn_name: str) -> set[str]:
    """Derive normalized short keys from a module spec without hardcoding a separate lookup table."""
    fn_key = register_fn_name.removeprefix("register_").removesuffix("_tools").lower()
    mod_key = module_path.rsplit(".", 1)[-1].lower()
    return {k for k in (fn_key, mod_key) if k}


def _parse_module_filter(env_name: str) -> set[str]:
    return {item.strip().lower() for item in os.getenv(env_name, "").split(",") if item.strip()}


def register_modules(target_mcp: FastMCP | None = None, cache_path: str = MCP_TOOLS_CACHE_PATH) -> int:
    """Register MCP tool modules, optionally filtered via MCP_ENABLED_MODULES / MCP_DISABLED_MODULES."""
    active_mcp = target_mcp or mcp
    enabled = _parse_module_filter("MCP_ENABLED_MODULES")
    disabled = _parse_module_filter("MCP_DISABLED_MODULES")
    logger.info("🔧 Registering MCP tool modules...")
    modules_registered = 0

    for module_path, register_fn_name, label in _TOOL_MODULE_SPECS:
        keys = _module_keys(module_path, register_fn_name)
        if (enabled and not (keys & enabled)) or (keys & disabled):
            logger.info(f"⏭️ Skipped {label} via MCP module filter")
            continue
        try:
            module = importlib.import_module(module_path)
            register_fn = getattr(module, register_fn_name)
            register_fn(active_mcp)
            modules_registered += 1
            logger.info(f"✓ Registered {label}")
        except Exception as e:
            logger.error(f"✗ Failed to register {label}: {e}")

    logger.info(f"📦 Total modules registered: {modules_registered}")
    if modules_registered == 0:
        raise RuntimeError("No MCP modules available")

    # PHYSICAL PERSISTENCE (Phase 4.6.19)
    try:
        persist_tools_cache(active_mcp, cache_path=cache_path)
    except Exception as e:
        logger.error(f"Failed to persist physical tools: {e}")

    return modules_registered


# Register all modules
try:
    register_modules()
except Exception as e:
    logger.error(f"💥 Critical error during module registration: {e}")
    raise


def main() -> None:
    """Main entry point for the MCP server."""
    try:
        setup_logfire(service_name="archon-mcp-server")
        logger.info("🚀 Starting Archon MCP Server")
        logger.info(f"   URL: http://{server_host}:{server_port}/mcp")
        mcp.run(transport="streamable-http")
    except Exception as e:
        logger.error(f"💥 Fatal error in main: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
