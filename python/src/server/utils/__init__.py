"""
Utility functions for the Crawl4AI MCP server - Compatibility Layer

This file now serves as a compatibility layer, importing functions from
the new service modules to maintain backward compatibility.

The actual implementations have been moved to:
- services/embeddings/ - Embedding operations
- services/storage/ - Document and code storage
- services/search/ - Vector search operations
- services/source_management_service.py - Source metadata
- services/client_manager.py - Client connections
"""

# Import all functions from new services for backward compatibility

# Keep some imports that are still needed
import json
import re
from typing import Any, cast

from ..services.client_manager import get_supabase_client


def safe_json_loads(text: str) -> dict[str, Any]:
    """Safely parses JSON from LLM responses with markdown/control-char defenses."""
    if not text:
        return {}
    cleaned = re.sub(r"```(?:json)?\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL).strip()
    cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]", "", cleaned)
    try:
        return cast(dict[str, Any], json.loads(cleaned, strict=False))
    except json.JSONDecodeError as e:
        match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if match:
            try:
                return cast(dict[str, Any], json.loads(match.group(1), strict=False))
            except json.JSONDecodeError:
                pass
        raise e


__all__ = [
    "get_supabase_client",
    "safe_json_loads",
]
