"""Regression test ensuring accessing .storage does not corrupt postgrest.session.base_url."""

import os
import subprocess
import sys


def test_storage_access_preserves_postgrest_base_url() -> None:
    code = (
        "from unittest.mock import MagicMock, patch; "
        "from src.server.services import client_manager; "
        "cfg = MagicMock("
        "supabase_url='http://127.0.0.1:54321', "
        "supabase_service_key='eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0."
        "EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU'); "
        "client_manager.invalidate_supabase_clients(); "
        "p = patch('src.server.config.config.get_config', return_value=cfg); "
        "p.start(); c = client_manager.get_supabase_client(); "
        "before = str(c.postgrest.session.base_url); _ = c.storage; "
        "after = str(c.postgrest.session.base_url); p.stop(); "
        "assert '/rest/v1/' in before, before; "
        "assert after == before, f'{before} != {after}'"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = "python"
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
