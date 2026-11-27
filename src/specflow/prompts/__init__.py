"""Prompts for the model stages, one file per stage. Their combined hash goes
into the run passport, so two reports can be compared prompt for prompt."""

from __future__ import annotations

import hashlib
from importlib import resources


def bundle_sha256() -> str:
    digest = hashlib.sha256()
    root = resources.files(__name__)
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if entry.is_file() and entry.name.endswith((".md", ".txt", ".yaml")):
            digest.update(entry.name.encode())
            digest.update(b"\0")
            digest.update(entry.read_bytes())
    return digest.hexdigest()


def load(name: str) -> dict[str, str]:
    """A prompt file split into its `## section` parts."""
    text = resources.files(__name__).joinpath(f"{name}.md").read_text(encoding="utf-8")
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current, lines = line[3:].strip(), []
        else:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return sections
