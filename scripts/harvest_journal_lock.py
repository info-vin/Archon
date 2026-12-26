"""File lock and SQLite schema initialization for the Pi/Mini harvest journal."""

from __future__ import annotations

import fcntl
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ISOLATED_PENDING_STATUS = "isolated_pending"


def _try_reuse_inherited_lock(lock_path: Path) -> bool:
    """Validate and verify flock on an inherited HARVESTER_LOCK_FD without wrapping yield in try/except."""
    env_fd = os.getenv("HARVESTER_LOCK_FD")
    if not (env_fd and env_fd.isdigit()):
        return False
    inherited_fd = int(env_fd)
    try:
        fd_stat = os.fstat(inherited_fd)
        path_stat = os.lstat(lock_path)
        if (fd_stat.st_dev, fd_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
            return False
        fcntl.flock(inherited_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def harvester_lock(state_dir: Path) -> Iterator[None]:
    """Acquire non-blocking exclusive flock on harvester.lock (or reuse validated inherited fd)."""
    if state_dir.is_symlink() or not state_dir.is_dir():
        raise RuntimeError(f"Unsafe or unavailable harvester storage: {state_dir}")
    journal_path = state_dir / "harvest.sqlite3"
    if journal_path.is_symlink():
        raise RuntimeError(f"Unsafe symlink journal path: {journal_path}")
    lock_path = state_dir / "harvester.lock"
    if lock_path.is_symlink():
        raise RuntimeError(f"Unsafe symlink lock path: {lock_path}")

    if _try_reuse_inherited_lock(lock_path):
        yield
        return

    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"Another harvest or maintenance command is running ({lock_path})") from exc
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def init_journal_db(path: Path) -> sqlite3.Connection:
    """Open the SQLite journal with synchronous=FULL and apply idempotent schema migrations."""
    # The awaited crawler thread and the event loop use this handle sequentially.
    db = sqlite3.connect(path, check_same_thread=False)
    db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY, config TEXT NOT NULL, finished INTEGER DEFAULT 0, run_id TEXT, failed_count INTEGER DEFAULT 0, isolated_count INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS pages(day TEXT, keyword TEXT, page INTEGER, listing TEXT,
            done INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(day, keyword, page));
        CREATE TABLE IF NOT EXISTS items(day TEXT, url TEXT, detail TEXT NOT NULL, batch INTEGER, isolated INTEGER DEFAULT 0,
            PRIMARY KEY(day,url));
        CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, day TEXT, action TEXT NOT NULL, payload TEXT NOT NULL,
            response TEXT, run_id TEXT, batch_id TEXT, retry_count INTEGER DEFAULT 0, replay_blocked INTEGER DEFAULT 0,
            terminal_status TEXT, isolation_reason TEXT, isolated_at TEXT, closed_audit_reason TEXT, closed_at TEXT);
    """)
    for table, col_def in (
        ("runs", "run_id TEXT"),
        ("runs", "failed_count INTEGER DEFAULT 0"),
        ("runs", "isolated_count INTEGER DEFAULT 0"),
        ("items", "isolated INTEGER DEFAULT 0"),
        ("batches", "run_id TEXT"),
        ("batches", "batch_id TEXT"),
        ("batches", "retry_count INTEGER DEFAULT 0"),
        ("batches", "replay_blocked INTEGER DEFAULT 0"),
        ("batches", "terminal_status TEXT"),
        ("batches", "isolation_reason TEXT"),
        ("batches", "isolated_at TEXT"),
        ("batches", "closed_audit_reason TEXT"),
        ("batches", "closed_at TEXT"),
    ):
        col_name = col_def.split()[0]
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if col_name not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col_def}")
    return db
