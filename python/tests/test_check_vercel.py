"""check_vercel.py talks to Vercel at import time. These tests stub urllib and use a fake token."""

import io
import json
import runpy
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_vercel.py"
FAKE_TOKEN = "test-vercel-token"


class _Body(io.BytesIO):
    def __init__(self, payload: bytes, *, broken: bool = False) -> None:
        super().__init__(payload)
        self.broken = broken

    def read(self, *args: object, **kwargs: object) -> bytes:
        if self.broken:
            raise OSError("unreadable body")
        return super().read(*args, **kwargs)


class _Response:
    def __init__(self, status: int, payload: dict[str, object]) -> None:
        self.status = status
        self._payload = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


def _run(monkeypatch: pytest.MonkeyPatch, urlopen) -> str:
    monkeypatch.setenv("VERCEL_TOKEN", FAKE_TOKEN)
    seen: dict[str, str] = {}

    def wrapped(req: urllib.request.Request) -> object:
        header = req.get_header("Authorization")
        assert header == f"Bearer {FAKE_TOKEN}"
        seen["url"] = req.full_url
        return urlopen(req)

    monkeypatch.setattr(urllib.request, "urlopen", wrapped)
    runpy.run_path(str(SCRIPT), run_name="check_vercel_under_test")
    assert "team_fseDuby6ZsscVe9UOUhpXODr" in seen["url"]
    return seen["url"]


def test_lists_projects_without_printing_the_token(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    payload = {
        "projects": [
            {
                "name": "demo",
                "id": "prj_1",
                "link": {"org": "acme", "repo": "archon", "productionBranch": "main"},
                "commandForIgnoringBuildStep": "exit 0",
                "env": [{"key": "PUBLIC_FLAG"}, {"key": "ANOTHER_FLAG"}],
            },
            {"name": "nolink", "id": "prj_2", "link": {}, "env": []},
        ]
    }
    _run(monkeypatch, lambda _req: _Response(200, payload))
    output = capsys.readouterr().out
    assert "Found 2 projects." in output
    assert "PUBLIC_FLAG" in output
    assert "acme/archon" in output
    assert "N/A" in output
    assert FAKE_TOKEN not in output


def test_prints_the_error_body_when_vercel_rejects_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def urlopen(_req: urllib.request.Request) -> object:
        raise urllib.error.HTTPError(
            "https://api.vercel.com/v9/projects",
            403,
            "forbidden",
            EmailMessage(),
            _Body(b'{"error":"nope"}'),
        )

    _run(monkeypatch, urlopen)
    output = capsys.readouterr().out
    assert "Failed to fetch projects. Status: 403" in output
    assert "nope" in output
    assert FAKE_TOKEN not in output


def test_survives_an_unreadable_error_body_and_generic_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unreadable(_req: urllib.request.Request) -> object:
        raise urllib.error.HTTPError(
            "https://api.vercel.com/v9/projects",
            500,
            "bad",
            EmailMessage(),
            _Body(b"", broken=True),
        )

    _run(monkeypatch, unreadable)
    first = capsys.readouterr().out
    assert "Status: 500" in first
    assert FAKE_TOKEN not in first

    def exploded(_req: urllib.request.Request) -> object:
        raise TimeoutError("timed out")

    _run(monkeypatch, exploded)
    second = capsys.readouterr().out
    assert "timed out" in second
    assert FAKE_TOKEN not in second


def test_exits_when_the_token_is_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("VERCEL_TOKEN", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(SCRIPT), run_name="check_vercel_missing_token")
    assert exc.value.code == 1
    assert "VERCEL_TOKEN" in capsys.readouterr().out
