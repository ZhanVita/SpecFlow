"""Domain types. Ids and timestamps are assigned by code, never by a model.

Later stages add their own types here (Requirement, Finding, ...). Step 1 holds
only what ingest and the intake gate need.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BlockKind(StrEnum):
    heading = "heading"
    paragraph = "paragraph"
    list_item = "list_item"
    table_row = "table_row"
    table_cell = "table_cell"  # reserved; ingest emits one block per row
    code = "code"


class DocFormat(StrEnum):
    markdown = "markdown"
    text = "text"
    pdf = "pdf"


CELL_SEPARATOR = " | "


class Block(Strict):
    """One addressable unit of the source document.

    `text` is the plain text the model sees, the evidence gate matches and the
    report quotes. Markdown inline markup is removed; the original line range
    still points at the raw file. For a table row, `text` is the cells joined
    by CELL_SEPARATOR and `cells` holds them individually.
    """

    id: str
    kind: BlockKind
    section_path: list[str] = Field(default_factory=list)
    level: int | None = None  # heading level; for PDF a font-size guess
    page: int | None = None  # 1-based; None for text formats
    page_end: int | None = None  # PDF only, when the block crosses a page break
    line_start: int  # 1-based, inclusive; file line, or line on the PDF page
    line_end: int  # on `page_end` when that is set
    table_id: str | None = None
    row: int | None = None  # 0 is the header row
    col: int | None = None
    header: list[str] | None = None  # the table's header cells, on every row
    cells: list[str] | None = None
    text: str


class PageStatus(StrEnum):
    text = "text"
    blank = "blank"
    image_only = "image_only"
    error = "error"


class PageInfo(Strict):
    number: int
    status: PageStatus
    chars: int = 0
    images: int = 0
    tables: int = 0


class IssueKind(StrEnum):
    page_unreadable = "page_unreadable"
    page_image_only = "page_image_only"
    furniture_removed = "furniture_removed"
    decoding = "decoding"


class ExtractionIssue(Strict):
    kind: IssueKind
    page: int | None = None
    message: str


class SourceDocument(Strict):
    path: str
    name: str
    sha256: str
    size_bytes: int
    format: DocFormat
    blocks: list[Block]
    pages: list[PageInfo] = Field(default_factory=list)
    extraction_issues: list[ExtractionIssue] = Field(default_factory=list)

    @property
    def unreadable_pages(self) -> list[int]:
        return [
            p.number
            for p in self.pages
            if p.status in (PageStatus.error, PageStatus.image_only)
        ]


class DiagnosticCode(StrEnum):
    missing = "missing"
    not_a_file = "not_a_file"
    empty = "empty"
    too_large = "too_large"
    too_many_pages = "too_many_pages"
    unsupported_format = "unsupported_format"
    not_utf8 = "not_utf8"
    encrypted = "encrypted"
    corrupt = "corrupt"
    textless = "textless"
    scanned = "scanned"
    no_blocks = "no_blocks"


class Diagnostic(Strict):
    """Why an input cannot be reviewed. Rendered as a Russian report."""

    code: DiagnosticCode
    cause: str  # Russian, one or two sentences
    next_step: str  # Russian, what the user should do
    details: list[str] = Field(default_factory=list)
