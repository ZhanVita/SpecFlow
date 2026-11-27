from specflow.ingest.common import finalize
from specflow.ingest.markdown import parse_markdown, parse_text
from specflow.models import CELL_SEPARATOR, BlockKind

DOC = """﻿# Order service

Intro with **bold**, `code` and [a link](http://example.org).
Second line of the same paragraph.

## Rules

- **R-1.** The operator can cancel an order.
- R-2. Shipped orders cannot be cancelled.

1. Check the session.
2. Check the order owner.

| Field | Value |
| :--- | :--- |
| Name | A \\| B |
| | |

### Empty section

## Example

```json
{"status": "ok"}
```
"""


def blocks():
    return finalize(parse_markdown(DOC.lstrip("﻿")))


def test_kinds_text_and_lines():
    bl = blocks()
    first = bl[0]
    assert (first.kind, first.text, first.level, first.line_start) == (BlockKind.heading, "Order service", 1, 1)
    intro = bl[1]
    assert intro.kind == BlockKind.paragraph
    assert intro.text == "Intro with bold, code and a link. Second line of the same paragraph."
    assert (intro.line_start, intro.line_end) == (3, 4)


def test_list_items_keep_ordered_markers_and_drop_emphasis():
    items = [b for b in blocks() if b.kind == BlockKind.list_item]
    assert [b.text for b in items] == [
        "R-1. The operator can cancel an order.",
        "R-2. Shipped orders cannot be cancelled.",
        "1. Check the session.",
        "2. Check the order owner.",
    ]
    assert items[0].section_path == ["Order service", "Rules"]


def test_table_rows_keep_header_escapes_and_empty_rows():
    rows = [b for b in blocks() if b.kind == BlockKind.table_row]
    assert [r.row for r in rows] == [0, 1, 2]
    assert {r.table_id for r in rows} == {"t1"}
    assert rows[1].cells == ["Name", "A | B"]
    assert rows[1].header == ["Field", "Value"]
    assert rows[1].text == CELL_SEPARATOR.join(["Name", "A | B"])
    assert rows[2].cells == ["", ""]  # an unfilled row survives ingest
    assert rows[1].line_start == rows[1].line_end == 16


def test_empty_section_heading_and_code_block():
    bl = blocks()
    empty = next(b for b in bl if b.text == "Empty section")
    assert empty.kind == BlockKind.heading and empty.level == 3
    nxt = bl[bl.index(empty) + 1]
    assert nxt.kind == BlockKind.heading  # nothing between: the section is visibly empty
    code = next(b for b in bl if b.kind == BlockKind.code)
    assert code.text == '{"status": "ok"}'
    assert code.section_path == ["Order service", "Example"]


def test_ids_are_positional_and_stable():
    a, b = blocks(), blocks()
    assert [x.id for x in a] == [f"b{i:04d}" for i in range(1, len(a) + 1)]
    assert a == b


def test_plain_text_paragraphs_and_items():
    bl = finalize(parse_text("First line\nwraps here.\n\n- item one\n- item two\n\nLast."))
    assert [(b.kind, b.text) for b in bl] == [
        (BlockKind.paragraph, "First line wraps here."),
        (BlockKind.list_item, "- item one"),
        (BlockKind.list_item, "- item two"),
        (BlockKind.paragraph, "Last."),
    ]
    assert (bl[0].line_start, bl[0].line_end) == (1, 2)
