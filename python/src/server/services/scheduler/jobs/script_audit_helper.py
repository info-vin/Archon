"""Git-log-verified stale and unreferenced script discovery for Tech Debt Patrol."""

import re
import subprocess
import time
from pathlib import Path

_SCRIPT_EXTENSIONS: frozenset[str] = frozenset({".py", ".sh"})  # 合法
_REF_ROOT_GLOBS: tuple[str, ...] = (
    "Makefile",
    "Dockerfile*",
    "AGENTS.md",
    "GEMINI.md",
    "CONTRIBUTING*.md",
    ".github/workflows/*.yml",
    ".agents/**/*.md",
)


def _get_git_last_commit_ts(project_root: Path, rel_path: str) -> float | None:
    """Return the Unix timestamp of the latest git commit touching rel_path, or None if unavailable."""
    if not (project_root / ".git").exists():
        return None
    try:
        res = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "--", rel_path],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        raw = res.stdout.strip()
        if res.returncode == 0 and raw:
            return float(raw)
    except Exception:
        pass
    return None


def _collect_reference_corpus(project_root: Path) -> list[tuple[Path, str]]:
    """Load text of build, CI, doc, and source files once to cross-check script references."""
    targets: list[Path] = []
    for pattern in _REF_ROOT_GLOBS:
        targets.extend(project_root.glob(pattern))
    for sub in ("scripts", "python/src"):
        sub_dir = project_root / sub
        if sub_dir.exists():
            targets.extend(p for p in sub_dir.rglob("*") if p.suffix in _SCRIPT_EXTENSIONS and p.is_file())

    corpus: list[tuple[Path, str]] = []
    for path in targets:
        try:
            corpus.append((path.resolve(), path.read_text(encoding="utf-8", errors="ignore")))
        except OSError:
            continue
    return corpus


def _is_referenced(candidate: Path, corpus: list[tuple[Path, str]]) -> bool:
    """Return True if candidate filename or Python module stem appears in any other tracked reference file."""
    resolved = candidate.resolve()
    name = candidate.name
    stem_pattern = re.compile(rf"\b{re.escape(candidate.stem)}\b") if candidate.suffix == ".py" else None
    for ref_path, text in corpus:
        if ref_path == resolved:
            continue
        if name in text:
            return True
        if stem_pattern is not None and stem_pattern.search(text):
            return True
    return False


def find_unreferenced_scripts(
    project_root: Path, stale_days: int = 14, archive_prune_days: int = 30
) -> tuple[list[str], list[str]]:
    """Find stale root scripts and prunable archive scripts verified via git log and reference scan."""
    now = time.time()
    stale_cutoff = now - (stale_days * 86400)
    archive_cutoff = now - (archive_prune_days * 86400)
    corpus = _collect_reference_corpus(project_root)

    stale_root: list[str] = []
    for sub in ("scripts", "python/scripts"):
        base = project_root / sub
        if not base.exists():
            continue
        for path in sorted(base.iterdir()):
            if not path.is_file() or path.suffix not in _SCRIPT_EXTENSIONS or path.name == "__init__.py":
                continue
            rel = str(path.relative_to(project_root))
            ts = _get_git_last_commit_ts(project_root, rel) or path.stat().st_mtime
            if ts < stale_cutoff and not _is_referenced(path, corpus):
                stale_root.append(rel)

    prunable_archive: list[str] = []
    archive_dir = project_root / "scripts" / "archive"
    if archive_dir.exists():
        for path in sorted(archive_dir.iterdir()):
            if not path.is_file():
                continue
            rel = str(path.relative_to(project_root))
            ts = _get_git_last_commit_ts(project_root, rel) or path.stat().st_mtime
            if ts < archive_cutoff and not _is_referenced(path, corpus):
                prunable_archive.append(rel)

    return stale_root, prunable_archive
