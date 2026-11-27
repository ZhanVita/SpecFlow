"""Questions: clarifying questions for the document's owners (ARCHITECTURE §7, DECISIONS D11).

Code collects the sources; one call merges and sharpens them; code gates
what comes back.

Sources:
- question candidates drafted by the review, with grounded evidence;
- open set conflicts and gaps (the set review's decisions to ask about);
- every inconclusive verification, except on trace findings (they describe
  the document's structure; a question about them is addressed to nobody);
- every criterion the review could not judge, with the concrete missing fact.

The call returns source ids, not quotes: a question's evidence is the union of
its sources' already grounded spans, so merging cannot lose or invent
evidence. Code then decides:

- the gate: evidence maps to a requirement or to the set; a role is named;
  at least two options with different, non-empty observable outcomes;
- coverage: a review candidate no accepted question answers passes through
  the gate on its own; a mandatory source (an inconclusive verification, a
  missing fact) no question answers is listed as "not formed";
- priority, from the linked findings and from facts the model states, mapped
  by code; the model never names a priority;
- ids: a stable hash of the evidence blocks and the criterion group, with a
  deterministic suffix when two questions share it. Never de-duplicated by id.

The call can be switched off; then, and when it fails, the review candidates
go through the same gate unmerged. A failure here never discards the review.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from specflow.criteria import criteria
from specflow.evidence import norm, overlaps
from specflow.llm.scheduler import Scheduler
from specflow.llm.structured import StageError, structured
from specflow.models import (
    BlockKind,
    CriterionStatus,
    DroppedQuestion,
    Finding,
    FindingOrigin,
    FindingStatus,
    Question,
    QuestionOption,
    QuestionPriority,
    QuestionsResult,
    Requirement,
    RequirementReview,
    Severity,
    SourceDocument,
    Span,
    VerifyOutcome,
)
from specflow.prompts import load
from specflow.stages.review import FULL_CONTEXT_CHARS
from specflow.stages.slice import render_blocks
from specflow.stages.verdict import OPEN

STAGE = "questions"
MAX_OUTPUT_TOKENS = 32000
SEED_SPANS = 3  # a trace finding names dozens of requirements; a question cites the first few


class Role(StrEnum):
    business_owner = "business_owner"
    business_analyst = "business_analyst"
    system_analyst = "system_analyst"
    architect = "architect"
    developer = "developer"
    tester = "tester"
    security = "security"
    operations = "operations"
    compliance = "compliance"


ROLE_RU = {
    Role.business_owner: "Владелец продукта (бизнес)",
    Role.business_analyst: "Бизнес-аналитик",
    Role.system_analyst: "Системный аналитик (интеграции и API)",
    Role.architect: "Архитектор",
    Role.developer: "Разработчик",
    Role.tester: "Тестировщик",
    Role.security: "Специалист по безопасности",
    Role.operations: "Эксплуатация и сопровождение",
    Role.compliance: "Юрист или комплаенс",
}
ROLE_ORDER = {r: i for i, r in enumerate(Role)}

# Free-text roles from the review, mapped onto the closed list. Checked in order.
ROLE_WORDS: list[tuple[str, Role]] = [
    (r"безопас|security|иб\b", Role.security),
    (r"юрист|юридич|комплаенс|compliance|регулят|legal", Role.compliance),
    (r"архитект|architect", Role.architect),
    (r"тест|qa\b|tester", Role.tester),
    (r"разработ|developer|программист", Role.developer),
    (r"эксплуат|сопровожд|devops|operations|поддержк", Role.operations),
    (r"(аналит|analyst).*(api|интеграц|систем)|(api|интеграц|систем).*(аналит|analyst)|system analyst", Role.system_analyst),
    (r"аналит|analyst", Role.business_analyst),
    (r"владел|owner|бизнес|business|заказчик|продукт", Role.business_owner),
]


def normalise_role(text: str) -> tuple[str, str | None]:
    low = text.strip().lower()
    for pattern, role in ROLE_WORDS:
        if re.search(pattern, low):
            return ROLE_RU[role], role.value
    return text.strip(), None


# --- sources ------------------------------------------------------------------------------

@dataclass
class Source:
    id: str
    kind: str  # candidate, finding, missing_fact
    spans: list[Span]
    requirement_ids: list[str]
    text: str  # what the source asks or claims
    mandatory: bool = False
    set_scope: bool = False
    role: str | None = None
    options: list[QuestionOption] = field(default_factory=list)
    finding_ids: list[str] = field(default_factory=list)
    criterion_ids: list[str] = field(default_factory=list)
    note: str | None = None  # why it is open (the verifier's reason)


@dataclass
class Sources:
    items: dict[str, Source] = field(default_factory=dict)
    candidates_without_evidence: int = 0

    @property
    def candidates(self) -> list[Source]:
        return [s for s in self.items.values() if s.kind == "candidate"]


def collect(requirements: list[Requirement], reviews: list[RequirementReview], findings: list[Finding]) -> Sources:
    """Every source, numbered in source order; code decides what is offered."""
    out = Sources()
    by_req = {r.id: r for r in requirements}
    by_finding = {f.id: f for f in findings}
    n_c = n_m = 0
    for review in reviews:
        own = [by_finding[i] for i in review.finding_ids if i in by_finding]
        for q in review.question_candidates:
            if q.evidence is None:
                out.candidates_without_evidence += 1
                continue
            n_c += 1
            linked = [f.id for f in own if f.status in OPEN and any(overlaps(q.evidence, e) for e in f.evidence)]
            out.items[f"C-{n_c:03d}"] = Source(
                id=f"C-{n_c:03d}", kind="candidate", spans=[q.evidence], requirement_ids=[q.requirement_id],
                text=q.text, role=q.role, options=list(q.options), finding_ids=linked,
                criterion_ids=[by_finding[i].criterion_id for i in linked],
            )
        req = by_req.get(review.requirement_id)
        for result in review.criterion_results:
            if result.status == CriterionStatus.not_assessable and result.missing_fact and req is not None:
                n_m += 1
                out.items[f"M-{n_m:03d}"] = Source(
                    id=f"M-{n_m:03d}", kind="missing_fact", spans=[req.spans[0]], requirement_ids=[req.id],
                    text=f"{criteria().name(result.criterion_id)}: {result.missing_fact}", mandatory=True,
                    criterion_ids=[result.criterion_id],
                )
    for f in findings:
        if f.status not in OPEN:
            continue
        if f.origin == FindingOrigin.set_trace:
            continue  # about the document's structure; questions about it are addressed to nobody (D11)
        inconclusive = f.verification is not None and f.verification.outcome == VerifyOutcome.inconclusive
        decision = f.origin in (FindingOrigin.set_conflict, FindingOrigin.set_gap)
        if not (inconclusive or decision):
            continue
        out.items[f.id] = Source(
            id=f.id, kind="finding", spans=f.evidence[:SEED_SPANS], requirement_ids=list(f.requirement_ids),
            text=f.explanation, mandatory=inconclusive, set_scope=f.scope == "set", finding_ids=[f.id],
            criterion_ids=[f.criterion_id], note=f.verification.reason if inconclusive and f.verification else None,
        )
    return out


# --- what the model returns -----------------------------------------------------------------

class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelOption(_M):
    answer: str
    outcome: str


class ModelQuestion(_M):
    sources: list[str]
    role: Role
    text: str
    options: list[ModelOption]
    why_it_matters: str
    unblocks: str
    blocks_acceptance_test: bool
    affects_money_or_balance: bool
    affects_security_or_personal_data: bool


class QuestionsAnswer(_M):
    questions: list[ModelQuestion]


def _q(text: str) -> str:
    return " ".join(text.split()).replace("</document", "</ document")


def render_sources(sources: Sources) -> str:
    lines = []
    for s in sources.items.values():
        head = f"[{s.id}] " + {"candidate": "question candidate", "finding": "finding", "missing_fact": "missing fact"}[s.kind]
        if s.requirement_ids:
            head += " · requirements " + ", ".join(s.requirement_ids[:6]) + ("…" if len(s.requirement_ids) > 6 else "")
        if s.set_scope:
            head += " · the set as a whole"
        lines.append(head)
        for sp in s.spans:
            lines.append(f"  passage [{sp.block_id}]: «{_q(sp.text)}»")
        lines.append(f"  {'asks' if s.kind == 'candidate' else 'says'}: {_q(s.text)}")
        if s.role:
            lines.append(f"  suggested role: {_q(s.role)}")
        for o in s.options:
            lines.append(f"  option: {_q(o.answer)} -> {_q(o.outcome)}")
        if s.note:
            lines.append(f"  open because: {_q(s.note)}")
        lines.append("")
    return "\n".join(lines).strip()


def build_prompt(doc: SourceDocument, sources: Sources) -> str:
    parts = [load("questions")["task"]]
    if sum(len(b.text) for b in doc.blocks) <= FULL_CONTEXT_CHARS:
        ids = {b.id for b in doc.blocks if b.kind != BlockKind.heading and b.text.strip()}
        parts.append("<document>\n" + render_blocks(doc.blocks, ids) + "\n</document>")
    parts.append(f"Sources ({len(sources.items)}):\n\n" + render_sources(sources))
    return "\n\n".join(parts)


# --- the gate ---------------------------------------------------------------------------------

@dataclass
class Draft:
    sources: list[str]
    role: str
    role_key: str | None
    text: str
    options: list[QuestionOption]
    why_it_matters: str | None = None
    unblocks: str | None = None
    blocks_acceptance_test: bool = False
    affects_money_or_balance: bool = False
    affects_security_or_personal_data: bool = False
    merged: bool = True


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", " ", norm(text).lower()).strip()


def check(draft: Draft, sources: Sources) -> str | None:
    """The documented gate. Returns the reason to drop, or None."""
    known = [i for i in draft.sources if i in sources.items]
    if not known:
        return "вопрос не опирается ни на один источник"
    spans = [sp for i in known for sp in sources.items[i].spans]
    if not spans:
        return "нет подтверждённого фрагмента документа"
    if not any(sources.items[i].requirement_ids or sources.items[i].set_scope for i in known):
        return "не привязан ни к требованию, ни к набору"
    if not draft.role.strip():
        return "не указан адресат"
    if not draft.text.strip():
        return "пустой вопрос"
    if len(draft.options) < 2:
        return "меньше двух вариантов ответа"
    answers = [_key(o.answer) for o in draft.options]
    outcomes = [_key(o.outcome) for o in draft.options]
    if any(not a for a in answers) or any(not o for o in outcomes):
        return "у варианта нет ответа или наблюдаемого результата"
    if len(set(answers)) < len(answers):
        return "варианты ответа повторяются"
    if len(set(outcomes)) < 2:
        return "варианты не ведут к разным наблюдаемым результатам"
    return None


def priority(draft: Draft, sources: Sources, findings: dict[str, Finding]) -> QuestionPriority:
    linked = [findings[f] for i in draft.sources if i in sources.items for f in sources.items[i].finding_ids
              if f in findings]
    open_linked = [f for f in linked if f.status in OPEN]
    inconclusive = [f for f in linked if f.verification is not None and f.verification.outcome == VerifyOutcome.inconclusive]
    if any(f.severity == Severity.critical for f in open_linked):
        return QuestionPriority.high
    if draft.blocks_acceptance_test and (draft.affects_money_or_balance or draft.affects_security_or_personal_data):
        return QuestionPriority.high
    if any(f.severity == Severity.major for f in open_linked) or inconclusive or draft.blocks_acceptance_test:
        return QuestionPriority.medium
    if any(sources.items[i].mandatory for i in draft.sources if i in sources.items):
        return QuestionPriority.medium
    return QuestionPriority.low


PRIORITY_ORDER = {QuestionPriority.high: 0, QuestionPriority.medium: 1, QuestionPriority.low: 2}


def _from_model(q: ModelQuestion) -> Draft:
    return Draft(
        sources=list(dict.fromkeys(q.sources)), role=ROLE_RU[q.role], role_key=q.role.value, text=q.text.strip(),
        options=[QuestionOption(answer=o.answer.strip(), outcome=o.outcome.strip()) for o in q.options],
        why_it_matters=q.why_it_matters.strip() or None, unblocks=q.unblocks.strip() or None,
        blocks_acceptance_test=q.blocks_acceptance_test, affects_money_or_balance=q.affects_money_or_balance,
        affects_security_or_personal_data=q.affects_security_or_personal_data,
    )


def _from_candidate(s: Source) -> Draft:
    role, key = normalise_role(s.role or "")
    return Draft(sources=[s.id], role=role, role_key=key, text=s.text.strip(), options=list(s.options), merged=False)


def gate(doc: SourceDocument, requirements: list[Requirement], findings: list[Finding], sources: Sources,
         answers: list[QuestionsAnswer]) -> tuple[list[Question], list[DroppedQuestion], list[str]]:
    """Pure: the model's questions (if any) and the sources in; gated, ranked, numbered questions out."""
    by_finding = {f.id: f for f in findings}
    accepted: list[Draft] = []
    dropped: list[DroppedQuestion] = []
    for answer in answers:
        for q in answer.questions:
            d = _from_model(q)
            why = check(d, sources)
            if why:
                dropped.append(DroppedQuestion(sources=d.sources, text=d.text, reason=why))
            else:
                accepted.append(d)
    covered = {i for d in accepted for i in d.sources}
    for s in sources.candidates:
        if s.id in covered:
            continue
        d = _from_candidate(s)
        why = check(d, sources)
        if why:
            dropped.append(DroppedQuestion(sources=d.sources, text=d.text, reason=why))
        else:
            accepted.append(d)
            covered.add(s.id)
    not_formed = [s.id for s in sources.items.values() if s.mandatory and s.id not in covered]
    return number(doc, requirements, sources, by_finding, accepted), dropped, not_formed


def number(doc: SourceDocument, requirements: list[Requirement], sources: Sources, findings: dict[str, Finding],
           drafts: list[Draft]) -> list[Question]:
    order = {b.id: i for i, b in enumerate(doc.blocks)}
    built = []
    for d in drafts:
        srcs = [sources.items[i] for i in d.sources if i in sources.items]
        spans: list[Span] = []
        for sp in (sp for s in srcs for sp in s.spans):
            if not any(sp == seen for seen in spans):
                spans.append(sp)
        spans.sort(key=lambda sp: (order[sp.block_id], sp.start, sp.end))
        req_ids = {i for s in srcs for i in s.requirement_ids}
        req_ids |= {r.id for r in requirements if any(overlaps(own, sp) for own in r.spans for sp in spans)}
        finding_ids = sorted({f for s in srcs for f in s.finding_ids})
        group = sorted({c for s in srcs for c in s.criterion_ids}) or ["set" if any(s.set_scope for s in srcs) else "requirement"]
        built.append((d, spans, [r.id for r in requirements if r.id in req_ids], finding_ids, group,
                      priority(d, sources, findings), any(s.set_scope for s in srcs)))
    built.sort(key=lambda t: (PRIORITY_ORDER[t[5]], order[t[1][0].block_id], t[1][0].start,
                              ROLE_ORDER.get(Role(t[0].role_key), 99) if t[0].role_key else 99, _key(t[0].text)))
    out: list[Question] = []
    used: dict[str, int] = {}
    for d, spans, req_ids, finding_ids, group, prio, set_scope in built:
        basis = ",".join(sorted({sp.block_id for sp in spans})) + "#" + "+".join(group)
        qid = "Q-" + hashlib.sha256(basis.encode()).hexdigest()[:6]
        used[qid] = used.get(qid, 0) + 1
        if used[qid] > 1:
            qid = f"{qid}-{used[qid]}"
        out.append(Question(
            id=qid, addressee_role=d.role, role_key=d.role_key, text=d.text, evidence=spans, requirement_ids=req_ids,
            set_scope=set_scope, options=d.options, why_it_matters=d.why_it_matters, unblocks=d.unblocks,
            finding_ids=finding_ids, sources=d.sources, priority=prio, merged=d.merged,
        ))
    return out


# --- the stage ---------------------------------------------------------------------------------

async def run_questions(doc: SourceDocument, requirements: list[Requirement], reviews: list[RequirementReview],
                        findings: list[Finding], scheduler: Scheduler, *, merge_call: bool = True) -> QuestionsResult:
    sources = collect(requirements, reviews, findings)
    answers: list[QuestionsAnswer] = []
    degraded: list[str] = []
    called = False
    if sources.items and merge_call:
        scheduler.ensure_capacity(1, stage=STAGE)
        scheduler.ensure_time(1, stage=STAGE)
        try:
            served = await structured(scheduler, stage=STAGE, system=load("questions")["system"],
                                      prompt=build_prompt(doc, sources), output=QuestionsAnswer,
                                      max_output_tokens=MAX_OUTPUT_TOKENS)
            answers.append(served.value)
            degraded += [f"вопросы: {note}" for note in served.notes]
            called = True
        except StageError as exc:  # FatalModelError too: the review is finished and must not be lost
            degraded.append(f"вопросы: объединение не выполнено ({exc.failure.value}: {exc.detail[:200]}); "
                            "вопросы из проверки требований даны без объединения")
    questions, dropped, not_formed = gate(doc, requirements, findings, sources, answers)
    return QuestionsResult(
        questions=questions, dropped=dropped, candidates=len(sources.candidates),
        candidates_without_evidence=sources.candidates_without_evidence,
        seeds=sum(1 for s in sources.items.values() if s.kind != "candidate"), not_formed=not_formed,
        merge_call=called, degraded=degraded,
    )
