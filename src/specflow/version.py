"""Agent version for the run passport: the git commit if available, else the package version."""

from __future__ import annotations

import subprocess
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def package_version() -> str:
    try:
        return version("specflow")
    except PackageNotFoundError:
        return "0.0.0"


def _git(*args: str) -> str | None:
    root = Path(__file__).resolve().parent
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


@lru_cache(maxsize=1)
def agent_version() -> str:
    pkg = package_version()
    commit = _git("rev-parse", "--short=10", "HEAD")
    if not commit:
        return pkg
    tag = _git("describe", "--tags", "--exact-match", "HEAD")
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    label = f"{pkg}, коммит {commit}"
    if tag:
        label += f", тег {tag}"
    if dirty:
        label += ", есть незакоммиченные изменения"
    return label
