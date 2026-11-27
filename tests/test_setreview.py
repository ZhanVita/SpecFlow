"""Set review and verification: gates, failure paths and the verdict, on the fake backend.

Neutral fixture text only: nothing from any document the agent is evaluated on.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from specflow.config import Settings
from specflow.engine.sequential import EXIT_CONFIG, EXIT_INCOMPLETE, EXIT_OK, run
from specflow.evidence import whole
from specflow.ingest.common import finalize
from specflow.ingest.markdown import parse_markdown
from specflow.llm.backends.fake import FakeBackend, ok
from specflow.llm.cache import CallCache
from specflow.llm.journal import Journal
from specflow.llm.port import AuthFailed, Transient
from specflow.llm.scheduler import Scheduler, SchedulerConfig
from specflow.llm.structured import FatalModelError
from specflow.models import (
    CriterionStatus,
    DocFormat,
    Finding,
    FindingOrigin,
    FindingStatus,
    Impact,
    Requirement,
    RequirementKind,
    Severity,
    SliceResult,
    SourceDocument,
    TraceLinkKind,
    TraceLinkStatus,
    VerdictDecision,
    VerifyOutcome,
)
from specflow.stages import setreview as sr
from specflow.stages import verify as vf
from specflow.stages.verdict import Coverage, decide

DOC = """# Orders

## Goals

Operators can stop an order before it leaves the warehouse.

## Rules

- The operator can cancel an order only if it has not been shipped.
- A cancelled order is refunded within 3 days after the cancellation.
- A cancelled order is refunded within 5 days after the cancellation.
- The cancellation reason is chosen from the list in the appendix.

## Acceptance

| Given | When | Then |
| --- | --- | --- |
| An order that is not shipped | The operator cancels it | The order status becomes cancelled |
"""


def make_doc(text=DOC) -> SourceDocument:
    return SourceDocument(path="x.md", name="x.md", sha256="0" * 64, size_bytes=1, format=DocFormat.markdown,
                          blocks=finalize(parse_markdown(text)))


DOCUMENT = make_doc()


def block(fragment, doc=DOCUMENT):
    return next(b for b in doc.blocks if fragment in b.text)


def reqs(doc=DOCUMENT) -> list[Requirement]:
    out = []
    for b in doc.blocks:
        if b.kind.value == "list_item":
            out.append(Requirement(id=f"R-{len(out) + 1:03d}", kind=RequirementKind.functional, spans=[whole(b)],
                                   summary="s", section_path=b.section_path))
    return out


REQS = reqs()
SLICE = SliceResult(requirements=REQS, dispositions=[])
NO_IMPACT = {"blocks_test_design": False, "two_readings_differ_in_behaviour": False, "affects_money_or_balance": False,
             "affects_security_or_personal_data": False, "cosmetic_only": False}


def passage(fragment, quote=None):
    found = next((b for b in DOCUMENT.blocks if fragment in b.text), DOCUMENT.blocks[-1])
    return {"block_id": found.id, "quote": quote or fragment}


def conflict(a="refunded within 3 days", b="refunded within 5 days", entity="срок возврата",
             conditions="заказ отменён", **impact):
    return {"entity": entity, "conditions": conditions, "side_a": passage(a), "side_b": passage(b),
            "explanation": "e", "consequence": "c", "suggested_rewrite": None, "impact": {**NO_IMPACT, **impact}}


def gap(fragment="chosen from the list in the appendix", searched="весь документ", missing="список причин"):
    return {"obligation": passage(fragment), "missing": missing, "searched_scope": searched, "explanation": "e",
            "consequence": "c", "suggested_rewrite": None, "impact": dict(NO_IMPACT)}


def links(goal="linked", data="not_applicable", acceptance="missing"):
    out = []
    for kind, status in (("goal", goal), ("data_or_interface", data), ("acceptance", acceptance)):
        p = passage("Operators can stop an order before it leaves the warehouse.") if status == "linked" else None
        out.append({"kind": kind, "status": status, "passage": p})
    return out


def trace_rows(ids, **kw):
    return [{"requirement_id": i, "links": links(**kw)} for i in ids]


def set_answer(conflicts=(), gaps=(), trace=None, issues=(), unchecked=(), ids=None):
    ids = ids or [r.id for r in REQS]
    return {"comparisons": [{"topic": "сроки возврата", "requirement_ids": ["R-002", "R-003", "R-404"]}],
            "conflicts": list(conflicts), "gaps": list(gaps),
            "trace": trace_rows(ids) if trace is None else trace, "issues": list(issues), "cannot_judge": [],
            "scopes_unchecked": list(unchecked)}


def gated(*answers, trace_ids=None):
    parsed = [sr.SetAnswer.model_validate(a) for a in answers]
    return sr.gate(DOCUMENT, REQS, parsed, trace_ids or [r.id for r in REQS])


def scheduler(backend):
    return Scheduler(backend, SchedulerConfig(concurrency=4), Journal(None), CallCache(None))


# --- set review gates ------------------------------------------------------------------

def test_conflict_with_both_sides_grounded_stands_and_names_its_requirements():
    g = gated(set_answer(conflicts=[conflict()]))
    assert not g.rejected
    findings = sr.number(DOCUMENT, REQS, g.drafts)
    (f,) = [f for f in findings if f.origin == FindingOrigin.set_conflict]
    assert f.id == "S-001" and f.scope == "set"
    assert [s.text for s in f.evidence] == ["refunded within 3 days", "refunded within 5 days"]
    assert f.requirement_ids == ["R-002", "R-003"]  # from where the quotes lie, not from the model
    assert f.entity == "срок возврата" and f.conditions == "заказ отменён"
    assert f.impact.contradicts_other_text and f.severity == Severity.major  # critical only after verification
    assert "утверждает противоречие" in f.verify_reasons


def test_conflict_citing_one_side_only_is_rejected():
    g = gated(set_answer(conflicts=[conflict(b="refunded within 9 days")]))
    assert not g.drafts
    (r,) = g.rejected
    assert r.kind == "conflict" and "только с одной стороны" in r.reason


def test_conflict_without_entity_or_with_one_passage_twice_is_rejected():
    g = gated(set_answer(conflicts=[conflict(entity=" "), conflict(b="refunded within 3 days")]))
    assert not g.drafts
    assert ["сущность" in g.rejected[0].reason, "один и тот же фрагмент" in g.rejected[1].reason] == [True, True]


def test_gap_needs_the_obligating_quote_and_the_searched_scope():
    g = gated(set_answer(gaps=[gap(), gap(searched=""), gap(fragment="chosen from the list in appendix B")]))
    assert len(g.drafts) == 1 and len(g.rejected) == 2
    f = [f for f in sr.number(DOCUMENT, REQS, g.drafts) if f.origin == FindingOrigin.set_gap][0]
    assert f.severity == Severity.major  # an unfulfilled obligation
    assert f.requirement_ids == ["R-004"] and f.searched_scope == "весь документ"
    assert "утверждает, что чего-то нет" in f.verify_reasons


def test_quote_moved_from_a_wrong_block_only_when_long_and_unique():
    wrong = {"block_id": block("Operators can stop").id, "quote": "refunded within 3 days after the cancellation"}
    short = {"block_id": block("Operators can stop").id, "quote": "refunded within 3"}
    c1 = {**conflict(), "side_a": wrong}
    c2 = {**conflict(), "side_a": short}
    g = gated(set_answer(conflicts=[c1, c2]))
    assert len(g.drafts) == 1 and "короткая цитата" in g.rejected[0].reason


def test_trace_links_are_gated_and_broken_ones_aggregated_per_kind():
    rows = trace_rows(["R-001", "R-002"]) + trace_rows(["R-003", "R-004"], acceptance="linked")
    rows[0]["links"][0]["passage"] = {"block_id": "b0001", "quote": "a goal that is not in the text"}
    g = gated(set_answer(trace=rows))
    assert g.trace["R-001"].links[0].status == TraceLinkStatus.unconfirmed  # failed gate: listed, not a defect
    assert g.trace["R-003"].links[2].status == TraceLinkStatus.linked
    drafts = sr.trace_drafts(REQS, g.trace)
    (d,) = drafts  # only the acceptance kind is broken, for two requirements
    findings = sr.number(DOCUMENT, REQS, drafts)
    assert findings[0].requirement_ids == ["R-001", "R-002"] and findings[0].severity == Severity.major
    assert findings[0].origin == FindingOrigin.set_trace and "критерий приёмки" in findings[0].explanation


def test_comparisons_are_recorded_with_known_ids_only():
    g = gated(set_answer())
    assert g.comparisons[0].requirement_ids == ["R-002", "R-003"]


# --- set review stage -----------------------------------------------------------------------

def trace_ids(request):
    return re.search(r"Trace these requirements \(\d+\): (.*)", request.prompt).group(1).split(", ")


def is_trace(request):
    return "Only the `trace` part" in request.prompt


def set_calls(main, trace=lambda ids: trace_rows(ids, acceptance="not_applicable")):
    """Script for set review: the main call answers from `main` in order; each
    trace call answers with `trace(ids)` for the ids it lists."""
    queue = list(main)

    def respond(request):
        if is_trace(request):
            return ok(set_answer(trace=trace(trace_ids(request))))
        entry = queue.pop(0)
        return entry(request) if callable(entry) else entry

    return [respond] * (len(queue) + 6)


def test_missing_trace_rows_get_one_repair_then_become_an_unchecked_scope():
    seen = []

    def trace(ids):
        seen.append(ids)
        return trace_rows(ids[:2] if len(seen) == 1 else ids[:1])

    backend = FakeBackend({"setreview": set_calls([ok(set_answer(trace=[]))], trace=trace)})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert len(backend.requests) == 3 and seen == [["R-001", "R-002", "R-003", "R-004"], ["R-003", "R-004"]]
    assert not result.done and any("трассировка" in s and "R-004" in s for s in result.scopes_unchecked)
    statuses = {r.criterion_id: r.status for r in result.criterion_results}
    assert statuses["traceable"] == CriterionStatus.unchecked
    assert statuses["set_consistent"] == CriterionStatus.no_violation_found
    assert statuses["set_feasible"] == CriterionStatus.not_assessable
    row = next(r for r in result.trace if r.requirement_id == "R-004")
    assert all(l.status == TraceLinkStatus.unchecked for l in row.links)


def test_failed_set_review_leaves_every_scope_unchecked_and_the_verdict_insufficient():
    backend = FakeBackend({"setreview": [ok("not json"), ok("still not json")]})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert not result.done and len(result.scopes_unchecked) == 4 and result.degraded
    coverage = Coverage(requirements=4, set_review_done=result.done, unchecked_set_scopes=result.scopes_unchecked)
    v = decide([], coverage)
    assert v.decision == VerdictDecision.insufficient and "проверен не целиком" in v.reasons[0]


def test_model_reported_unchecked_scope_counts():
    backend = FakeBackend({"setreview": set_calls([ok(set_answer(unchecked=[{"scope": "conflicts", "reason": "слишком много"}]))])})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert not result.done and result.scopes_unchecked == ["противоречия между требованиями — слишком много"]


def test_large_inventory_is_traced_in_groups_with_every_requirement_in_the_inventory(monkeypatch):
    monkeypatch.setattr(sr, "TRACE_GROUP", 2)
    backend = FakeBackend({"setreview": set_calls([ok(set_answer(trace=[]))], trace=trace_rows)})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert result.done and result.groups == 3  # the main call and two trace calls
    prompts = [r.prompt for r, _ in backend.requests]
    assert all("[R-001]" in p and "[R-004]" in p for p in prompts)  # the inventory is never split
    assert sorted(trace_ids(r) for r, _ in backend.requests if is_trace(r)) == [["R-001", "R-002"], ["R-003", "R-004"]]
    assert sum(is_trace(r) for r, _ in backend.requests) == 2
    main = [r.prompt for r, _ in backend.requests if not is_trace(r)]
    assert len(main) == 1 and "leave `trace` empty" in main[0] and "Trace these requirements (" not in main[0]


def test_trace_rows_from_the_main_call_and_findings_from_a_trace_call_are_ignored():
    stray = ok(set_answer(trace=trace_rows([r.id for r in REQS], acceptance="missing")))
    backend = FakeBackend({"setreview": set_calls([stray], trace=lambda ids: trace_rows(ids, acceptance="not_applicable"))})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert result.done and not [f for f in result.findings if f.origin == FindingOrigin.set_trace]


def test_failed_trace_call_leaves_only_the_trace_unchecked():
    def respond(request):
        if is_trace(request):
            return ok("not json")
        return ok(set_answer(trace=[], conflicts=[conflict()]))

    backend = FakeBackend({"setreview": [respond] * 4})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert not result.done and len(result.scopes_unchecked) == 1 and "трассировка" in result.scopes_unchecked[0]
    assert [f.origin for f in result.findings] == [FindingOrigin.set_conflict]


# --- verification ------------------------------------------------------------------------------

def impact(**kw):
    base = dict(blocks_test_design=False, two_readings_differ_in_behaviour=False, affects_money_or_balance=False,
                affects_security_or_personal_data=False, contradicts_other_text=False, cosmetic_only=False)
    base.update(kw)
    return Impact(**base)


def set_conflict_finding():
    g = gated(set_answer(conflicts=[conflict()]))
    return [f for f in sr.number(DOCUMENT, REQS, g.drafts) if f.origin == FindingOrigin.set_conflict][0]


def review_finding(fid="F-001", quote="refunded within 3 days", sev=Severity.major, **kw):
    b = block(quote)
    start = b.text.index(quote)
    from specflow.models import Span
    span = Span(block_id=b.id, start=start, end=start + len(quote), text=quote)
    return Finding(id=fid, scope="requirement", requirement_ids=["R-002"], criterion_id="unambiguous",
                   defect_type=kw.pop("defect", "vague_term"), evidence=[span], explanation="e", consequence="c",
                   impact=kw.pop("impact", impact()), severity=sev, status=FindingStatus.grounded,
                   verify_reasons=kw.pop("reasons", ["критичный"]))


def verdict(fid, outcome, quote=None, fragment=None):
    p = {"block_id": block(fragment or quote).id, "quote": quote} if quote else None
    return {"finding_id": fid, "outcome": outcome, "reason": "r", "passage": p}


def applied(findings, *verdicts, failed=None):
    answer = vf.VerifyAnswer.model_validate({"verdicts": list(verdicts)})
    return vf.apply(DOCUMENT, findings, {f.id for f in vf.select(findings)}, [answer], failed)


def test_confirmed_two_sided_conflict_becomes_critical():
    (f,) = applied([set_conflict_finding()], verdict("S-001", "confirmed"))
    assert f.status == FindingStatus.confirmed and f.verification.two_sided and f.severity == Severity.critical


def test_single_quote_contradiction_needs_the_other_side_to_become_critical():
    claim = review_finding(defect="contradiction", impact=impact(contradicts_other_text=True))
    (alone,) = applied([claim], verdict("F-001", "confirmed"))
    assert alone.status == FindingStatus.confirmed and not alone.verification.two_sided
    assert alone.severity == Severity.major and "вторая сторона" in alone.verification.reason
    (paired,) = applied([claim], verdict("F-001", "confirmed", quote="refunded within 5 days"))
    assert paired.verification.two_sided and paired.severity == Severity.critical
    assert [s.text for s in paired.evidence] == ["refunded within 3 days", "refunded within 5 days"]


def test_refutation_must_pass_the_evidence_gate():
    good, = applied([review_finding()], verdict("F-001", "refuted", quote="only if it has not been shipped"))
    assert good.status == FindingStatus.refuted and good.verification.passage.text == "only if it has not been shipped"
    own, = applied([review_finding()], verdict("F-001", "refuted", quote="refunded within 3 days"))
    assert own.status == FindingStatus.refuted  # the finding's own passage, read correctly
    bad, = applied([review_finding()], verdict("F-001", "refuted", quote="refunds are never late",
                                               fragment="refunded within 3 days"))
    assert bad.status == FindingStatus.unverified and bad.verification.outcome == VerifyOutcome.refutation_rejected
    bare, = applied([review_finding()], verdict("F-001", "refuted"))
    assert bare.status == FindingStatus.unverified


def test_missing_and_inconclusive_verdicts_leave_findings_unverified_and_kept():
    a, b, c = applied([review_finding("F-001"), review_finding("F-002"), review_finding("F-003", reasons=[])],
                      verdict("F-002", "inconclusive"), verdict("F-404", "confirmed"))
    assert a.status == FindingStatus.unverified and a.verification.outcome == VerifyOutcome.missing
    assert b.status == FindingStatus.unverified and b.verification.outcome == VerifyOutcome.inconclusive
    assert c.status == FindingStatus.grounded and c.verification is None  # not selected


def test_unverified_critical_keeps_the_verdict_insufficient():
    f, = applied([review_finding(sev=Severity.critical, impact=impact(blocks_test_design=True))],
                 verdict("F-001", "inconclusive"))
    assert f.severity == Severity.critical
    v = decide([f], Coverage(requirements=4, set_review_done=True))
    assert v.decision == VerdictDecision.insufficient
    assert "не подтвердила и не опровергла" in v.reasons[0] and "ещё не проверены" not in v.reasons[0]


def test_unavailable_verifier_leaves_findings_unverified_and_the_verdict_never_ready():
    minor = review_finding(sev=Severity.minor, defect="compound", reasons=["утверждает, что чего-то нет"])
    backend = FakeBackend({"verify": [Transient("down", status=503)] * 4})
    sched = Scheduler(backend, SchedulerConfig(base_delay_s=0, max_delay_s=0), Journal(None), CallCache(None))
    settled, result = asyncio.run(vf.run_verify(DOCUMENT, REQS, [minor], sched))
    (f,) = settled
    assert f.status == FindingStatus.unverified and f.verification.outcome == VerifyOutcome.failed
    assert not result.done and result.degraded
    v = decide(settled, Coverage(requirements=4, set_review_done=True, unverifiable_findings=[f.id]))
    assert v.decision == VerdictDecision.with_reservations
    assert v.reasons[0].startswith("Проверка контрпримером не выполнена")
    assert decide(settled, Coverage(requirements=4, set_review_done=True)).decision == VerdictDecision.ready


def test_verify_repairs_missing_verdicts_once_and_reports_counts():
    findings = [set_conflict_finding(), review_finding("F-001", impact=impact(two_readings_differ_in_behaviour=True))]
    first = ok({"verdicts": [verdict("S-001", "confirmed")]})
    second = ok({"verdicts": []})
    backend = FakeBackend({"verify": [first, second]})
    settled, result = asyncio.run(vf.run_verify(DOCUMENT, REQS, findings, scheduler(backend)))
    assert len(backend.requests) == 2 and "[F-001]" in backend.requests[1][0].prompt
    assert "[S-001]" not in backend.requests[1][0].prompt.split("Findings to check")[1]
    assert result.outcomes == {"confirmed": 1, "missing": 1}
    assert result.before.major == 2 and result.after.critical == 1 and result.after.major == 1


def test_fatal_error_in_verify_is_raised_after_all_batches_settle(monkeypatch):
    monkeypatch.setattr(vf, "BATCH_SIZE", 1)
    findings = [review_finding("F-001"), review_finding("F-002"), review_finding("F-003")]
    answer = lambda req: ok({"verdicts": [verdict(i, "confirmed") for i in re.findall(r"^\[(F-\d{3})\]", req.prompt, re.M)]})
    backend = FakeBackend({"verify": [AuthFailed("bad key", status=401), answer, answer]})
    with pytest.raises(FatalModelError):
        asyncio.run(vf.run_verify(DOCUMENT, REQS, findings, scheduler(backend)))
    assert len(backend.requests) == 3


# --- the whole run: four verdict states with set review in place --------------------------------

def slice_answer(doc=DOCUMENT):
    items = [b for b in doc.blocks if b.kind.value == "list_item"]
    return ok({
        "dispositions": [{"block_id": b.id, "status": "normative" if b in items else "supporting", "reason": "r"}
                         for b in doc.blocks if b.text.strip() and b.kind.value != "heading"],
        "requirements": [{"block_id": b.id, "quote": None, "source_id": None, "kind": "functional", "summary": "s"}
                         for b in items],
    })


def clean_review(request):
    batch = request.prompt.rsplit("Requirements to review (", 1)[1]
    ids = re.findall(r"^\[(R-\d{3})\]", batch, re.M)
    return ok({"reviews": [{"requirement_id": i, "findings": [], "cannot_judge": [], "not_applicable": [],
                            "test_sketch": "t", "no_test_reason": None, "questions": []} for i in ids]})


def answer_all(outcome):
    def respond(request):
        ids = re.findall(r"^\[([FS]-\d{3})\]", request.prompt.split("Findings to check", 1)[1], re.M)
        return ok({"verdicts": [verdict(i, outcome) for i in ids]})
    return respond


def full_trace(**kw):
    return set_answer(trace=trace_rows([r.id for r in REQS], acceptance="not_applicable", **kw))


def run_with(tmp_path, setreview, verify=(), questions=()):
    src = tmp_path / "spec.md"
    src.write_text(DOC, encoding="utf-8")
    backend = FakeBackend({"slice": [slice_answer()], "review": [globals()["clean_review"]],
                           "setreview": set_calls(setreview), "verify": list(verify), "questions": list(questions)})
    outcome = run(src, tmp_path / "r.md", Settings(run_dir=tmp_path / "runs", env={}), backend=backend)
    report = tmp_path / "r.md"
    return outcome, report.read_text(encoding="utf-8") if report.exists() else None, backend


def test_run_ready_when_the_set_has_no_defects(tmp_path):
    outcome, text, backend = run_with(tmp_path, [ok(full_trace())])
    assert outcome.exit_code == EXIT_OK and "**Можно начинать разработку и тестирование.**" in text
    assert "### Противоречия" in text and "Этап не выполнялся" not in text
    assert not any(r.stage == "verify" for r, _ in backend.requests)  # nothing to verify


def test_run_with_reservations_on_a_confirmed_gap(tmp_path):
    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "gaps": [gap()]})], [answer_all("confirmed")])
    assert outcome.exit_code == EXIT_OK and "**Можно начинать с оговорками.**" in text
    assert "Чего нет в документе: список причин. Где искали: весь документ." in text
    assert "S-001 · Существенный · Полнота набора** — подтверждён проверкой" in text


def test_run_blocked_by_a_confirmed_conflict_that_cites_both_sides(tmp_path):
    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "conflicts": [conflict()]})], [answer_all("confirmed")])
    assert outcome.exit_code == EXIT_OK and "**Начинать нельзя: есть блокеры.**" in text
    section4 = text.split("## 4.")[1].split("## 5.")[0]
    assert "Сторона А: «refunded within 3 days»" in section4 and "Сторона Б: «refunded within 5 days»" in section4
    assert "Общая сущность: срок возврата; общие условия: заказ отменён." in section4
    critical = text.split("**Критичные дефекты**")[1].split("## 6.")[0]
    assert "S-001" in critical and "подтверждён проверкой" in critical
    assert "Серьёзность до проверки | критичных 0, существенных 1" in text
    assert "Серьёзность после проверки | критичных 1, существенных 0" in text


def test_run_refuted_conflict_is_listed_and_does_not_block(tmp_path):
    refute = lambda req: ok({"verdicts": [verdict("S-001", "refuted", quote="only if it has not been shipped")]})
    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "conflicts": [conflict()]})], [refute])
    assert "**Можно начинать разработку и тестирование.**" in text
    assert "~~S-001~~" in text and "опровергнуто 1" in text


def test_run_insufficient_when_set_review_fails(tmp_path):
    outcome, text, _ = run_with(tmp_path, [ok("x"), ok("y")])
    assert outcome.exit_code == EXIT_INCOMPLETE and "**Недостаточно данных для вывода.**" in text
    assert "Набор требований проверен не целиком" in text and "**Не проверено:**" in text


def test_run_fatal_error_in_set_review_lets_the_review_finish(tmp_path):
    outcome, _, backend = run_with(tmp_path, [AuthFailed("bad key", status=401)])
    assert outcome.exit_code == EXIT_CONFIG and "bad key" in outcome.config_error
    assert any(r.stage == "review" for r, _ in backend.requests)  # the parallel review still ran


def test_report_json_carries_set_review_and_verification(tmp_path):
    import json

    run_with(tmp_path, [ok({**full_trace(), "conflicts": [conflict()]})], [answer_all("confirmed")])
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["set_review"]["findings"][0]["verification"]["outcome"] == "confirmed"
    assert data["verification"]["selected"] == ["S-001"]
    assert data["passport"]["verified_findings"] == 1 and data["passport"]["refuted_findings"] == 0
    assert {r["kind"] for r in [l for row in data["set_review"]["trace"] for l in row["links"]]} == {
        k.value for k in TraceLinkKind}


def test_a_confirmed_critical_decides_blocked_even_with_an_unsettled_one():
    confirmed, = applied([set_conflict_finding()], verdict("S-001", "confirmed"))
    open_one, = applied([review_finding("F-001", sev=Severity.critical, impact=impact(blocks_test_design=True))],
                        verdict("F-001", "inconclusive"))
    v = decide([confirmed, open_one], Coverage(requirements=4, set_review_done=True))
    assert v.decision == VerdictDecision.blocked
    assert v.reasons[0].startswith("Подтверждённых критичных дефектов: 1")
    assert any("не подтвердила и не опровергла" in r and "F-001" in r for r in v.reasons)


def test_coverage_gaps_still_outrank_a_confirmed_critical():
    confirmed, = applied([set_conflict_finding()], verdict("S-001", "confirmed"))
    v = decide([confirmed], Coverage(requirements=4, set_review_done=True, unchecked_requirements=["R-002"]))
    assert v.decision == VerdictDecision.insufficient


def test_summary_groups_critical_defects_under_the_task_classes(tmp_path):
    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "conflicts": [conflict()]})], [answer_all("confirmed")])
    summary = text.split("## 5.")[1].split("## 6.")[0]
    assert "*Противоречивые формулировки* — 1 находка в 1 месте:" in summary
    assert "Непроверяемые формулировки" not in summary


def test_main_call_cannot_mark_the_trace_unchecked():
    main = ok(set_answer(trace=[], unchecked=[{"scope": "trace", "reason": "трассировка собирается отдельно"}]))
    backend = FakeBackend({"setreview": set_calls([main])})
    result = asyncio.run(sr.run_setreview(DOCUMENT, SLICE, scheduler(backend)))
    assert result.done and result.scopes_unchecked == []


def test_visual_html_report_is_written_beside_the_markdown_and_is_deterministic(tmp_path):
    from specflow.engine.sequential import html_path

    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "conflicts": [conflict()]})], [answer_all("confirmed")])
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>") and '<meta name="color-scheme" content="light dark">' in page
    assert "Начинать нельзя: есть блокеры" in page and "Противоречивые формулировки" in page
    assert "Сторона А" in page and "refunded within 3 days" in page and "<script" not in page
    assert "Полный отчёт со всеми находками: <code>r.md</code>" in page

    import json
    from specflow.models import QuestionsResult, ReviewResult, RunPassport, SetReviewResult, SliceResult, Verdict
    from specflow.report.html import render_html

    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    args = (make_doc(), RunPassport.model_validate(data["passport"]), Verdict.model_validate(data["verdict"]),
            SliceResult.model_validate(data["slice"]), ReviewResult.model_validate(data["review"]),
            SetReviewResult.model_validate(data["set_review"]), None, QuestionsResult.model_validate(data["questions"]))
    assert render_html(*args, md_name="r.md") == render_html(*args, md_name="r.md")
    assert html_path(tmp_path / "x.html").name == "x.visual.html"


def test_visual_html_report_escapes_model_and_document_text(tmp_path):
    hostile = {**conflict(), "explanation": "<script>alert(1)</script> & <b>x</b>"}
    outcome, text, _ = run_with(tmp_path, [ok({**full_trace(), "conflicts": [hostile]})], [answer_all("confirmed")])
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;x&lt;/b&gt;" in page
    assert "<script" not in page and "<b>x</b>" not in page
