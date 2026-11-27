"""Shared by every parser: the raw block and the step that assigns ids.

Ids are positional (source order), so the same file always yields the same ids.
Section paths come from the heading stack; for PDF the heading levels are a
font-size guess, which is why no anchor depends on them.
"""

from __future__ import annotations

from dataclasses import dataclass

from specflow.models import Block, BlockKind


@dataclass
class RawBlock:
    kind: BlockKind
    text: str
    line_start: int
    line_end: int
    level: int | None = None
    page: int | None = None
    page_end: int | None = None  # set only when the block crosses a page break
    table_key: int | None = None  # parser-local table number
    row: int | None = None
    header: list[str] | None = None
    cells: list[str] | None = None


def finalize(raw: list[RawBlock]) -> list[Block]:
    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []  # (level, heading text)
    table_ids: dict[int, str] = {}

    for index, rb in enumerate(raw, start=1):
        if rb.kind == BlockKind.heading:
            level = rb.level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            path = [text for _, text in stack]
            stack.append((level, rb.text))
        else:
            path = [text for _, text in stack]

        table_id = None
        if rb.table_key is not None:
            table_id = table_ids.setdefault(rb.table_key, f"t{len(table_ids) + 1}")

        blocks.append(
            Block(
                id=f"b{index:04d}",
                kind=rb.kind,
                section_path=path,
                level=rb.level,
                page=rb.page,
                page_end=rb.page_end,
                line_start=rb.line_start,
                line_end=rb.line_end,
                table_id=table_id,
                row=rb.row,
                header=rb.header,
                cells=rb.cells,
                text=rb.text,
            )
        )
    return blocks
