"""Review gates, severity and verdict, on neutral fixtures and the fake backend."""

from __future__ import annotations

import asyncio
import re

import pytest

from specflow.ingest.common import finalize
from specflow.ingest.markdown import parse_markdown
from specflow.llm.backends.fake import FakeBackend, ok
from specflow.llm.cache import CallCache
from specflow.llm.journal import Journal
from specflow.llm.port import AuthFailed
from specflow.llm.scheduler import Scheduler, SchedulerConfig
from specflow.llm.structured import FatalModelError
from specflow.models import (
    CriterionStatus,
    DocFormat,
    Finding,
    FindingStatus,
    Impact,
    Requirement,
    RequirementKind,
    Severity,
    SourceDocument,
    VerdictDecision,
)
from specflow.evidence import whole
from specflow.stages.review import ReviewAnswer, build_prompt, gate, number, plan_batches, run_review
from specflow.stages.severity import severity
from specflow.stages.verdict import Coverage, decide

DOC = """# Orders

- The operator can cancel an order only if it has not been shipped.
- Orders are archived after a reasonable time.
- The order list shows the newest orders first.

## Glossary

Shipped means handed to the carrier.
"""


def make_doc(text=DOC) -> SourceDocument:
    return SourceDocument(path="x.md", name="x.md", sha256="0" * 64, size_bytes=1, format=DocFormat.markdown,
                          blocks=finalize(parse_markdown(text)))


DOCUMENT = make_doc()


def reqs(doc=DOCUMENT) -> list[Requirement]:
    out = []
    for b in doc.blocks:
        if b.kind.value == "list_item":
            out.append(Requirement(id=f"R-{len(out) + 1:03d}", kind=RequirementKind.functional, spans=[whole(b)],
                                   summary="s", section_path=b.section_path))
    return out


REQS = reqs()


def finding(quote, criterion="unambiguous", defect="vague_term", **impact):
    base = dict(blocks_test_design=False, two_readings_differ_in_behaviour=False, affects_money_or_balance=False,
                affects_security_or_personal_data=False, contradicts_other_text=False, cosmetic_only=False)
    base.update(impact)
    return {"criterion": criterion, "defect_type": defect, "quote": quote, "explanation": "e", "consequence": "c",
            "suggested_rewrite": None, **base}


def review(rid, findings=(), cannot=(), na=(), test="t"):
    return {"requirement_id": rid, "findings": list(findings), "cannot_judge": list(cannot), "not_applicable": list(na),
            "test_sketch": test, "no_test_reason": None, "questions": []}


def answer(*reviews):
    return ReviewAnswer.model_validate({"reviews": list(reviews)})


# --- evidence gate and criterion results ----------------------------------------------

def test_grounded_local_finding_and_criterion_statuses():
    g = gate(DOCUMENT, REQS[:2], [answer(
        review("R-001"),
        review("R-002", [finding("a reasonable time", two_readings_differ_in_behaviour=True)],
               cannot=[{"criterion": "verifiable", "missing_fact": "срок хранения"}], na=["appropriate"]),
    )])
    assert not g.missing and not g.rejected
    (d,) = g.drafts
    assert d.span.text == "a reasonable time" and not d.cross_place and d.severity == Severity.major
    statuses = {r.criterion_id: r.status for r in g.reviews["R-002"].criterion_results}
    assert statuses["unambiguous"] == CriterionStatus.violated
    assert statuses["verifiable"] == CriterionStatus.not_assessable
    assert statuses["appropriate"] == CriterionStatus.not_applicable
    assert statuses["complete"] == CriterionStatus.no_violation_found
    assert statuses["necessary"] == CriterionStatus.not_assessable  # needs outside context, by code


def test_quote_not_in_document_is_rejected_and_does_not_make_a_violation():
    g = gate(DOCUMENT, REQS[:1], [answer(review("R-001", [finding("orders may be deleted at will")]))])
    assert len(g.rejected) == 1 and not g.drafts and g.rejected[0].requirement_id == "R-001"
    statuses = {r.criterion_id: r.status for r in g.reviews["R-001"].criterion_results}
    assert statuses["unambiguous"] == CriterionStatus.no_violation_found


def test_quote_from_elsewhere_is_cross_place_and_goes_to_verification():
    g = gate(DOCUMENT, REQS[:1], [answer(review("R-001", [
        finding("Shipped means handed to the carrier.", criterion="complete", defect="missing_condition")]))])
    (d,) = g.drafts
    assert d.cross_place and "ссылается на другое место документа" in d.reasons
    assert "утверждает, что чего-то нет" in d.reasons
    assert "в формулировке есть условие или исключение" not in d.reasons  # the cited sentence has none


def test_condition_marker_in_the_cited_clause_sends_a_local_finding_to_verification():
    g = gate(DOCUMENT, REQS[:1], [answer(review("R-001", [finding("only if it has not been shipped")]))])
    assert g.drafts[0].reasons == ["в формулировке есть условие или исключение"]


def test_undecided_blocks_keep_the_verdict_insufficient():
    assert decide([], full(undecided_blocks=["b0004"])).decision == VerdictDecision.insufficient


def test_missing_requirements_are_reported_for_repair():
    g = gate(DOCUMENT, REQS, [answer(review("R-001"), review("R-999"))])
    assert g.missing == ["R-002", "R-003"]


def test_findings_are_numbered_by_source_position_not_arrival():
    g = gate(DOCUMENT, REQS, [answer(
        review("R-003", [finding("newest orders first")]),
        review("R-001", [finding("only if it has not been shipped", criterion="complete", defect="missing_condition")]),
        review("R-002", [finding("a reasonable time"), finding("a reasonable time")]),  # duplicate dropped
    )])
    findings = number(DOCUMENT, REQS, g.drafts)
    assert [(f.id, f.requirement_ids[0]) for f in findings] == [("F-001", "R-001"), ("F-002", "R-002"), ("F-003", "R-003")]


def test_prompt_puts_the_stable_part_first_and_names_the_batch():
    prompt = build_prompt(DOCUMENT, REQS[1:2])
    assert prompt.index("<document>") < prompt.index("Requirements to review (1")
    assert "[R-002]" in prompt and "[R-001]" not in prompt.split("Requirements to review")[1]


def test_batches_are_consecutive_and_bounded():
    many = [REQS[0].model_copy(update={"id": f"R-{i:03d}"}) for i in range(1, 20)]
    sizes = [len(b) for b in plan_batches(many, size=8)]
    assert sum(sizes) == 19 and max(sizes) <= 9


# --- severity ---------------------------------------------------------------------

def impact(**kw):
    base = dict(blocks_test_design=False, two_readings_differ_in_behaviour=False, affects_money_or_balance=False,
                affects_security_or_personal_data=False, contradicts_other_text=False, cosmetic_only=False)
    base.update(kw)
    return Impact(**base)


from specflow.models import DefectType, FindingOrigin  # noqa: E402
from specflow.stages.severity import DefectClass, defect_class  # noqa: E402

C, U, I, O = DefectClass.contradictory, DefectClass.unverifiable, DefectClass.incomplete, DefectClass.other


@pytest.mark.parametrize("criterion, defect, origin, facts, expected", [
    ("unambiguous", "contradiction", "review", {}, C),
    ("set_consistent", "other", "set_conflict", {}, C),
    ("complete", "missing_value_or_unit", "review", {"contradicts_other_text": True}, C),
    ("verifiable", "other", "review", {}, U),
    ("unambiguous", "vague_term", "review", {}, U),
    ("complete", "other", "review", {}, I),
    ("unambiguous", "placeholder", "review", {}, I),
    ("set_complete", "missing_reference", "set_gap", {}, I),
    ("singular", "compound", "review", {}, O),
    ("appropriate", "design_detail", "review", {}, O),
])
def test_defect_class_is_set_by_code_from_criterion_and_defect_type(criterion, defect, origin, facts, expected):
    assert defect_class(criterion, DefectType(defect), FindingOrigin(origin), impact(**facts)) == expected


@pytest.mark.parametrize("klass, facts, kw, expected", [
    # critical: the README's three classes, behind our gate
    (C, {"contradicts_other_text": True}, {"contradiction_confirmed": True}, Severity.critical),
    (U, {"blocks_test_design": True}, {}, Severity.critical),
    (I, {"blocks_test_design": True}, {}, Severity.critical),
    # not critical
    (C, {"contradicts_other_text": True}, {}, Severity.major),  # unconfirmed contradiction
    (O, {"blocks_test_design": True}, {}, Severity.major),  # ambiguity is not in the README's critical list
    (O, {"two_readings_differ_in_behaviour": True, "affects_money_or_balance": True}, {}, Severity.major),
    (I, {"blocks_test_design": True}, {"trace": True}, Severity.major),
    (I, {"blocks_test_design": True}, {"normative": False}, Severity.major),
    (U, {}, {}, Severity.major),
    (I, {}, {}, Severity.major),
    (O, {}, {"defect_type": DefectType.design_detail}, Severity.major),
    (O, {}, {"defect_type": DefectType.embedded_instruction}, Severity.major),
    (O, {}, {}, Severity.minor),
    (U, {"cosmetic_only": True, "blocks_test_design": True}, {}, Severity.minor),
])
def test_severity_table(klass, facts, kw, expected):
    assert severity(impact(**facts), klass, **kw) == expected


# --- verdict ----------------------------------------------------------------------

def make_finding(sev, status=FindingStatus.grounded, verify=()):
    span = whole(DOCUMENT.blocks[1])
    return Finding(id="F-001", scope="requirement", requirement_ids=["R-001"], criterion_id="complete",
                   defect_type="other", evidence=[span], explanation="e", consequence="c", impact=impact(),
                   severity=sev, status=status, verify_reasons=list(verify))


def full(**kw):
    return Coverage(requirements=3, set_review_done=True, **kw)


def test_verdict_insufficient_without_set_review_or_with_unchecked_requirements():
    assert decide([], Coverage(requirements=3)).decision == VerdictDecision.insufficient
    assert decide([], full(unchecked_requirements=["R-002"])).decision == VerdictDecision.insufficient
    assert decide([], full(unreadable_pages=[2])).decision == VerdictDecision.insufficient


def test_verdict_insufficient_while_a_critical_is_unverified():
    f = make_finding(Severity.critical, verify=["критичный"])
    assert decide([f], full()).decision == VerdictDecision.insufficient


def test_verdict_blocked_by_a_confirmed_critical():
    f = make_finding(Severity.critical, status=FindingStatus.confirmed, verify=["критичный"])
    v = decide([f], full())
    assert v.decision == VerdictDecision.blocked and v.fix_first


def test_verdict_with_reservations_and_ready():
    assert decide([make_finding(Severity.major)], full()).decision == VerdictDecision.with_reservations
    assert decide([], full(high_priority_open_questions=1)).decision == VerdictDecision.with_reservations
    assert decide([make_finding(Severity.minor)], full()).decision == VerdictDecision.ready
    refuted = make_finding(Severity.critical, status=FindingStatus.refuted)
    assert decide([refuted], full()).decision == VerdictDecision.ready


# --- the stage ------------------------------------------------------------------------

def respond_by_ids(request):
    """Answer for exactly the requirements named in the batch part of the prompt."""
    batch = request.prompt.rsplit("Requirements to review (", 1)[1]
    ids = re.findall(r"^\[(R-\d{3})\]", batch, re.M)
    return ok({"reviews": [review(i, [finding("a reasonable time")] if i == "R-002" else []) for i in ids]})


def scheduler(backend):
    return Scheduler(backend, SchedulerConfig(concurrency=4, reserved={}), Journal(None), CallCache(None))


def test_run_review_in_parallel_batches_is_deterministic():
    many_doc = make_doc("# A\n\n" + "\n".join(f"- Item {i} is kept for a reasonable time." for i in range(1, 21)) + "\n")
    many = reqs(many_doc)

    def responder(request):
        batch = request.prompt.rsplit("Requirements to review (", 1)[1]
        ids = re.findall(r"^\[(R-\d{3})\]", batch, re.M)
        return ok({"reviews": [review(i, [finding("a reasonable time")]) for i in ids]})

    backend = FakeBackend({"review": [responder] * 3})
    result = asyncio.run(run_review(many_doc, many, scheduler(backend)))
    assert result.batches == 3 and all(r.checked for r in result.reviews)
    assert [f.requirement_ids[0] for f in result.findings] == [r.id for r in many]
    assert [f.id for f in result.findings] == [f"F-{i:03d}" for i in range(1, 21)]


def test_run_review_repairs_then_marks_unchecked():
    partial = ok({"reviews": [review("R-001")]})
    still = ok({"reviews": [review("R-002")]})
    backend = FakeBackend({"review": [partial, still]})
    result = asyncio.run(run_review(DOCUMENT, REQS, scheduler(backend)))
    checked = {r.requirement_id: r.checked for r in result.reviews}
    assert checked == {"R-001": True, "R-002": True, "R-003": False}
    assert len(backend.requests) == 2


def test_fatal_error_is_raised_after_all_batches_settle():
    many_doc = make_doc("# A\n\n" + "\n".join(f"- Item {i} is kept." for i in range(1, 18)) + "\n")
    backend = FakeBackend({"review": [AuthFailed("bad key", status=401), respond_by_ids, respond_by_ids]})
    with pytest.raises(FatalModelError):
        asyncio.run(run_review(many_doc, reqs(many_doc), scheduler(backend)))
    assert len(backend.requests) == 3  # the other batches still ran to the end


def test_section_three_escapes_text_and_lists_rejected_findings(tmp_path):
    from specflow.config import Settings
    from specflow.engine.sequential import run

    src = tmp_path / "api.md"
    src.write_text("# API\n\n- The call GET /items/<id> returns the item within a reasonable time.\n", encoding="utf-8")
    slice_answer = ok({"dispositions": [{"block_id": "b0002", "status": "normative", "reason": "r"}],
                       "requirements": [{"block_id": "b0002", "quote": None, "source_id": None, "kind": "interface",
                                         "summary": "s"}]})
    review_answer = ok({"reviews": [review("R-001", [
        finding("a reasonable time", two_readings_differ_in_behaviour=True),
        finding("returns <b>bold</b> data", criterion="complete"),
    ])]})
    backend = FakeBackend({"slice": [slice_answer], "review": [review_answer]})
    run(src, tmp_path / "r.md", Settings(run_dir=tmp_path / "runs", env={}), backend=backend)
    text = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "/items/&lt;id&gt;" in text and "<id>" not in text
    assert "F-001 · Существенный · Однозначность" in text
    assert "Отклонено находок без подтверждения в тексте: 1" in text and "&lt;b&gt;bold&lt;/b&gt;" in text


def test_long_document_with_one_title_sends_only_the_batch_sections():
    from specflow.stages import review as module

    parts = ["# Title"]
    for n in range(1, 4):
        parts.append(f"## Part {n}")
        parts += [f"- Part {n} rule {i}: " + "word " * 40 for i in range(30)]
    doc = make_doc("\n\n".join(parts) + "\n")
    batch = [r for r in reqs(doc) if r.section_path == ["Title", "Part 2"]][:3]
    original = module.FULL_CONTEXT_CHARS
    module.FULL_CONTEXT_CHARS = 12000
    try:
        picked = module.context_blocks(doc, batch)
    finally:
        module.FULL_CONTEXT_CHARS = original
    texts = " ".join(b.text for b in picked)
    assert "Part 2 rule" in texts and "Part 1 rule" not in texts and "Part 3 rule" not in texts


def test_quote_framed_with_rendering_marks_is_grounded_but_altered_text_is_not():
    doc = make_doc("| Field | Rule |\n| - | - |\n| size | at most 10 MB |\n")
    row = [b for b in doc.blocks if b.row == 1][0]
    req = Requirement(id="R-001", kind=RequirementKind.data, spans=[whole(row)], summary="s")
    from specflow.stages.review import ground

    assert ground(doc, req, "| size | at most 10 MB |").span.text == "size | at most 10 MB"
    assert ground(doc, req, "- at most 10 MB").span.text == "at most 10 MB"
    assert ground(doc, req, "| size | at most 20 MB |").span is None
