"""Set review: the requirements as a whole (ISO/IEC/IEEE 29148 §5.2.6, IEEE 830 §4.3).

One call over the whole inventory and the document; when the inventory is
large, further calls only fill in the trace rows. The model proposes
conflicts, unfulfilled obligations, trace links and other set-level issues;
code decides what stands:

- every passage is a block id plus an exact quote and passes the evidence
  gate (exact in the cited block, or moved to the one block that holds a long
  quote);
- a conflict stands only with both sides grounded, as two different passages,
  and with the shared entity and conditions named; a one-sided conflict is
  rejected and listed;
- a gap stands only with the obligating passage grounded and the searched
  scope named;
- coverage is code's: one trace row per requirement id, else one repair, else
  that part of the trace is an unchecked scope; a failed call leaves its
  scopes unchecked, and an unchecked scope keeps the verdict "insufficient";
- which requirements a finding concerns is derived from where its passages
  lie, not from the ids the model names;
- broken trace links are aggregated into one finding per link kind;
- severity comes from the impact facts; a conflict is critical only after the
  verifier confirms it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from specflow.criteria import criteria
from specflow.evidence import locate, overlaps
from specflow.llm.scheduler import Scheduler
from specflow.llm.structured import FatalModelError, StageError, structured
from specflow.models import (
    ABSENCE_DEFECTS,
    Block,
    BlockKind,
    Comparison,
    CriterionStatus,
    DefectType,
    DispositionStatus,
    Finding,
    FindingOrigin,
    FindingStatus,
    Impact,
    RejectedSetFinding,
    Requirement,
    SetCriterionResult,
    SetReviewResult,
    Severity,
    SliceResult,
    SourceDocument,
    Span,
    TraceLink,
    TraceLinkKind,
    TraceLinkStatus,
    TraceRow,
)
from specflow.prompts import load
from specflow.stages.review import cited_sentence
from specflow.stages.severity import defect_class, severity
from specflow.stages.slice import markers, render_blocks

STAGE = "setreview"
MAX_OUTPUT_TOKENS = 32000
SET_CONTEXT_CHARS = 100000  # beyond this, supporting passages without markers are left out
TRACE_GROUP = 80  # trace rows asked for in one call
SECONDS_PER_CALL = 300.0  # one set-review call answers for the whole inventory; measured about 150 s

SCOPE_RU = {
    "conflicts": "противоречия между требованиями",
    "gaps": "невыполненные обязательства",
    "trace": "трассировка",
    "issues": "прочие свойства набора",
}
LINK_RU = {
    TraceLinkKind.goal: "цель → требование",
    TraceLinkKind.data_or_interface: "требование → данные или интерфейс",
    TraceLinkKind.acceptance: "требование → критерий приёмки",
}
LINK_CONSEQUENCE = {
    TraceLinkKind.goal: "Нельзя показать, какой цели служит требование, и решить, нужно ли оно при изменении целей.",
    TraceLinkKind.data_or_interface: "Разработчик не знает, какие данные или какой интерфейс нужны, и додумывает их сам.",
    TraceLinkKind.acceptance: "Тестировщик пишет приёмочный тест сам, и команда может по-разному понять, что значит «готово».",
}


class Scope(StrEnum):
    conflicts = "conflicts"
    gaps = "gaps"
    trace = "trace"
    issues = "issues"


SetCriterionId = StrEnum("SetCriterionId", {c.id: c.id for c in criteria().set_assessable})
IssueCriterionId = StrEnum(
    "IssueCriterionId", {c.id: c.id for c in criteria().set_assessable if c.scope == Scope.issues}
)


# --- what the model returns ----------------------------------------------------------

class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Passage(_M):
    block_id: str
    quote: str


class ModelImpact(_M):
    blocks_test_design: bool
    two_readings_differ_in_behaviour: bool
    affects_money_or_balance: bool
    affects_security_or_personal_data: bool
    cosmetic_only: bool


class ModelConflict(_M):
    entity: str
    conditions: str
    side_a: Passage
    side_b: Passage
    explanation: str
    consequence: str
    suggested_rewrite: str | None
    impact: ModelImpact


class ModelGap(_M):
    obligation: Passage
    missing: str
    searched_scope: str
    explanation: str
    consequence: str
    suggested_rewrite: str | None
    impact: ModelImpact


class ModelLinkStatus(StrEnum):
    linked = "linked"
    missing = "missing"
    not_applicable = "not_applicable"


class ModelLink(_M):
    kind: TraceLinkKind
    status: ModelLinkStatus
    passage: Passage | None


class ModelTraceRow(_M):
    requirement_id: str
    links: list[ModelLink]


class ModelIssue(_M):
    criterion: IssueCriterionId
    defect_type: DefectType
    passage: Passage
    explanation: str
    consequence: str
    suggested_rewrite: str | None
    impact: ModelImpact


class ModelCannotJudge(_M):
    criterion: SetCriterionId
    missing_fact: str


class ModelComparison(_M):
    topic: str
    requirement_ids: list[str]


class ModelUnchecked(_M):
    scope: Scope
    reason: str


class SetAnswer(_M):
    comparisons: list[ModelComparison]
    conflicts: list[ModelConflict]
    gaps: list[ModelGap]
    trace: list[ModelTraceRow]
    issues: list[ModelIssue]
    cannot_judge: list[ModelCannotJudge]
    scopes_unchecked: list[ModelUnchecked]


# --- prompt ------------------------------------------------------------------------

def context_blocks(doc: SourceDocument, sl: SliceResult) -> list[Block]:
    """The whole document while it fits; beyond that, supporting passages
    without normative markers are left out. Every requirement block stays."""
    if sum(len(b.text) for b in doc.blocks) <= SET_CONTEXT_CHARS:
        return doc.blocks
    status = {d.block_id: d.status for d in sl.dispositions}
    keep_status = {DispositionStatus.normative, DispositionStatus.uncertain}
    req_blocks = {s.block_id for r in sl.requirements for s in r.spans}
    return [
        b for b in doc.blocks
        if b.kind == BlockKind.heading or b.id in req_blocks or status.get(b.id) in keep_status
        or markers().found(b.text, b.kind)
    ]


def render_criteria() -> str:
    parts = []
    for c in criteria().set_assessable:
        parts.append(f"### {c.id} — {c.name} ({c.standard}); reported under `{c.scope}`\n{c.meaning}")
        parts += [f"- {q}" for q in c.checklist]
        parts.append("")
    parts.append("Defect types for issues: " + ", ".join(t.value for t in DefectType) + ".")
    return "\n".join(parts).strip()


def render_inventory(doc: SourceDocument, requirements: list[Requirement]) -> str:
    lines = []
    for r in requirements:
        head = f"[{r.id}] block {r.spans[0].block_id}"
        if r.source_id:
            head += f" · document id {r.source_id}"
        head += f" · {r.kind.value}"
        if r.section_path:
            head += " · section: " + " > ".join(r.section_path[-3:])
        lines.append(head)
        lines.append("  text: " + " ".join(s.text for s in r.spans).replace("</document", "</ document"))
    return "\n".join(lines)


def build_prompt(doc: SourceDocument, sl: SliceResult, trace_ids: list[str], *, trace_only: bool) -> str:
    """The same stable prefix for every call (task, criteria, document,
    inventory); the last part says what this call does: the set review without
    the trace, or the trace for the listed requirements only."""
    prompt = load("setreview")
    blocks = context_blocks(doc, sl)
    ids = {b.id for b in blocks if b.kind != BlockKind.heading and b.text.strip()}
    parts = [
        prompt["task"],
        "Set criteria:\n\n" + render_criteria(),
        "<document>\n" + render_blocks(blocks, ids) + "\n</document>",
        f"Requirement inventory ({len(sl.requirements)}):\n\n" + render_inventory(doc, sl.requirements),
    ]
    if trace_only:
        parts += [f"Trace these requirements ({len(trace_ids)}): " + ", ".join(trace_ids), prompt["trace_only"]]
    else:
        parts.append(prompt["no_trace"])
    return "\n\n".join(parts)


# --- the gates ---------------------------------------------------------------------

def requirements_at(requirements: list[Requirement], spans: list[Span]) -> list[str]:
    """The requirements whose text a passage overlaps, in inventory order."""
    return [r.id for r in requirements if any(overlaps(own, s) for own in r.spans for s in spans)]


def _impact(m: ModelImpact, *, contradicts: bool = False) -> Impact:
    return Impact(
        blocks_test_design=m.blocks_test_design,
        two_readings_differ_in_behaviour=m.two_readings_differ_in_behaviour,
        affects_money_or_balance=m.affects_money_or_balance,
        affects_security_or_personal_data=m.affects_security_or_personal_data,
        contradicts_other_text=contradicts,
        cosmetic_only=m.cosmetic_only,
    )


@dataclass
class SetDraft:
    origin: FindingOrigin
    criterion_id: str
    defect_type: DefectType
    spans: list[Span]
    explanation: str
    consequence: str
    suggested_rewrite: str | None
    impact: Impact
    entity: str | None = None
    conditions: str | None = None
    missing: str | None = None
    searched_scope: str | None = None


@dataclass
class SetGated:
    drafts: list[SetDraft] = field(default_factory=list)
    rejected: list[RejectedSetFinding] = field(default_factory=list)
    trace: dict[str, TraceRow] = field(default_factory=dict)
    comparisons: list[Comparison] = field(default_factory=list)
    cannot_judge: dict[str, str] = field(default_factory=dict)
    unchecked: dict[str, str] = field(default_factory=dict)  # scope -> reason, as the model said
    missing_trace: list[str] = field(default_factory=list)


def _criterion_for(scope: Scope) -> str:
    return next(c.id for c in criteria().set if c.scope == scope and c.assessability == "document")


def gate_conflict(doc: SourceDocument, c: ModelConflict) -> SetDraft | RejectedSetFinding:
    crit = _criterion_for(Scope.conflicts)
    quotes = [c.side_a.quote, c.side_b.quote]

    def reject(reason: str) -> RejectedSetFinding:
        return RejectedSetFinding(kind="conflict", criterion_id=crit, quotes=quotes, reason=reason)

    if not c.entity.strip() or not c.conditions.strip():
        return reject("не названы общая сущность и условия")
    a, why_a = locate(doc, c.side_a.block_id, c.side_a.quote)
    b, why_b = locate(doc, c.side_b.block_id, c.side_b.quote)
    if a is None or b is None:
        failed = "; ".join(f"{name}: {why}" for name, why in (("сторона А", why_a), ("сторона Б", why_b)) if why)
        return reject(f"противоречие подтверждено цитатой только с одной стороны или ни с одной ({failed})")
    if overlaps(a, b):
        return reject("обе стороны противоречия — один и тот же фрагмент")
    return SetDraft(FindingOrigin.set_conflict, crit, DefectType.contradiction, [a, b], c.explanation.strip(),
                    c.consequence.strip(), (c.suggested_rewrite or "").strip() or None,
                    _impact(c.impact, contradicts=True), entity=c.entity.strip(), conditions=c.conditions.strip())


def gate_gap(doc: SourceDocument, g: ModelGap) -> SetDraft | RejectedSetFinding:
    crit = _criterion_for(Scope.gaps)

    def reject(reason: str) -> RejectedSetFinding:
        return RejectedSetFinding(kind="gap", criterion_id=crit, quotes=[g.obligation.quote], reason=reason)

    if not g.missing.strip() or not g.searched_scope.strip():
        return reject("не сказано, чего не хватает и где это искали")
    span, why = locate(doc, g.obligation.block_id, g.obligation.quote)
    if span is None:
        return reject(f"цитата, создающая обязательство, не подтверждена: {why}")
    return SetDraft(FindingOrigin.set_gap, crit, DefectType.missing_reference, [span], g.explanation.strip(),
                    g.consequence.strip(), (g.suggested_rewrite or "").strip() or None, _impact(g.impact),
                    missing=g.missing.strip(), searched_scope=g.searched_scope.strip())


def gate_issue(doc: SourceDocument, i: ModelIssue) -> SetDraft | RejectedSetFinding:
    span, why = locate(doc, i.passage.block_id, i.passage.quote)
    if span is None:
        return RejectedSetFinding(kind="issue", criterion_id=i.criterion.value, quotes=[i.passage.quote],
                                  reason=why or "цитаты нет в документе")
    return SetDraft(FindingOrigin.set_issue, i.criterion.value, i.defect_type, [span], i.explanation.strip(),
                    i.consequence.strip(), (i.suggested_rewrite or "").strip() or None, _impact(i.impact))


def gate_trace(doc: SourceDocument, row: ModelTraceRow) -> TraceRow:
    links = []
    given = {}
    for link in row.links:
        given.setdefault(link.kind, link)
    for kind in TraceLinkKind:
        link = given.get(kind)
        if link is None:
            links.append(TraceLink(kind=kind, status=TraceLinkStatus.unchecked, note="модель не дала эту связь"))
        elif link.status == ModelLinkStatus.linked:
            if link.passage is None:
                links.append(TraceLink(kind=kind, status=TraceLinkStatus.unconfirmed, note="связь без цитаты"))
                continue
            span, why = locate(doc, link.passage.block_id, link.passage.quote)
            if span is None:
                links.append(TraceLink(kind=kind, status=TraceLinkStatus.unconfirmed, note=why))
            else:
                links.append(TraceLink(kind=kind, status=TraceLinkStatus.linked, evidence=span))
        elif link.status == ModelLinkStatus.missing:
            links.append(TraceLink(kind=kind, status=TraceLinkStatus.missing))
        else:
            links.append(TraceLink(kind=kind, status=TraceLinkStatus.not_applicable))
    return TraceRow(requirement_id=row.requirement_id, links=links)


def gate(doc: SourceDocument, requirements: list[Requirement], answers: list[SetAnswer],
         trace_ids: list[str]) -> SetGated:
    """Pure: the model's answers in, what stands out."""
    out = SetGated()
    known = {r.id for r in requirements}
    wanted = set(trace_ids)
    for answer in answers:
        for c in answer.conflicts:
            item = gate_conflict(doc, c)
            (out.rejected if isinstance(item, RejectedSetFinding) else out.drafts).append(item)
        for g in answer.gaps:
            item = gate_gap(doc, g)
            (out.rejected if isinstance(item, RejectedSetFinding) else out.drafts).append(item)
        for i in answer.issues:
            item = gate_issue(doc, i)
            (out.rejected if isinstance(item, RejectedSetFinding) else out.drafts).append(item)
        for row in answer.trace:
            if row.requirement_id in wanted and row.requirement_id not in out.trace:
                out.trace[row.requirement_id] = gate_trace(doc, row)
        for cmp in answer.comparisons:
            ids = [i for i in dict.fromkeys(cmp.requirement_ids) if i in known]
            if cmp.topic.strip():
                out.comparisons.append(Comparison(topic=cmp.topic.strip(), requirement_ids=ids))
        for cj in answer.cannot_judge:
            out.cannot_judge.setdefault(cj.criterion.value, cj.missing_fact.strip())
        for u in answer.scopes_unchecked:
            out.unchecked.setdefault(u.scope.value, u.reason.strip())
    out.missing_trace = [i for i in trace_ids if i not in out.trace]
    return out


# --- findings ----------------------------------------------------------------------

def verify_reasons(doc: SourceDocument, d: SetDraft, sev: Severity) -> list[str]:
    reasons = []
    if len(d.spans) > 1 and d.origin != FindingOrigin.set_trace:
        reasons.append("ссылается на другое место документа")
    if d.origin in (FindingOrigin.set_gap, FindingOrigin.set_trace) or d.defect_type in ABSENCE_DEFECTS:
        reasons.append("утверждает, что чего-то нет")
    if d.origin == FindingOrigin.set_conflict:
        reasons.append("утверждает противоречие")
    if sev == Severity.critical:
        reasons.append("критичный")
    if d.origin != FindingOrigin.set_trace and any(markers().condition.search(cited_sentence(doc, s)) for s in d.spans):
        reasons.append("в формулировке есть условие или исключение")
    return reasons


def trace_drafts(requirements: list[Requirement], rows: dict[str, TraceRow]) -> list[SetDraft]:
    """One finding per link kind that is missing for at least one requirement."""
    crit = _criterion_for(Scope.trace)
    out = []
    for kind in TraceLinkKind:
        broken = [r for r in requirements if r.id in rows
                  and any(l.kind == kind and l.status == TraceLinkStatus.missing for l in rows[r.id].links)]
        if not broken:
            continue
        ids = [r.id for r in broken]
        shown = ", ".join(ids[:12]) + ("…" if len(ids) > 12 else "")
        out.append(SetDraft(
            FindingOrigin.set_trace, crit, DefectType.missing_reference, [r.spans[0] for r in broken],
            f"Связь «{LINK_RU[kind]}» не найдена для требований: {len(ids)} ({shown}).",
            LINK_CONSEQUENCE[kind], None,
            Impact(blocks_test_design=False, two_readings_differ_in_behaviour=False, affects_money_or_balance=False,
                   affects_security_or_personal_data=False, contradicts_other_text=False, cosmetic_only=False),
            missing=LINK_RU[kind], searched_scope="весь документ",
        ))
    return out


ORIGIN_ORDER = {FindingOrigin.set_conflict: 0, FindingOrigin.set_gap: 1, FindingOrigin.set_issue: 2,
                FindingOrigin.set_trace: 3}


def number(doc: SourceDocument, requirements: list[Requirement], drafts: list[SetDraft]) -> list[Finding]:
    """Sort by source position, drop duplicates, then number S-001, S-002, ..."""
    order = {b.id: i for i, b in enumerate(doc.blocks)}

    def key(d: SetDraft):
        first = d.spans[0]
        return (ORIGIN_ORDER[d.origin] == 3, order[first.block_id], first.start, first.end, ORIGIN_ORDER[d.origin],
                d.criterion_id, tuple((s.block_id, s.start, s.end) for s in d.spans))

    findings: list[Finding] = []
    seen: set[tuple] = set()
    for d in sorted(drafts, key=key):
        spans = tuple(sorted((s.block_id, s.start, s.end) for s in d.spans))
        dedupe = (d.origin, d.criterion_id, spans)
        if dedupe in seen:
            continue
        seen.add(dedupe)
        normative = True  # every extracted requirement is normative; a set finding concerns the set
        sev = severity(d.impact, defect_class(d.criterion_id, d.defect_type, d.origin, d.impact),
                       defect_type=d.defect_type, normative=normative, trace=d.origin == FindingOrigin.set_trace)
        findings.append(Finding(
            id=f"S-{len(findings) + 1:03d}",
            scope="set",
            requirement_ids=requirements_at(requirements, d.spans),
            criterion_id=d.criterion_id,
            defect_type=d.defect_type,
            evidence=d.spans,
            explanation=d.explanation,
            consequence=d.consequence,
            impact=d.impact,
            severity=sev,
            suggested_rewrite=d.suggested_rewrite,
            origin=d.origin,
            status=FindingStatus.grounded,
            cross_place=len(d.spans) > 1,
            verify_reasons=verify_reasons(doc, d, sev),
            entity=d.entity,
            conditions=d.conditions,
            missing=d.missing,
            searched_scope=d.searched_scope,
        ))
    return findings


def criterion_results(findings: list[Finding], cannot_judge: dict[str, str],
                      unchecked_scopes: set[str]) -> list[SetCriterionResult]:
    out = []
    for c in criteria().set:
        ids = [f.id for f in findings if f.criterion_id == c.id]
        if c.assessability != "document":
            status, fact = CriterionStatus.not_assessable, None
        elif c.scope in unchecked_scopes:
            status, fact = CriterionStatus.unchecked, None
        elif ids:
            status, fact = CriterionStatus.violated, None
        elif c.id in cannot_judge:
            status, fact = CriterionStatus.not_assessable, cannot_judge[c.id]
        else:
            status, fact = CriterionStatus.no_violation_found, None
        out.append(SetCriterionResult(criterion_id=c.id, status=status, finding_ids=ids, missing_fact=fact))
    return out


# --- the stage -------------------------------------------------------------------------

def groups(requirements: list[Requirement], size: int | None = None) -> list[list[Requirement]]:
    size = size or TRACE_GROUP
    return [requirements[i:i + size] for i in range(0, len(requirements), size)] or [[]]


async def _call(doc: SourceDocument, sl: SliceResult, scheduler: Scheduler, system: str, group: list[Requirement],
                name: str, trace_only: bool) -> tuple[list[SetAnswer], list[str], str | None]:
    """One call's answers, notes, and the failure if the call failed. A trace
    call that leaves out requirements gets one repair for the missing ones."""
    ids = [r.id for r in group]
    answers: list[SetAnswer] = []
    notes: list[str] = []
    try:
        first = await structured(scheduler, stage=STAGE, system=system,
                                 prompt=build_prompt(doc, sl, ids, trace_only=trace_only),
                                 output=SetAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
        answers.append(first.value)
        notes += [f"проверка набора, {name}: {note}" for note in first.notes]
        returned = {row.requirement_id for row in first.value.trace}
        missing = [i for i in ids if i not in returned] if trace_only else []
        if missing:
            second = await structured(scheduler, stage=STAGE, system=system,
                                      prompt=build_prompt(doc, sl, missing, trace_only=True),
                                      output=SetAnswer, max_output_tokens=MAX_OUTPUT_TOKENS)
            answers.append(second.value)
    except FatalModelError:
        raise
    except StageError as exc:
        failure = f"{exc.failure.value}: {exc.detail[:200]}"
        if answers:  # the answer came; only the trace repair failed
            notes.append(f"проверка набора, {name}, повтор: {failure}")
            return answers, notes, None
        return answers, notes, failure
    return answers, notes, None


async def run_setreview(doc: SourceDocument, sl: SliceResult, scheduler: Scheduler) -> SetReviewResult:
    """The main call (conflicts, gaps, issues) and the trace calls run in
    parallel: the trace table is most of the output, and in one call it made
    set review the longest call of the run."""
    requirements = sl.requirements
    if not requirements:
        return SetReviewResult(done=True, findings=[], criterion_results=criterion_results([], {}, set()))
    system = load("setreview")["system"]
    trace_groups = groups(requirements)
    calls = [("основной вызов", [], False)] + [
        (f"трассировка {n}" if len(trace_groups) > 1 else "трассировка", g, True) for n, g in enumerate(trace_groups, 1)
    ]
    scheduler.ensure_capacity(len(calls), stage=STAGE)
    scheduler.ensure_time(len(calls), stage=STAGE, seconds_per_call=SECONDS_PER_CALL)
    settled = await asyncio.gather(
        *(_call(doc, sl, scheduler, system, g, name, trace_only=t) for name, g, t in calls),
        return_exceptions=True,
    )
    fatal = next((s for s in settled if isinstance(s, FatalModelError)), None)
    if fatal is not None:
        raise fatal

    answers: list[SetAnswer] = []
    degraded: list[str] = []
    unchecked: dict[str, str] = {}
    trace_ids: list[str] = []
    for (name, group, trace_only), item in zip(calls, settled):
        if isinstance(item, BaseException):
            item = ([], [], f"{type(item).__name__}: {str(item)[:200]}")
        got, notes, failure = item
        degraded += notes
        if failure is not None:
            degraded.append(f"проверка набора, {name}: {failure}")
            if not trace_only:
                for scope in (Scope.conflicts, Scope.gaps, Scope.issues):
                    unchecked[scope.value] = "ответ модели не получен"
            continue
        if trace_only:
            # only the trace part counts from a trace call
            answers += [a.model_copy(update={"conflicts": [], "gaps": [], "issues": [], "cannot_judge": [],
                                             "scopes_unchecked": [], "comparisons": []}) for a in got]
            trace_ids += [r.id for r in group]
        else:
            # the trace call owns the trace: the main call can neither fill it nor mark it unchecked
            answers += [a.model_copy(update={"trace": [], "scopes_unchecked": [
                u for u in a.scopes_unchecked if u.scope != Scope.trace]}) for a in got]

    gated = gate(doc, requirements, answers, trace_ids)
    for scope, reason in gated.unchecked.items():
        unchecked.setdefault(scope, reason or "модель сообщила, что не выполнила")
    rows = gated.trace
    untraced = [r.id for r in requirements if r.id not in rows]
    if untraced:
        shown = ", ".join(untraced[:12]) + ("…" if len(untraced) > 12 else "")
        unchecked.setdefault(Scope.trace.value, f"нет строк трассировки для {len(untraced)} требований ({shown})")
    for rid in untraced:
        rows[rid] = TraceRow(requirement_id=rid, links=[
            TraceLink(kind=k, status=TraceLinkStatus.unchecked) for k in TraceLinkKind])

    drafts = gated.drafts + trace_drafts(requirements, rows)
    findings = number(doc, requirements, drafts)
    scopes = [f"{SCOPE_RU[s]} — {unchecked[s]}" for s in Scope if s.value in unchecked]
    return SetReviewResult(
        done=not unchecked,
        findings=findings,
        criterion_results=criterion_results(findings, gated.cannot_judge, set(unchecked)),
        trace=[rows[r.id] for r in requirements],
        comparisons_attempted=gated.comparisons,
        scopes_unchecked=scopes,
        rejected=gated.rejected,
        groups=len(calls),
        degraded=degraded,
    )
