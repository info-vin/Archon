"""ETag utilities for HTTP caching and efficient polling."""

import hashlib
import json
from typing import Any

from fastapi import HTTPException


def generate_etag(data: Any) -> str:
    """Generate an ETag hash from data.

    Args:
        data: Any JSON-serializable data to hash

    Returns:
        ETag string (MD5 hash of JSON representation)
    """
    # Convert data to stable JSON string
    json_str = json.dumps(data, sort_keys=True, default=str)

    # Generate MD5 hash
    hash_obj = hashlib.md5(json_str.encode("utf-8"))

    # Return ETag in standard format (quoted)
    return f'"{hash_obj.hexdigest()}"'


def check_etag(request_etag: str | None, current_etag: str) -> bool:
    """Check if request ETag matches current ETag.

    Args:
        request_etag: ETag from If-None-Match header
        current_etag: Current ETag of the data

    Returns:
        True if ETags match (data unchanged), False otherwise
    """
    if not request_etag:
        return False

    # Both ETags should have quotes, compare directly
    # The If-None-Match header and our generated ETag should both be quoted
    return request_etag == current_etag


def handle_service_result(
    success: bool, result: dict[str, Any] | list[Any] | str | None, not_found_msg: str = "not found"
) -> dict[str, Any] | list[Any]:
    """Standardizes error checking for service layer responses."""
    if not success:
        error_msg = ""
        detail = result
        if isinstance(result, dict) and "error" in result:
            error_msg = str(result["error"]).lower()
        elif isinstance(result, str):
            error_msg = result.lower()
            detail = {"error": result}
        if not_found_msg.lower() in error_msg:
            raise HTTPException(status_code=404, detail=detail)
        raise HTTPException(status_code=500, detail=detail)
    return result  # type: ignore
