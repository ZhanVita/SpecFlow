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
    verified_findings: int = 0  # sent to the verifier
    refuted_findings: int = 0
    unverified_findings: int = 0
    degraded_stages: list[str] = Field(default_factory=list)
    limit_notes: list[str] = Field(default_factory=list)  # budget or time limit grown to fit the plan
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


class DefectType(StrEnum):
    vague_term = "vague_term"
    undefined_term = "undefined_term"
    missing_condition = "missing_condition"
    missing_actor = "missing_actor"
    missing_value_or_unit = "missing_value_or_unit"
    missing_boundary = "missing_boundary"
    missing_error_case = "missing_error_case"
    missing_reference = "missing_reference"
    placeholder = "placeholder"
    compound = "compound"
    design_detail = "design_detail"
    untestable = "untestable"
    unmeasurable = "unmeasurable"
    inconsistent_naming = "inconsistent_naming"
    contradiction = "contradiction"
    embedded_instruction = "embedded_instruction"
    other = "other"


ABSENCE_DEFECTS = {
    DefectType.missing_condition, DefectType.missing_actor, DefectType.missing_value_or_unit,
    DefectType.missing_boundary, DefectType.missing_error_case, DefectType.missing_reference,
}


class Impact(Strict):
    blocks_test_design: bool
    two_readings_differ_in_behaviour: bool
    affects_money_or_balance: bool
    affects_security_or_personal_data: bool
    contradicts_other_text: bool
    cosmetic_only: bool


class Severity(StrEnum):
    critical = "critical"
    major = "major"
    minor = "minor"


class FindingStatus(StrEnum):
    candidate = "candidate"
    grounded = "grounded"  # the quote is in the document; not (yet) verified
    confirmed = "confirmed"
    unverified = "unverified"
    refuted = "refuted"
    rejected = "rejected"  # failed the evidence gate


class VerifyOutcome(StrEnum):
    confirmed = "confirmed"
    refuted = "refuted"
    inconclusive = "inconclusive"
    refutation_rejected = "refutation_rejected"  # a refutation whose quote failed the evidence gate
    missing = "missing"  # the verifier gave no verdict for this finding
    failed = "failed"  # the verifier call failed


class Verification(Strict):
    """What the verifier said about a finding. Kept apart from `status`."""

    outcome: VerifyOutcome
    reason: str | None = None
    passage: Span | None = None  # the counter-passage (refuted) or the supporting one (confirmed)
    two_sided: bool = False  # a contradiction with both sides grounded


class FindingOrigin(StrEnum):
    review = "review"
    set_conflict = "set_conflict"
    set_gap = "set_gap"
    set_trace = "set_trace"
    set_issue = "set_issue"


class Finding(Strict):
    id: str
    scope: str  # "requirement" | "set"
    requirement_ids: list[str]
    criterion_id: str
    defect_type: DefectType
    evidence: list[Span]
    explanation: str
    consequence: str
    impact: Impact
    severity: Severity
    suggested_rewrite: str | None = None
    origin: FindingOrigin = FindingOrigin.review
    status: FindingStatus
    status_reason: str | None = None
    cross_place: bool = False  # the evidence lies outside the requirement's own text
    verify_reasons: list[str] = Field(default_factory=list)  # why step "verify" must look at it
    verification: Verification | None = None
    entity: str | None = None  # set conflict: the shared entity
    conditions: str | None = None  # set conflict: the shared conditions
    missing: str | None = None  # set gap: what the document never provides
    searched_scope: str | None = None  # set gap: where it was looked for

    @property
    def claims_contradiction(self) -> bool:
        return (self.origin == FindingOrigin.set_conflict or self.defect_type == DefectType.contradiction
                or self.impact.contradicts_other_text)


class CriterionStatus(StrEnum):
    violated = "violated"
    no_violation_found = "no_violation_found"
    not_assessable = "not_assessable"
    not_applicable = "not_applicable"
    unchecked = "unchecked"


class CriterionResult(Strict):
    requirement_id: str
    criterion_id: str
    status: CriterionStatus
    finding_ids: list[str] = Field(default_factory=list)
    missing_fact: str | None = None


class QuestionOption(Strict):
    answer: str
    outcome: str


class QuestionCandidate(Strict):
    requirement_id: str
    role: str
    text: str
    quote: str
    evidence: Span | None = None  # resolved by code; None if the quote is not in the document
    options: list[QuestionOption]


class RequirementReview(Strict):
    requirement_id: str
    checked: bool
    criterion_results: list[CriterionResult]
    finding_ids: list[str] = Field(default_factory=list)
    test_sketch: str | None = None
    no_test_reason: str | None = None
    question_candidates: list[QuestionCandidate] = Field(default_factory=list)


class RejectedFinding(Strict):
    requirement_id: str
    criterion_id: str
    quote: str
    reason: str


class ReviewResult(Strict):
    reviews: list[RequirementReview]
    findings: list[Finding]
    rejected: list[RejectedFinding] = Field(default_factory=list)
    rejected_findings: int = 0
    batches: int = 0
    degraded: list[str] = Field(default_factory=list)


class TraceLinkKind(StrEnum):
    goal = "goal"
    data_or_interface = "data_or_interface"
    acceptance = "acceptance"


class TraceLinkStatus(StrEnum):
    linked = "linked"  # the model named the passage and it passed the evidence gate
    unconfirmed = "unconfirmed"  # the model named a passage that failed the gate
    missing = "missing"  # broken link
    not_applicable = "not_applicable"
    unchecked = "unchecked"  # no trace row came back


class TraceLink(Strict):
    kind: TraceLinkKind
    status: TraceLinkStatus
    evidence: Span | None = None
    note: str | None = None


class TraceRow(Strict):
    requirement_id: str
    links: list[TraceLink]


class Comparison(Strict):
    topic: str
    requirement_ids: list[str]


class SetCriterionResult(Strict):
    criterion_id: str
    status: CriterionStatus
    finding_ids: list[str] = Field(default_factory=list)
    missing_fact: str | None = None


class RejectedSetFinding(Strict):
    kind: str  # conflict, gap, trace, issue
    criterion_id: str
    quotes: list[str]
    reason: str


class SetReviewResult(Strict):
    done: bool  # every set scope came back from the model
    findings: list[Finding]
    criterion_results: list[SetCriterionResult] = Field(default_factory=list)
    trace: list[TraceRow] = Field(default_factory=list)
    comparisons_attempted: list[Comparison] = Field(default_factory=list)
    scopes_unchecked: list[str] = Field(default_factory=list)
    rejected: list[RejectedSetFinding] = Field(default_factory=list)
    groups: int = 0
    degraded: list[str] = Field(default_factory=list)


class SeverityCounts(Strict):
    critical: int = 0
    major: int = 0
    minor: int = 0


class VerifyResult(Strict):
    done: bool  # every selected finding got a call that answered
    selected: list[str] = Field(default_factory=list)
    outcomes: dict[str, int] = Field(default_factory=dict)  # report-side only; never sent to a model
    before: SeverityCounts = Field(default_factory=SeverityCounts)  # open findings, before verification
    after: SeverityCounts = Field(default_factory=SeverityCounts)
    batches: int = 0
    degraded: list[str] = Field(default_factory=list)


class QuestionPriority(StrEnum):
    high = "high"
    medium = "medium"
    low = "low"


class Question(Strict):
    id: str  # stable: hash of evidence block ids and criterion group, suffixed on collision
    addressee_role: str  # Russian, for the report
    role_key: str | None = None  # the closed-list role, when known
    text: str
    evidence: list[Span]
    requirement_ids: list[str] = Field(default_factory=list)
    set_scope: bool = False  # concerns the set as a whole
    options: list[QuestionOption]
    why_it_matters: str | None = None
    unblocks: str | None = None  # the decision the answer unblocks
    finding_ids: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)  # candidate, finding or missing-fact ids it answers
    priority: QuestionPriority
    merged: bool = True  # False: a review candidate passed through without the merge call


class DroppedQuestion(Strict):
    sources: list[str]
    text: str
    reason: str


class QuestionsResult(Strict):
    questions: list[Question]
    dropped: list[DroppedQuestion] = Field(default_factory=list)
    candidates: int = 0  # review candidates with grounded evidence
    candidates_without_evidence: int = 0
    seeds: int = 0  # set findings, inconclusive verifications and missing facts offered to the call
    not_formed: list[str] = Field(default_factory=list)  # mandatory sources no question answers
    merge_call: bool = False  # the merge-and-sharpen call ran and answered
    degraded: list[str] = Field(default_factory=list)
