"""Tests for Phase 5.24: offline phase_audit and Model SSOT fallback."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.config.model_ssot import get_model_path
from src.server.services.llm.base import UsageTrackingCompletions

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts import phase_audit  # noqa: E402


class TestPhaseAuditOfflineMode:
    """Verify phase_audit --offline skips remote network calls."""

    def test_cloud_audit_offline_skips_http_get(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HF_TOKEN", "dummy-token")
        with patch.object(phase_audit.requests, "get") as mock_get:
            phase_audit.cloud_audit(offline=True)
        mock_get.assert_not_called()

    def test_git_sync_check_offline_skips_git_fetch(self) -> None:
        calls: list[list[str]] = []

        def _fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            calls.append(cmd)
            res = MagicMock()
            res.stdout = ""
            return res

        with patch.object(phase_audit.subprocess, "run", side_effect=_fake_run):
            phase_audit.git_sync_check(offline=True)

        assert all(cmd[:2] != ["git", "fetch"] for cmd in calls)
        assert any(cmd[:2] == ["git", "status"] for cmd in calls)

    def test_duplication_and_complexity_audit_detects_metrics(self, tmp_path: Path) -> None:
        sample = tmp_path / "sample.py"
        sample.write_text(
            "def outer(x: int) -> int:\n"
            "    def inner(a: int, b: int) -> int:\n"
            "        if a > 0 and b > 0:\n"
            "            return a + b\n"
            "        return 0\n"
            "    return inner(x, 1)\n",
            encoding="utf-8",
        )
        dup_pct, high_cc = phase_audit.duplication_and_complexity_audit(
            target_dir=str(tmp_path),
            dup_threshold_pct=5.0,
            cc_warn_threshold=2,
        )
        assert dup_pct == 0.0
        assert high_cc == [(str(sample), "inner", 3)]


class TestModelSsotFallback:
    """Verify llm/base.py uses Model SSOT and NetworkConfig instead of hardcoded strings."""

    def test_model_ssot_defines_hf_and_ollama_fallbacks(self) -> None:
        assert get_model_path("HF_FALLBACK_MODEL")
        assert get_model_path("OLLAMA_FALLBACK_MODEL")

    @pytest.mark.asyncio
    async def test_resilient_completions_tier2_uses_ssot_and_config(self) -> None:
        mock_cred = MagicMock()
        mock_cred.get_credential = AsyncMock(
            side_effect=lambda k: {"forced_fallback_tier": "2", "HF_TOKEN": "hf-test"}.get(k)
        )

        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock(return_value="hf-ok")
        mock_client.close = AsyncMock()

        completions = UsageTrackingCompletions(MagicMock(), {})
        with (
            patch("src.server.services.credential_service.credential_service", mock_cred),
            patch("openai.AsyncOpenAI", return_value=mock_client) as mock_openai,
        ):
            result = await completions.create(model="primary", messages=[{"role": "user", "content": "hi"}])

        assert result == "hf-ok"
        assert mock_openai.call_args.kwargs["base_url"]
        sent_model = mock_client.chat.completions.create.call_args.kwargs["model"]
        assert sent_model == get_model_path("HF_FALLBACK_MODEL")
