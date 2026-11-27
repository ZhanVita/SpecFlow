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


class StageCall(Strict):
    stage: str
    models: list[str]


class RunPassport(Strict):
    """What a reader needs to reproduce or judge the run (README §6)."""

    run_id: str
    document: str
    document_sha256: str
    document_format: DocFormat
    started_at: str  # ISO 8601 with offset
    agent_version: str
    backend: str
    configured_model: str
    fallback_models: list[str] = Field(default_factory=list)
    unavailable_models: list[str] = Field(default_factory=list)
    served_by: list[StageCall] = Field(default_factory=list)
    prompt_bundle_sha256: str
    criteria_version: str | None = None
    profile: str = "default"
    attempts: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    rejected_findings: int = 0
    degraded_stages: list[str] = Field(default_factory=list)
    exit_code: int


class VerdictDecision(StrEnum):
    insufficient = "Недостаточно данных для вывода"
    blocked = "Начинать нельзя: есть блокеры"
    with_reservations = "Можно начинать с оговорками"
    ready = "Можно начинать разработку и тестирование"


class Verdict(Strict):
    decision: VerdictDecision
    reasons: list[str]
    fix_first: list[str] = Field(default_factory=list)


class Span(Strict):
    """A slice of one block's text. `text` is always cut from the source."""

    block_id: str
    start: int
    end: int
    text: str


class RequirementKind(StrEnum):
    functional = "functional"
    non_functional = "non_functional"
    data = "data"
    interface = "interface"
    business_rule = "business_rule"
    acceptance = "acceptance"
    constraint = "constraint"
    other = "other"


class RequirementOrigin(StrEnum):
    model = "model"  # a statement the slice model proposed and code accepted
    coverage = "coverage"  # code made it: a normative block had no accepted statement


class Requirement(Strict):
    id: str  # report id, assigned by code in source order
    source_id: str | None = None  # the document's own identifier, verified in the text
    kind: RequirementKind
    spans: list[Span]
    summary: str
    section_path: list[str] = Field(default_factory=list)
    origin: RequirementOrigin = RequirementOrigin.model


class DispositionStatus(StrEnum):
    normative = "normative"
    supporting = "supporting"
    non_requirement = "non_requirement"
    uncertain = "uncertain"  # set by code only: re-flagged, or no decision from the model


class Disposition(Strict):
    block_id: str
    status: DispositionStatus
    reason: str
    by_code: bool = False
    reflagged: bool = False  # dismissed by the model, but carries normative markers


class RejectedQuote(Strict):
    block_id: str
    quote: str
    reason: str


class SliceResult(Strict):
    requirements: list[Requirement]
    dispositions: list[Disposition]
    rejected_quotes: list[RejectedQuote] = Field(default_factory=list)
    dropped_source_ids: int = 0
    relocated_quotes: int = 0
    windows: int = 0
    degraded: list[str] = Field(default_factory=list)
