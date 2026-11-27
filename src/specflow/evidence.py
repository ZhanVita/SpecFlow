"""Normalisation for matching, and exact span resolution against the source.

Matching is exact on reversibly normalised text: whitespace runs, line
breaks, non-breaking spaces, typographic quotes and dashes, and soft hyphens
are made uniform. Case and punctuation are not touched, and nothing fuzzy is
accepted (DECISIONS D8). The map back to the original keeps every reported
quote a slice of the source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from specflow.models import Block, SourceDocument, Span

SPACES = {" ", " ", " ", " ", " ", " ", " ", "\t", "\n", "\r", "\f", "\v"}
QUOTES = {"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'"}
DASHES = {"–": "-", "—": "-", "‒": "-", "―": "-", "‑": "-", "‐": "-", "−": "-"}
DROP = {"­", "​", "‌", "‍", "﻿"}

RELOCATE_MIN_CHARS = 25  # a shorter quote can be unique in a document by accident


@dataclass(frozen=True)
class Normalised:
    text: str
    origin: tuple[int, ...]  # origin[i] = index in the original of normalised char i

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a normalised [start, end) back to original offsets."""
        return self.origin[start], self.origin[end - 1] + 1


def normalise(text: str) -> Normalised:
    out: list[str] = []
    origin: list[int] = []
    pending_space = False
    for i, ch in enumerate(text):
        if ch in DROP:
            continue
        if ch == " " or ch in SPACES:
            pending_space = bool(out)  # leading whitespace is dropped
            continue
        if pending_space:
            out.append(" ")
            origin.append(i - 1)
            pending_space = False
        out.append(QUOTES.get(ch) or DASHES.get(ch) or ch)
        origin.append(i)
    return Normalised("".join(out), tuple(origin))


def norm(text: str) -> str:
    return normalise(text).text


def resolve(block: Block, quote: str) -> Span | None:
    """The exact occurrence of `quote` inside `block`, or None."""
    needle = norm(quote)
    if not needle:
        return None
    hay = normalise(block.text)
    at = hay.text.find(needle)
    if at < 0:
        return None
    start, end = hay.original_span(at, at + len(needle))
    return Span(block_id=block.id, start=start, end=end, text=block.text[start:end])


def whole(block: Block) -> Span | None:
    text = block.text
    stripped = text.strip()
    if not stripped:
        return None
    start = text.index(stripped[0])
    end = start + len(stripped)
    return Span(block_id=block.id, start=start, end=end, text=text[start:end])


def relocate(doc: SourceDocument, quote: str) -> Span | None:
    """A quote cited from the wrong block, if it occurs in exactly one block."""
    needle = norm(quote)
    if len(needle) < RELOCATE_MIN_CHARS:
        return None
    found = [b for b in doc.blocks if needle in norm(b.text)]
    if len(found) != 1:
        return None
    return resolve(found[0], quote)


DECORATION = re.compile(r"^\s*(?:\|\s*|-\s+)|\s*\|\s*$")  # our own rendering marks: "- " and table pipes


def strip_decoration(quote: str) -> str:
    return DECORATION.sub("", DECORATION.sub("", quote))


def locate(doc: SourceDocument, block_id: str | None, quote: str) -> tuple[Span | None, str | None]:
    """A passage cited as block id + quote: exact inside the cited block, else
    moved to the one block that holds it (long quotes only). Returns the span
    or the reason it was not accepted."""
    by_id = {b.id: b for b in doc.blocks}
    for q in dict.fromkeys((quote, strip_decoration(quote))):
        if not norm(q):
            continue
        block = by_id.get(block_id or "")
        if block is not None:
            hit = resolve(block, q)
            if hit is not None:
                return hit, None
        moved = relocate(doc, q)
        if moved is not None:
            return moved, None
    if not norm(quote):
        return None, "пустая цитата"
    if len(norm(quote)) < RELOCATE_MIN_CHARS and any(norm(quote) in norm(b.text) for b in doc.blocks):
        return None, "короткая цитата не в указанном блоке: место не определяется однозначно"
    return None, "цитаты нет в документе"


def overlaps(a: Span, b: Span) -> bool:
    return a.block_id == b.block_id and a.start < b.end and b.start < a.end


def contains(text: str, fragment: str) -> bool:
    needle = norm(fragment)
    return bool(needle) and needle in norm(text)
