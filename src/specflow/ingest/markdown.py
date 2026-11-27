"""Markdown and plain text into blocks.

Block text is plain inline text: emphasis and code markers and escapes are
removed, so a quote of what a reader sees matches the block exactly. The line
range still points at the raw file (1-based, inclusive).
"""

from __future__ import annotations

import re

from markdown_it import MarkdownIt
from markdown_it.token import Token

from specflow.ingest.common import RawBlock
from specflow.models import CELL_SEPARATOR, BlockKind

_MD = MarkdownIt("commonmark").enable("table")


def _lines(token_map: list[int] | None, fallback: int) -> tuple[int, int]:
    if not token_map:
        return fallback, fallback
    start, end = token_map
    return start + 1, max(start + 1, end)


def inline_text(token: Token) -> str:
    parts: list[str] = []
    for child in token.children or []:
        match child.type:
            case "text" | "code_inline" | "html_inline":
                parts.append(child.content)
            case "softbreak":
                parts.append(" ")
            case "hardbreak":
                parts.append("\n")
            case "image":
                parts.append(inline_text(child))
            case _:
                pass  # emphasis, link open/close: markers only
    return "".join(parts).strip()


def _split_hardbreaks(token: Token, first_line: int) -> list[tuple[str, int, int]]:
    """Split an inline token at hard breaks: (text, line_start, line_end) each."""
    segments: list[tuple[list[Token], int, int]] = []
    children = token.children or []
    current: list[Token] = []
    line = seg_start = first_line
    for child in children:
        if child.type == "hardbreak":
            segments.append((current, seg_start, line))
            current = []
            line += 1
            seg_start = line
            continue
        if child.type == "softbreak":
            line += 1
        current.append(child)
    segments.append((current, seg_start, line))

    out = []
    for parts, start, end in segments:
        holder = Token("inline", "", 0)
        holder.children = parts
        out.append((inline_text(holder), start, end))
    return out


def parse_markdown(source: str) -> list[RawBlock]:
    tokens = _MD.parse(source)
    blocks: list[RawBlock] = []
    containers: list[str] = []  # open container token types
    table_count = 0
    table_header: list[str] | None = None
    row_cells: list[str] | None = None
    row_index = -1
    row_map: list[int] | None = None
    last_line = 1
    item_number: str | None = None

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.map:
            last_line = tok.map[0] + 1
        t = tok.type

        if t == "heading_open":
            inline = tokens[i + 1]
            start, end = _lines(tok.map, last_line)
            blocks.append(
                RawBlock(BlockKind.heading, inline_text(inline), start, end, level=int(tok.tag[1:]))
            )
            i += 3
            continue

        if t == "paragraph_open":
            inline = tokens[i + 1]
            start, end = _lines(tok.map, last_line)
            in_item = bool(containers) and containers[-1] == "list_item"
            # A hard line break separates statements the author put on their
            # own lines; each becomes a block, as it does in a PDF of the page.
            for n, (text, first, last) in enumerate(_split_hardbreaks(inline, start)):
                if n == 0 and in_item and item_number:
                    # An ordered marker is visible text and is cited by number.
                    text = f"{item_number} {text}"
                    item_number = None
                kind = BlockKind.list_item if in_item and n == 0 else BlockKind.paragraph
                if text:
                    blocks.append(RawBlock(kind, text, first, min(last, end)))
            i += 3
            continue

        if t in ("fence", "code_block"):
            start, end = _lines(tok.map, last_line)
            blocks.append(RawBlock(BlockKind.code, tok.content.rstrip("\n"), start, end))
        elif t == "html_block":
            start, end = _lines(tok.map, last_line)
            blocks.append(RawBlock(BlockKind.paragraph, tok.content.strip(), start, end))
        elif t in ("list_item_open", "blockquote_open"):
            containers.append(t.removesuffix("_open"))
            if t == "list_item_open":
                # Ordered items carry their number in `info` and "." or ")" in `markup`.
                item_number = f"{tok.info}{tok.markup}" if tok.info else None
        elif t in ("list_item_close", "blockquote_close"):
            containers.pop()
        elif t == "table_open":
            table_count += 1
            table_header = None
            row_index = -1
        elif t == "tr_open":
            row_cells = []
            row_index += 1
            row_map = tok.map
        elif t in ("th_open", "td_open"):
            assert row_cells is not None
            row_cells.append(inline_text(tokens[i + 1]))
            i += 3
            continue
        elif t == "tr_close":
            assert row_cells is not None
            if row_index == 0:
                table_header = list(row_cells)
            start, end = _lines(row_map, last_line)
            blocks.append(
                RawBlock(
                    BlockKind.table_row,
                    CELL_SEPARATOR.join(row_cells),
                    start,
                    end,
                    table_key=table_count,
                    row=row_index,
                    header=table_header,
                    cells=row_cells,
                )
            )
            row_cells = None
        i += 1

    return blocks


_LIST_MARKER = re.compile(r"^\s*(?:[-*•–]|\d{1,3}[.)])\s+")


def parse_text(source: str) -> list[RawBlock]:
    """Plain text: blank lines separate paragraphs; a list marker starts an item."""
    blocks: list[RawBlock] = []
    current: list[str] = []
    start = 0
    kind = BlockKind.paragraph

    def flush(end: int) -> None:
        nonlocal current
        if current:
            blocks.append(RawBlock(kind, " ".join(s.strip() for s in current), start, end))
        current = []

    lines = source.split("\n")
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            flush(number - 1)
            continue
        if _LIST_MARKER.match(line) or not current:
            flush(number - 1)
            start = number
            kind = BlockKind.list_item if _LIST_MARKER.match(line) else BlockKind.paragraph
        current.append(line)
    flush(len(lines))
    return blocks
