"""File upload route. The storage module does not exist, so the test installs a stub."""

import sys
import types
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient


class StorageUploadError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


_storage = types.ModuleType("src.server.services.storage_service")
_storage.StorageUploadError = StorageUploadError  # type: ignore[attr-defined]
_service = MagicMock()
_service.upload_file = AsyncMock(return_value="https://cdn.example/file.txt")
_storage.storage_service = _service  # type: ignore[attr-defined]
sys.modules["src.server.services.storage_service"] = _storage

from src.server.api_routes.files_api import router  # noqa: E402

_app = FastAPI()
_app.include_router(router)
client = TestClient(_app)


def test_upload_returns_the_public_url() -> None:
    _service.upload_file = AsyncMock(return_value="https://cdn.example/file.txt")
    response = client.post(
        "/api/files/upload",
        data={"bucket_name": "attachments", "file_path": "proj/notes.txt"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "message": "File uploaded successfully",
        "file_url": "https://cdn.example/file.txt",
        "path": "proj/notes.txt",
    }
    kwargs = _service.upload_file.await_args.kwargs
    assert kwargs["bucket_name"] == "attachments"
    assert kwargs["file_path"] == "proj/notes.txt"


def test_upload_maps_storage_and_unexpected_errors() -> None:
    _service.upload_file = AsyncMock(side_effect=StorageUploadError("bucket missing", status_code=409))
    response = client.post(
        "/api/files/upload",
        data={"bucket_name": "attachments", "file_path": "proj/notes.txt"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "bucket missing"

    _service.upload_file = AsyncMock(side_effect=RuntimeError("disk full"))
    response = client.post(
        "/api/files/upload",
        data={"bucket_name": "attachments", "file_path": "proj/notes.txt"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 500
    assert response.json()["detail"] == "An unexpected error occurred."
