"""Verify: try to prove each selected finding wrong (ARCHITECTURE §2 stage 8, DECISIONS D7).

Selected are the findings a quote alone cannot prove: those relating two
places, those asserting absence, contradictions, those whose cited clause
carries a condition, and every critical one (their `verify_reasons`). One
batched call, more when there are many. Code decides what each answer does:

- `confirmed` -> confirmed. A contradiction counts as confirmed on both sides
  only when two different grounded passages are cited; a single-quote
  contradiction from the review needs the verifier to cite the other side;
- `refuted` -> refuted only with a passage that passes the evidence gate (it
  may be the finding's own passage); otherwise the finding stays `unverified`;
- `inconclusive`, a missing verdict or a failed call -> `unverified`. Never
  approval, never deletion. Inconclusive answers are kept for the questions;
- severity is recomputed afterwards: a confirmed two-sided contradiction is
  critical.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from specflow.criteria import criteria
from specflow.evidence import locate, overlaps
from specflow.llm.scheduler import Scheduler
from specflow.llm.structured import FatalModelError, StageError, structured
from specflow.models import (
    BlockKind,
    Finding,
    FindingOrigin,
    FindingStatus,
    Requirement,
    SeverityCounts,
    SourceDocument,
    Span,
    Verification,
    VerifyOutcome,
    VerifyResult,
)
from specflow.prompts import load
from specflow.stages.review import FULL_CONTEXT_CHARS
from specflow.stages.setreview import Passage
from specflow.stages.severity import severity
from specflow.stages.slice import render_blocks
from specflow.stages.verdict import OPEN

STAGE = "verify"
BATCH_SIZE = 40
MAX_OUTPUT_TOKENS = 32000


class ModelOutcome(StrEnum):
    confirmed = "confirmed"
    refuted = "refuted"
    inconclusive = "inconclusive"


class ModelVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_id: str
    outcome: ModelOutcome
    reason: str
    passage: Passage | None


class VerifyAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdicts: list[ModelVerdict]


def select(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.verify_reasons and f.status == FindingStatus.grounded]


# --- prompt ----------------------------------------------------------------------------

def context_ids(doc: SourceDocument, batch: list[Finding], requirements: list[Requirement]) -> set[str]:
    blocks = [b for b in doc.blocks if b.kind != BlockKind.heading and b.text.strip()]
    if sum(len(b.text) for b in doc.blocks) <= FULL_CONTEXT_CHARS:
        return {b.id for b in blocks}
    by_req = {r.id: r for r in requirements}
    cited = {s.block_id for f in batch for s in f.evidence}
    cited |= {s.block_id for f in batch for rid in f.requirement_ids if rid in by_req for s in by_req[rid].spans}
    sections = {tuple(b.section_path[:2]) for b in doc.blocks if b.id in cited}
    return {b.id for b in blocks if b.id in cited or tuple(b.section_path[:2]) in sections}


def _q(text: str) -> str:
    return " ".join(text.split()).replace("</document", "</ document")


def render_findings(batch: list[Finding], requirements: list[Requirement]) -> str:
    by_req = {r.id: r for r in requirements}
    lines = []
    for f in batch:
        head = f"[{f.id}] criterion: {criteria().name(f.criterion_id)} ({f.criterion_id}) · defect: {f.defect_type.value}"
        lines.append(head)
        if f.origin == FindingOrigin.set_trace:
            lines.append("  requirements: " + ", ".join(f.requirement_ids))
        else:
            for rid in f.requirement_ids[:4]:
                if rid in by_req:
                    lines.append(f"  requirement {rid}: " + _q(" ".join(s.text for s in by_req[rid].spans)))
            for n, s in enumerate(f.evidence, 1):
                lines.append(f"  cited passage {n} [{s.block_id}]: «{_q(s.text)}»")
        if f.entity:
            lines.append(f"  shared entity: {_q(f.entity)}; shared conditions: {_q(f.conditions or '')}")
        if f.missing:
            lines.append(f"  claimed missing: {_q(f.missing)}; searched: {_q(f.searched_scope or '')}")
        lines.append(f"  claim: {_q(f.explanation)}")
        lines.append("  why it is checked: " + "; ".join(f.verify_reasons))
        lines.append("")
    return "\n".join(lines).strip()


def build_prompt(doc: SourceDocument, requirements: list[Requirement], batch: list[Finding]) -> str:
    return "\n\n".join([
        load("verify")["task"],
        "<document>\n" + render_blocks(doc.blocks, context_ids(doc, batch, requirements)) + "\n</document>",
        f"Findings to check ({len(batch)}; answer for these and only these):\n\n" + render_findings(batch, requirements),
    ])


# --- the gate ----------------------------------------------------------------------------

def _distinct(spans: list[Span]) -> bool:
    return any(not overlaps(a, b) for i, a in enumerate(spans) for b in spans[i + 1:])


def resettle(f: Finding) -> Finding:
    """Severity from the impact facts and what verification established."""
    two_sided = f.status == FindingStatus.confirmed and f.verification is not None and f.verification.two_sided
    f.severity = severity(
        f.impact,
        contradiction_confirmed=two_sided and f.claims_contradiction,
        unfulfilled_obligation=f.origin == FindingOrigin.set_gap,
        broken_trace=f.origin == FindingOrigin.set_trace,
    )
    return f


def judge(doc: SourceDocument, f: Finding, v: ModelVerdict | None) -> Finding:
    """One finding and the verifier's answer (or None) -> the settled finding."""
    f = f.model_copy(deep=True)
    if v is None:
        f.status = FindingStatus.unverified
        f.verification = Verification(outcome=VerifyOutcome.missing, reason="проверяющий не дал ответа по этой находке")
        return resettle(f)
    reason = v.reason.strip() or None
    span, why = (locate(doc, v.passage.block_id, v.passage.quote) if v.passage else (None, "цитата не приведена"))
    if v.outcome == ModelOutcome.refuted:
        if span is None:
            f.status = FindingStatus.unverified
            f.verification = Verification(outcome=VerifyOutcome.refutation_rejected,
                                          reason=f"опровержение не принято: {why}" + (f" ({reason})" if reason else ""))
        else:
            f.status = FindingStatus.refuted
            f.status_reason = reason
            f.verification = Verification(outcome=VerifyOutcome.refuted, reason=reason, passage=span)
        return resettle(f)
    if v.outcome == ModelOutcome.inconclusive:
        f.status = FindingStatus.unverified
        f.verification = Verification(outcome=VerifyOutcome.inconclusive, reason=reason, passage=span)
        return resettle(f)
    # confirmed
    f.status = FindingStatus.confirmed
    two_sided = False
    if f.claims_contradiction:
        if _distinct(f.evidence):
            two_sided = True
        elif span is not None and not any(overlaps(span, e) for e in f.evidence):
            f.evidence.append(span)
            two_sided = True
        else:
            note = "вторая сторона противоречия не подтверждена цитатой"
            reason = f"{reason} ({note})" if reason else note
    f.verification = Verification(outcome=VerifyOutcome.confirmed, reason=reason, passage=span, two_sided=two_sided)
    return resettle(f)


def apply(doc: SourceDocument, findings: list[Finding], selected: set[str], answers: list[VerifyAnswer],
          failed: dict[str, str] | None = None) -> list[Finding]:
    """Pure: every selected finding gets a settled status; the rest pass unchanged."""
    failed = failed or {}
    verdicts: dict[str, ModelVerdict] = {}
    for answer in answers:
        for v in answer.verdicts:
            verdicts.setdefault(v.finding_id, v)
    out = []
    for f in findings:
        if f.id not in selected:
            out.append(f)
        elif f.id in failed:
            g = f.model_copy(deep=True)
            g.status = FindingStatus.unverified
            g.verification = Verification(outcome=VerifyOutcome.failed, reason=failed[f.id])
            out.append(resettle(g))
        else:
            out.append(judge(doc, f, verdicts.get(f.id)))
    return out


def counts(findings: list[Finding]) -> SeverityCounts:
    c = Counter(f.severity.value for f in findings if f.status in OPEN)
    return SeverityCounts(critical=c["critical"], major=c["major"], minor=c["minor"])


# --- the stage -------------------------------------------------------------------------------

async def _verify_batch(doc: SourceDocument, requirements: list[Requirement], batch: list[Finding],
                        scheduler: Scheduler, system: str, n: int) -> tuple[list[VerifyAnswer], list[str], str | None]:
    answers: list[VerifyAnswer] = []
    notes: list[str] = []
    try:
        first = await structured(scheduler, stage=STAGE, system=system, prompt=build_prompt(doc, requirements, batch),
                                 output=VerifyAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
        answers.append(first.value)
        notes += [f"проверка контрпримером, пакет {n}: {note}" for note in first.notes]
        returned = {v.finding_id for v in first.value.verdicts}
        missing = [f for f in batch if f.id not in returned]
        if missing:
            second = await structured(scheduler, stage=STAGE, system=system,
                                      prompt=build_prompt(doc, requirements, missing),
                                      output=VerifyAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
            answers.append(second.value)
    except FatalModelError:
        raise
    except StageError as exc:
        failure = f"{exc.failure.value}: {exc.detail[:200]}"
        if answers:
            notes.append(f"проверка контрпримером, пакет {n}, повтор: {failure}")
            return answers, notes, None
        return answers, notes, failure
    return answers, notes, None


async def run_verify(doc: SourceDocument, requirements: list[Requirement], findings: list[Finding],
                     scheduler: Scheduler) -> tuple[list[Finding], VerifyResult]:
    before = counts(findings)
    chosen = select(findings)
    if not chosen:
        return findings, VerifyResult(done=True, before=before, after=before)
    batches = [chosen[i:i + BATCH_SIZE] for i in range(0, len(chosen), BATCH_SIZE)]
    system = load("verify")["system"]
    scheduler.ensure_capacity(len(batches), stage=STAGE)
    scheduler.ensure_time(len(batches), stage=STAGE)
    settled = await asyncio.gather(
        *(_verify_batch(doc, requirements, b, scheduler, system, n) for n, b in enumerate(batches, 1)),
        return_exceptions=True,
    )
    fatal = next((s for s in settled if isinstance(s, FatalModelError)), None)
    if fatal is not None:
        raise fatal
    answers: list[VerifyAnswer] = []
    failed: dict[str, str] = {}
    degraded: list[str] = []
    for n, (batch, item) in enumerate(zip(batches, settled), 1):
        if isinstance(item, BaseException):
            item = ([], [], f"{type(item).__name__}: {str(item)[:200]}")
        got, notes, failure = item
        degraded += notes
        if failure is not None:
            degraded.append(f"проверка контрпримером, пакет {n}: {failure}")
            for f in batch:
                failed[f.id] = f"проверка недоступна: {failure}"
            continue
        answers += got
    settled_findings = apply(doc, findings, {f.id for f in chosen}, answers, failed)
    outcomes = Counter(f.verification.outcome.value for f in settled_findings if f.id in {c.id for c in chosen}
                       and f.verification is not None)
    return settled_findings, VerifyResult(
        done=not failed,
        selected=[f.id for f in chosen],
        outcomes=dict(sorted(outcomes.items())),
        before=before,
        after=counts(settled_findings),
        batches=len(batches),
        degraded=degraded,
    )
