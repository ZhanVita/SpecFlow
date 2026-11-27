"""PDF into blocks with pdfplumber.

Tables become one block per row, with the table's header on every row. Text
outside tables is rebuilt into paragraphs, list items, headings and code from
line geometry and fonts. Heading levels are a font-size guess; block identity
rests on page and line, so a wrong guess cannot break an anchor.

Line numbers are positions on the page after page furniture (repeated headers,
footers, page numbers) is removed: each text line and each table row counts as
one line.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field

import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfplumber.utils.exceptions import PdfminerException

from specflow.ingest.common import RawBlock
from specflow.models import (
    CELL_SEPARATOR,
    BlockKind,
    ExtractionIssue,
    IssueKind,
    PageInfo,
    PageStatus,
)

MONO_HINTS = ("mono", "courier", "consol", "menlo", "code", "fixed")
ORDERED_MARKER = re.compile(r"^\(?\d{1,3}[.)]\s")
TEXT_BULLET = re.compile(r"^(?:[•◦▪‣●○■□–—-]\s+|[-]\s*)")  # incl. Symbol/Wingdings private-use glyphs
PAGE_NUMBER = re.compile(r"^(?:(?:стр\.?|страница|page)\s*)?\d{1,4}(?:\s*(?:/|из|of)\s*\d{1,4})?$", re.I)
FURNITURE_BAND = 0.06  # share of page height at the top and bottom
BULLET_MAX_SIZE = 8.0  # points; a bullet drawn as a small filled shape
BULLET_MAX_GAP = 20.0


class PdfOpenError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind  # "encrypted" | "corrupt"
        self.detail = detail


class TooManyPages(Exception):
    def __init__(self, count: int):
        super().__init__(count)
        self.count = count


@dataclass
class Line:
    page: int
    top: float
    bottom: float
    x0: float
    x1: float
    text: str
    size: float
    bold: bool
    mono: bool
    bullet: bool
    page_height: float
    page_width: float
    furniture: bool = False


@dataclass
class Row:
    page: int
    top: float
    table_key: int
    cells: list[str]
    ncols: int


@dataclass
class PageItems:
    number: int
    items: list[Line | Row] = field(default_factory=list)


@dataclass
class PdfResult:
    blocks: list[RawBlock]
    pages: list[PageInfo]
    issues: list[ExtractionIssue]


def join_lines(lines: list[str], sep: str = " ") -> str:
    """Join wrapped lines; a word hyphenated at the line end is rejoined."""
    out = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("­"):
            out = out[:-1] + line
        elif sep == " " and re.search(r"\w-$", out) and line[:1].isalpha():
            out = out + line
        else:
            out = out + sep + line
    return out


def _clean_cell(cell: str | None) -> str:
    if not cell:
        return ""
    return join_lines(cell.split("\n"))


def _font(name: str) -> str:
    return name.split("+")[-1].lower()


def _is_bold(name: str) -> bool:
    f = _font(name)
    return "bold" in f or "black" in f or "heavy" in f or "semibold" in f


def _is_mono(name: str) -> bool:
    f = _font(name)
    return any(h in f for h in MONO_HINTS)


def _inside(obj: dict, box: tuple[float, float, float, float]) -> bool:
    cx = (obj["x0"] + obj["x1"]) / 2
    cy = (obj["top"] + obj["bottom"]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def open_pdf(data: bytes) -> pdfplumber.PDF:
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except PdfminerException as exc:
        cause = exc.args[0] if exc.args else exc
        if isinstance(cause, (PDFPasswordIncorrect, PDFEncryptionError)):
            raise PdfOpenError("encrypted", type(cause).__name__) from None
        raise PdfOpenError("corrupt", str(exc) or type(cause).__name__) from None
    except Exception as exc:  # pdfminer raises a wide range on broken files
        raise PdfOpenError("corrupt", f"{type(exc).__name__}: {exc}") from None
    return pdf


def _page_items(page, number: int, table_counter: list[int]) -> tuple[PageItems, PageInfo]:
    chars = [c for c in page.chars if c.get("text", "").strip()]
    images = len(page.images)
    if not chars:
        status = PageStatus.image_only if images else PageStatus.blank
        return PageItems(number), PageInfo(number=number, status=status, images=images)

    # A one-column "table" is a shaded or framed box (code, a callout), not a
    # table: its text is read as ordinary lines.
    tables = [t for t in page.find_tables() if max((len(r) for r in t.extract()), default=0) > 1]
    boxes = [t.bbox for t in tables]
    text_page = page.filter(lambda o: o.get("object_type") != "char" or not any(_inside(o, b) for b in boxes)) if boxes else page

    markers = [
        o
        for o in list(page.curves) + list(page.rects)
        if o.get("fill")
        and o["width"] <= BULLET_MAX_SIZE
        and o["height"] <= BULLET_MAX_SIZE
        and o["width"] >= 1.5
        and o["height"] >= 1.5
        and not any(_inside(o, b) for b in boxes)
    ]

    items: list[Line | Row] = []
    for ln in text_page.extract_text_lines(return_chars=True, strip=True):
        text = ln["text"].strip()
        if not text:
            continue
        lchars = [c for c in ln["chars"] if c.get("text", "").strip()] or ln["chars"]
        size = Counter(round(c["size"], 1) for c in lchars).most_common(1)[0][0]
        bullet = any(
            m["top"] - 2 <= (ln["top"] + ln["bottom"]) / 2 <= m["bottom"] + 6
            and m["x1"] <= ln["x0"]
            and ln["x0"] - m["x1"] <= BULLET_MAX_GAP
            for m in markers
        )
        if TEXT_BULLET.match(text):
            bullet = True
            text = TEXT_BULLET.sub("", text, count=1)
        items.append(
            Line(
                page=number,
                top=ln["top"],
                bottom=ln["bottom"],
                x0=ln["x0"],
                x1=ln["x1"],
                text=text,
                size=size,
                bold=all(_is_bold(c["fontname"]) for c in lchars),
                mono=all(_is_mono(c["fontname"]) for c in lchars),
                bullet=bullet,
                page_height=float(page.height),
                page_width=float(page.width),
            )
        )

    for table in tables:
        table_counter[0] += 1
        rows = table.extract()
        ncols = max((len(r) for r in rows), default=0)
        for row_obj, cells in zip(table.rows, rows):
            items.append(
                Row(
                    page=number,
                    top=row_obj.bbox[1],
                    table_key=table_counter[0],
                    cells=[_clean_cell(c) for c in cells] + [""] * (ncols - len(cells)),
                    ncols=ncols,
                )
            )

    items.sort(key=lambda it: (it.top, 0 if isinstance(it, Line) else 1))
    info = PageInfo(number=number, status=PageStatus.text, chars=len(chars), images=images, tables=len(tables))
    return PageItems(number, items), info


def _mark_furniture(pages: list[PageItems]) -> list[str]:
    """Remove running headers, footers and page numbers; return what was removed.

    A line is furniture only when it sits in the top or bottom band, is set
    smaller than the body text, and either repeats on two or more pages (digits
    ignored) or is a bare page number. Body-size text is never removed, so a
    heading or a short line at the top of a page survives.
    """

    def key(text: str) -> str:
        return re.sub(r"\d+", "#", text.strip().lower())

    def in_band(line: Line) -> bool:
        h = line.page_height
        return line.top < h * FURNITURE_BAND or line.bottom > h * (1 - FURNITURE_BAND)

    body = _body_size(pages)
    band_lines = [
        it for p in pages for it in p.items if isinstance(it, Line) and in_band(it) and it.size < body - 0.5
    ]
    pages_per_key: dict[str, set[int]] = {}
    for line in band_lines:
        pages_per_key.setdefault(key(line.text), set()).add(line.page)

    removed: list[str] = []
    for line in band_lines:
        repeated = len(pages) > 1 and len(pages_per_key[key(line.text)]) >= 2
        if repeated or PAGE_NUMBER.match(line.text.strip()):
            line.furniture = True
            removed.append(line.text)
    for p in pages:
        p.items = [it for it in p.items if not (isinstance(it, Line) and it.furniture)]
    return removed


def _body_size(pages: list[PageItems]) -> float:
    weights: Counter[float] = Counter()
    for p in pages:
        for it in p.items:
            if isinstance(it, Line) and not it.mono:
                weights[it.size] += len(it.text)
    return weights.most_common(1)[0][0] if weights else 12.0


def _body_x0(pages: list[PageItems], body: float) -> float:
    weights: Counter[float] = Counter()
    for p in pages:
        for it in p.items:
            if isinstance(it, Line) and not it.mono and abs(it.size - body) <= 0.6 and not it.bullet:
                weights[round(it.x0)] += len(it.text)
    return float(weights.most_common(1)[0][0]) if weights else 0.0


def _line_pitch(pages: list[PageItems]) -> dict[float, float]:
    """The baseline-to-baseline distance of wrapped lines, per font size.

    Taken as the smallest distance that recurs between consecutive lines of the
    same size, so 1.5 or double spacing is measured, not assumed.
    """
    diffs: dict[float, Counter[float]] = {}
    for p in pages:
        lines = [it for it in p.items if isinstance(it, Line)]
        for a, b in zip(lines, lines[1:]):
            if a.size != b.size:
                continue
            d = round((b.top - a.top) * 2) / 2
            if 0.9 * a.size <= d <= 2.6 * a.size:
                diffs.setdefault(a.size, Counter())[d] += 1
    pitch: dict[float, float] = {}
    for size, counter in diffs.items():
        recurring = sorted(d for d, n in counter.items() if n >= 2)
        if recurring:
            pitch[size] = recurring[0]
    return pitch


def _body_right(pages: list[PageItems], body: float, body_x0: float) -> float:
    """The right edge of the text column.

    The longest lines give it when the document has wrapped paragraphs; a
    mirror of the left margin gives it when every line is short.
    """
    lines = [it for p in pages for it in p.items if isinstance(it, Line) and not it.mono and abs(it.size - body) <= 0.6]
    if not lines:
        return 0.0
    ends = sorted(it.x1 for it in lines)
    mirrored = lines[0].page_width - body_x0
    return max(ends[int(len(ends) * 0.9)], mirrored)


SENTENCE_END = re.compile(r"[.!?:;»\")]$")
SENTENCE_START = re.compile(r"^[\"«(]?[A-ZА-ЯЁ0-9]")


@dataclass
class _Open:
    kind: BlockKind
    lines: list[Line]
    page: int
    line_start: int
    page_end: int
    line_end: int
    level: int | None = None


def _group(pages: list[PageItems]) -> list[RawBlock]:
    body = _body_size(pages)
    heading_sizes = sorted(
        {it.size for p in pages for it in p.items if isinstance(it, Line) and it.size > body * 1.12 and not it.mono},
        reverse=True,
    )
    bold_level = len(heading_sizes) + 1
    body_x0 = _body_x0(pages, body)
    body_right = _body_right(pages, body, body_x0)
    pitch = _line_pitch(pages)

    def paragraph_break(prev: Line, line: Line) -> bool:
        if prev.page == line.page:  # across a page break there is no gap to measure
            step = pitch.get(prev.size, prev.size * 1.2)
            if line.top - prev.top > step * 1.4:
                return True
        # A line that stops well short of the right edge and ends a sentence
        # closes its paragraph even without extra spacing.
        short = body_right > body_x0 and prev.x1 < body_right - 0.15 * (body_right - body_x0)
        return short and bool(SENTENCE_END.search(prev.text)) and bool(SENTENCE_START.match(line.text))

    def starts_item(line: Line) -> bool:
        # A number at the start of a line is a list marker only when the line
        # is indented like a list; "200. ..." flush with the text is not.
        return line.bullet or (bool(ORDERED_MARKER.match(line.text)) and line.x0 > body_x0 + 3)

    def bold_heading(line: Line) -> bool:
        return line.bold and not line.mono and abs(line.size - body) <= 0.6 and len(line.text) <= 120

    def heading_level(line: Line) -> int | None:
        if line.mono:
            return None
        if line.size in heading_sizes:
            return heading_sizes.index(line.size) + 1
        return None

    blocks: list[RawBlock] = []
    current: _Open | None = None
    prev_line: Line | None = None
    # A table that opens a page and continues the table that closed the
    # previous page (same column count) keeps the earlier table's id.
    alias: dict[int, int] = {}
    ncols_of: dict[int, int] = {}
    state: dict[int, tuple[list[str], int]] = {}  # root -> (header, next row)
    seen_keys: set[int] = set()

    def close() -> None:
        nonlocal current
        if current is None:
            return
        sep = "\n" if current.kind == BlockKind.code else " "
        text = join_lines([ln.text for ln in current.lines], sep)
        blocks.append(
            RawBlock(
                current.kind,
                text,
                current.line_start,
                current.line_end,
                level=current.level,
                page=current.page,
                page_end=current.page_end if current.page_end != current.page else None,
            )
        )
        current = None

    for p in pages:
        for position, item in enumerate(p.items, start=1):
            first_on_page = position == 1
            if isinstance(item, Row):
                close()
                prev_line = None
                key = item.table_key
                first_row_of_key = key not in seen_keys
                seen_keys.add(key)
                if first_on_page and first_row_of_key and blocks:
                    last = blocks[-1]
                    if (
                        last.kind == BlockKind.table_row
                        and last.page == item.page - 1
                        and last.table_key is not None
                        and ncols_of.get(last.table_key) == item.ncols
                    ):
                        alias[key] = last.table_key
                root = alias.get(key, key)
                ncols_of.setdefault(root, item.ncols)
                if root not in state:
                    state[root] = (item.cells, 0)
                header, next_row = state[root]
                if root != key and first_row_of_key and item.cells == header:
                    continue  # the header repeated at the top of a continued table
                blocks.append(
                    RawBlock(
                        BlockKind.table_row,
                        CELL_SEPARATOR.join(item.cells),
                        position,
                        position,
                        page=item.page,
                        table_key=root,
                        row=next_row,
                        header=header,
                        cells=item.cells,
                    )
                )
                state[root] = (header, next_row + 1)
                continue

            line = item
            level = heading_level(line)
            item_start = starts_item(line)

            new_block = current is None or prev_line is None
            if not new_block:
                assert prev_line is not None and current is not None
                same_page = prev_line.page == line.page
                new_block = (
                    paragraph_break(prev_line, line)
                    # across a page break there is no gap to measure
                    or (not same_page and bold_heading(line) and not prev_line.bold)
                    or item_start
                    or level is not None
                    or current.kind == BlockKind.heading
                    or line.mono != prev_line.mono
                    or abs(line.size - prev_line.size) > 0.6
                    or (current.kind != BlockKind.code and line.x0 < prev_line.x0 - 3)
                    or (line.x0 > prev_line.x0 + 3 and current.kind not in (BlockKind.list_item, BlockKind.code))
                )

            if new_block:
                close()
                if level is not None:
                    kind = BlockKind.heading
                elif line.mono:
                    kind = BlockKind.code
                elif item_start:
                    kind = BlockKind.list_item
                elif bold_heading(line):
                    kind, level = BlockKind.heading, bold_level
                else:
                    kind = BlockKind.paragraph
                current = _Open(kind, [line], line.page, position, line.page, position, level)
            else:
                assert current is not None
                current.lines.append(line)
                current.page_end = line.page
                current.line_end = position
            prev_line = line

    close()
    return blocks


def parse_pdf(data: bytes, max_pages: int) -> PdfResult:
    pdf = open_pdf(data)
    with pdf:
        try:
            count = len(pdf.pages)
        except Exception as exc:
            raise PdfOpenError("corrupt", f"{type(exc).__name__}: {exc}") from None
        if count > max_pages:
            raise TooManyPages(count)

        pages: list[PageItems] = []
        infos: list[PageInfo] = []
        issues: list[ExtractionIssue] = []
        table_counter = [0]
        for number in range(1, count + 1):
            try:
                page = pdf.pages[number - 1]
                items, info = _page_items(page, number, table_counter)
            except Exception as exc:
                items = PageItems(number)
                info = PageInfo(number=number, status=PageStatus.error)
                issues.append(
                    ExtractionIssue(
                        kind=IssueKind.page_unreadable,
                        page=number,
                        message=f"{type(exc).__name__}: {exc}"[:300],
                    )
                )
            pages.append(items)
            infos.append(info)

    for info in infos:
        if info.status == PageStatus.image_only:
            issues.append(
                ExtractionIssue(
                    kind=IssueKind.page_image_only,
                    page=info.number,
                    message="на странице есть изображения, но нет текстового слоя",
                )
            )

    removed = _mark_furniture(pages)
    if removed:
        distinct = list(dict.fromkeys(re.sub(r"\d+", "#", t) for t in removed))
        sample = "; ".join(f"«{t[:60]}»" for t in distinct[:4])
        issues.append(
            ExtractionIssue(
                kind=IssueKind.furniture_removed,
                message=f"строк колонтитулов и номеров страниц: {len(removed)} ({sample}; # — номер)",
            )
        )

    return PdfResult(blocks=_group(pages), pages=infos, issues=issues)
