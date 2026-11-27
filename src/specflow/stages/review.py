"""Review: each requirement against the requirement-level criteria.

One call per batch of up to eight requirements, batches in parallel. The
model reports violations only, each with an exact quote and the impact facts;
code decides the rest:

- every requirement in a batch must come back; the missing ones get one
  repair request, then they are `unchecked`;
- a finding stands only if its quote is in the document (evidence gate). The
  requirement's own text is searched first; a quote found only elsewhere makes
  the finding cross-place, which sends it to verification;
- a criterion is `violated` only with a grounded finding; otherwise
  `no_violation_found`, unless the model named the missing fact
  (`not_assessable`) or said it does not apply;
- severity comes from the impact facts (stages/severity.py);
- findings are sorted by source position and criterion before de-duplication
  and numbering, so parallel batches cannot change the result.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from specflow.criteria import criteria
from specflow.evidence import RELOCATE_MIN_CHARS, norm, relocate, resolve, strip_decoration
from specflow.llm.scheduler import Scheduler
from specflow.llm.structured import FatalModelError, StageError, structured
from specflow.models import (
    ABSENCE_DEFECTS,
    Block,
    BlockKind,
    CriterionResult,
    CriterionStatus,
    DefectType,
    Finding,
    FindingOrigin,
    FindingStatus,
    Impact,
    QuestionCandidate,
    QuestionOption,
    RejectedFinding,
    Requirement,
    RequirementReview,
    ReviewResult,
    Severity,
    SourceDocument,
    Span,
)
from specflow.prompts import load
from specflow.stages.severity import defect_class, severity
from specflow.stages.slice import markers

STAGE = "review"
BATCH_SIZE = 8
MAX_OUTPUT_TOKENS = 32000
FULL_CONTEXT_CHARS = 60000  # beyond this, a batch sees its own sections and the outline

CriterionId = StrEnum("CriterionId", {c.id: c.id for c in criteria().assessable})


# --- what the model returns ----------------------------------------------------

class ModelFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion: CriterionId
    defect_type: DefectType
    quote: str
    explanation: str
    consequence: str
    suggested_rewrite: str | None
    blocks_test_design: bool
    two_readings_differ_in_behaviour: bool
    affects_money_or_balance: bool
    affects_security_or_personal_data: bool
    contradicts_other_text: bool
    cosmetic_only: bool


class CannotJudge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion: CriterionId
    missing_fact: str


class ModelOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str
    outcome: str


class ModelQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str
    text: str
    quote: str
    options: list[ModelOption]


class ModelReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    findings: list[ModelFinding]
    cannot_judge: list[CannotJudge]
    not_applicable: list[CriterionId]
    test_sketch: str | None
    no_test_reason: str | None
    questions: list[ModelQuestion]


class ReviewAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviews: list[ModelReview]


# --- batches and prompt -----------------------------------------------------------

def plan_batches(requirements: list[Requirement], size: int = BATCH_SIZE) -> list[list[Requirement]]:
    """Consecutive requirements, eight at most; statements cut from one block
    stay in one batch when that keeps the batch within one extra item."""
    batches: list[list[Requirement]] = []
    current: list[Requirement] = []
    for req in requirements:
        same_block = bool(current) and current[-1].spans[0].block_id == req.spans[0].block_id
        if len(current) >= size and not (same_block and len(current) < size + 1):
            batches.append(current)
            current = []
        current.append(req)
    if current:
        batches.append(current)
    return batches


def _safe(text: str) -> str:
    return re.sub(r"</\s*document", "</ document", text, flags=re.IGNORECASE)


def render_document(blocks: list[Block]) -> str:
    lines = []
    for b in blocks:
        text = _safe(b.text)
        if b.kind == BlockKind.heading:
            lines += ["", f"{'#' * min(b.level or 1, 6)} {text}", ""]
        elif b.kind == BlockKind.list_item:
            lines.append(f"- {text}")
        elif b.kind == BlockKind.table_row:
            lines.append(f"| {text} |")
        elif b.kind == BlockKind.code:
            lines += ["```", text, "```"]
        else:
            lines += [text, ""]
    return "\n".join(lines).strip()


def context_blocks(doc: SourceDocument, batch: list[Requirement]) -> list[Block]:
    total = sum(len(b.text) for b in doc.blocks)
    if total <= FULL_CONTEXT_CHARS:
        return doc.blocks
    for depth in (1, 2, 3, 4):
        keys = {tuple(r.section_path[:depth]) for r in batch}
        picked = [b for b in doc.blocks
                  if b.kind == BlockKind.heading or tuple(b.section_path[:depth]) in keys]
        if sum(len(b.text) for b in picked) <= FULL_CONTEXT_CHARS:
            return picked
    ids = {s.block_id for r in batch for s in r.spans}
    return [b for b in doc.blocks if b.kind == BlockKind.heading or b.id in ids]


def render_checklist() -> str:
    parts = []
    for c in criteria().assessable:
        parts.append(f"### {c.id} — {c.name} ({c.standard})\n{c.meaning}")
        parts += [f"- {q}" for q in c.checklist]
        parts.append("")
    parts.append("Defect types: " + ", ".join(t.value for t in DefectType) + ".")
    return "\n".join(parts).strip()


def render_batch(doc: SourceDocument, batch: list[Requirement]) -> str:
    by_id = {b.id: b for b in doc.blocks}
    lines = []
    for r in batch:
        block = by_id[r.spans[0].block_id]
        head = f"[{r.id}]"
        if r.source_id:
            head += f" document id {r.source_id}"
        head += f" · {r.kind.value}"
        if r.section_path:
            head += " · section: " + " > ".join(r.section_path[-3:])
        lines.append(head)
        if block.kind == BlockKind.table_row and block.header and block.row:
            lines.append("  table header: " + _safe(" | ".join(block.header)))
        lines.append("  text: " + _safe(" ".join(s.text for s in r.spans)))
        lines.append("")
    return "\n".join(lines).strip()


def build_prompt(doc: SourceDocument, batch: list[Requirement]) -> str:
    # Stable prefix first (task, checklist, document) so providers can cache it
    # across batches; the batch-specific part comes last.
    return "\n\n".join(
        [
            load("review")["task"],
            "Checklist:\n\n" + render_checklist(),
            "<document>\n" + render_document(context_blocks(doc, batch)) + "\n</document>",
            f"Requirements to review ({len(batch)}; review these and only these):\n\n" + render_batch(doc, batch),
        ]
    )


# --- the evidence gate -------------------------------------------------------------

@dataclass
class Ground:
    span: Span | None
    cross_place: bool
    reason: str | None = None


def ground(doc: SourceDocument, req: Requirement, quote: str) -> Ground:
    """Locate a finding's quote; a quote framed with our own rendering marks
    (the "- " of a list item, the pipes around a table row) is tried without
    them. The rest must still match exactly."""
    first = _ground(doc, req, quote)
    bare = strip_decoration(quote)
    if first.span is not None or bare == quote or not bare.strip():
        return first
    return _ground(doc, req, bare)


def _ground(doc: SourceDocument, req: Requirement, quote: str) -> Ground:
    """Inside the requirement first, then its block, then anywhere it is
    unique. Exact on normalised text only."""
    by_id = {b.id: b for b in doc.blocks}
    for own in req.spans:
        block = by_id[own.block_id]
        hit = resolve(block, quote)
        if hit is None:
            continue
        if hit.start >= own.start and hit.end <= own.end:
            return Ground(hit, cross_place=False)
        # Elsewhere in the same block (a sibling statement): search inside the
        # requirement's span before accepting the sibling occurrence.
        sub = Block.model_validate({**block.model_dump(), "text": block.text[own.start:own.end]})
        inner = resolve(sub, quote)
        if inner is not None:
            return Ground(
                Span(block_id=block.id, start=own.start + inner.start, end=own.start + inner.end,
                     text=block.text[own.start + inner.start:own.start + inner.end]),
                cross_place=False,
            )
        return Ground(hit, cross_place=True)
    moved = relocate(doc, quote)
    if moved is not None:
        return Ground(moved, cross_place=True)
    if len(norm(quote)) < RELOCATE_MIN_CHARS:
        found = sum(1 for b in doc.blocks if norm(quote) and norm(quote) in norm(b.text))
        if found:
            return Ground(None, cross_place=True, reason="короткая цитата вне требования не привязывается однозначно")
    return Ground(None, cross_place=False, reason="цитаты нет в документе")


def cited_sentence(doc: SourceDocument, span: Span) -> str:
    """The sentence (or table cell) around a quote: the clause D7 means."""
    block = next(b for b in doc.blocks if b.id == span.block_id)
    text = block.text
    stops = ".!?;\n|"
    start = max((text.rfind(ch, 0, span.start) for ch in stops), default=-1) + 1
    ends = [i for i in (text.find(ch, span.end) for ch in stops) if i >= 0]
    end = min(ends) if ends else len(text)
    return text[start:end]


def verify_reasons(doc: SourceDocument, req: Requirement, f: ModelFinding, g: Ground, sev: Severity) -> list[str]:
    reasons = []
    if g.cross_place:
        reasons.append("ссылается на другое место документа")
    if f.defect_type in ABSENCE_DEFECTS:
        reasons.append("утверждает, что чего-то нет")
    if f.contradicts_other_text or f.defect_type == DefectType.contradiction:
        reasons.append("утверждает противоречие")
    if sev == Severity.critical:
        reasons.append("критичный")
    if markers().condition.search(cited_sentence(doc, g.span)):
        reasons.append("в формулировке есть условие или исключение")
    return reasons


@dataclass
class Draft:
    req: Requirement
    finding: ModelFinding
    span: Span
    cross_place: bool
    severity: Severity
    reasons: list[str]


@dataclass
class GatedBatch:
    reviews: dict[str, RequirementReview] = field(default_factory=dict)
    drafts: list[Draft] = field(default_factory=list)
    rejected: list[RejectedFinding] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def gate(doc: SourceDocument, batch: list[Requirement], answers: list[ReviewAnswer]) -> GatedBatch:
    out = GatedBatch()
    wanted = {r.id: r for r in batch}
    seen: dict[str, ModelReview] = {}
    for answer in answers:
        for review in answer.reviews:
            if review.requirement_id in wanted and review.requirement_id not in seen:
                seen[review.requirement_id] = review

    for req in batch:
        review = seen.get(req.id)
        if review is None:
            out.missing.append(req.id)
            continue
        grounded: dict[str, int] = {}
        for f in review.findings:
            g = ground(doc, req, f.quote)
            if g.span is None:
                out.rejected.append(RejectedFinding(requirement_id=req.id, criterion_id=f.criterion.value,
                                                    quote=f.quote, reason=g.reason or "цитаты нет в документе"))
                continue
            impact = Impact(
                blocks_test_design=f.blocks_test_design,
                two_readings_differ_in_behaviour=f.two_readings_differ_in_behaviour,
                affects_money_or_balance=f.affects_money_or_balance,
                affects_security_or_personal_data=f.affects_security_or_personal_data,
                contradicts_other_text=f.contradicts_other_text,
                cosmetic_only=f.cosmetic_only,
            )
            sev = severity(impact, defect_class(f.criterion.value, f.defect_type, FindingOrigin.review, impact),
                           defect_type=f.defect_type)
            out.drafts.append(Draft(req, f, g.span, g.cross_place, sev, verify_reasons(doc, req, f, g, sev)))
            grounded[f.criterion.value] = grounded.get(f.criterion.value, 0) + 1

        not_judged = {c.criterion.value: c.missing_fact for c in review.cannot_judge}
        not_applicable = {c.value for c in review.not_applicable}
        results = []
        for c in criteria().requirement:
            if c.assessability != "document":
                status, fact = CriterionStatus.not_assessable, None
            elif grounded.get(c.id):
                status, fact = CriterionStatus.violated, None
            elif c.id in not_judged:
                status, fact = CriterionStatus.not_assessable, not_judged[c.id]
            elif c.id in not_applicable:
                status, fact = CriterionStatus.not_applicable, None
            else:
                status, fact = CriterionStatus.no_violation_found, None
            results.append(CriterionResult(requirement_id=req.id, criterion_id=c.id, status=status, missing_fact=fact))

        questions = []
        for q in review.questions:
            g = ground(doc, req, q.quote)
            questions.append(
                QuestionCandidate(
                    requirement_id=req.id, role=q.role.strip(), text=q.text.strip(), quote=q.quote,
                    evidence=g.span, options=[QuestionOption(answer=o.answer, outcome=o.outcome) for o in q.options],
                )
            )
        out.reviews[req.id] = RequirementReview(
            requirement_id=req.id, checked=True, criterion_results=results,
            test_sketch=review.test_sketch, no_test_reason=review.no_test_reason, question_candidates=questions,
        )
    return out


def unchecked_review(req: Requirement) -> RequirementReview:
    return RequirementReview(
        requirement_id=req.id,
        checked=False,
        criterion_results=[
            CriterionResult(requirement_id=req.id, criterion_id=c.id, status=CriterionStatus.unchecked)
            for c in criteria().requirement
        ],
    )


def number(doc: SourceDocument, requirements: list[Requirement], drafts: list[Draft]) -> list[Finding]:
    """Sort by source position and criterion, drop duplicates, then number."""
    block_order = {b.id: i for i, b in enumerate(doc.blocks)}
    req_order = {r.id: i for i, r in enumerate(requirements)}
    crit_order = {c.id: i for i, c in enumerate(criteria().requirement)}
    drafts = sorted(
        drafts,
        key=lambda d: (req_order[d.req.id], block_order[d.span.block_id], d.span.start, d.span.end,
                       crit_order[d.finding.criterion.value], d.finding.defect_type.value),
    )
    findings: list[Finding] = []
    seen: set[tuple] = set()
    for d in drafts:
        key = (d.req.id, d.finding.criterion.value, d.span.block_id, d.span.start, d.span.end)
        if key in seen:
            continue
        seen.add(key)
        f = d.finding
        findings.append(
            Finding(
                id=f"F-{len(findings) + 1:03d}",
                scope="requirement",
                requirement_ids=[d.req.id],
                criterion_id=f.criterion.value,
                defect_type=f.defect_type,
                evidence=[d.span],
                explanation=f.explanation.strip(),
                consequence=f.consequence.strip(),
                impact=Impact(
                    blocks_test_design=f.blocks_test_design,
                    two_readings_differ_in_behaviour=f.two_readings_differ_in_behaviour,
                    affects_money_or_balance=f.affects_money_or_balance,
                    affects_security_or_personal_data=f.affects_security_or_personal_data,
                    contradicts_other_text=f.contradicts_other_text,
                    cosmetic_only=f.cosmetic_only,
                ),
                severity=d.severity,
                suggested_rewrite=(f.suggested_rewrite or "").strip() or None,
                status=FindingStatus.grounded,
                cross_place=d.cross_place,
                verify_reasons=d.reasons,
            )
        )
    return findings


# --- the stage -----------------------------------------------------------------------

async def _review_batch(doc: SourceDocument, batch: list[Requirement], scheduler: Scheduler, system: str,
                        n: int) -> tuple[GatedBatch, list[str]]:
    degraded: list[str] = []
    answers: list[ReviewAnswer] = []
    try:
        first = await structured(scheduler, stage=STAGE, system=system, prompt=build_prompt(doc, batch),
                                 output=ReviewAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
        answers.append(first.value)
        degraded += [f"проверка, пакет {n}: {note}" for note in first.notes]
        returned = {r.requirement_id for r in first.value.reviews}
        missing = [r for r in batch if r.id not in returned]
        if missing:
            second = await structured(scheduler, stage=STAGE, system=system, prompt=build_prompt(doc, missing),
                                      output=ReviewAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
            answers.append(second.value)
    except FatalModelError:
        raise
    except StageError as exc:
        degraded.append(f"проверка, пакет {n}: {exc.failure.value}: {exc.detail[:200]}")
    return gate(doc, batch, answers), degraded


async def run_review(doc: SourceDocument, requirements: list[Requirement], scheduler: Scheduler) -> ReviewResult:
    if not requirements:
        return ReviewResult(reviews=[], findings=[])
    system = load("review")["system"]
    batches = plan_batches(requirements)
    scheduler.ensure_capacity(len(batches), stage=STAGE)
    scheduler.ensure_time(len(batches), stage=STAGE)
    settled = await asyncio.gather(
        *(_review_batch(doc, b, scheduler, system, n) for n, b in enumerate(batches, 1)), return_exceptions=True
    )
    fatal = next((s for s in settled if isinstance(s, FatalModelError)), None)
    if fatal is not None:
        raise fatal
    reviews: dict[str, RequirementReview] = {}
    drafts: list[Draft] = []
    rejected: list[RejectedFinding] = []
    degraded: list[str] = []
    for n, (batch, item) in enumerate(zip(batches, settled), 1):
        if isinstance(item, BaseException):
            degraded.append(f"проверка, пакет {n}: {type(item).__name__}: {str(item)[:200]}")
            continue
        gated, notes = item
        reviews.update(gated.reviews)
        drafts += gated.drafts
        rejected += gated.rejected
        degraded += notes
    ordered = [reviews.get(r.id) or unchecked_review(r) for r in requirements]
    findings = number(doc, requirements, drafts)
    by_req: dict[str, list[str]] = {}
    for f in findings:
        by_req.setdefault(f.requirement_ids[0], []).append(f.id)
    for review in ordered:
        review.finding_ids = by_req.get(review.requirement_id, [])
        for result in review.criterion_results:
            result.finding_ids = [
                f.id for f in findings if f.requirement_ids[0] == review.requirement_id and f.criterion_id == result.criterion_id
            ]
    return ReviewResult(reviews=ordered, findings=findings, rejected=rejected, rejected_findings=len(rejected),
                        batches=len(batches),
                        degraded=degraded)
