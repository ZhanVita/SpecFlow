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
