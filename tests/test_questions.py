"""Questions: sources, the code gate, priority, ids and the fallback, on the fake backend.

Neutral fixture text only: nothing from any document the agent is evaluated on.
"""

from __future__ import annotations

import asyncio
import json
import re

from test_setreview import (
    DOC,
    DOCUMENT,
    REQS,
    block,
    clean_review,
    conflict,
    full_trace,
    impact,
    review_finding,
    run_with,
    scheduler,
)

from specflow.llm.backends.fake import FakeBackend, ok
from specflow.llm.port import QuotaExhausted
from specflow.models import (
    CriterionResult,
    CriterionStatus,
    FindingStatus,
    QuestionCandidate,
    QuestionOption,
    QuestionPriority,
    RequirementReview,
    Severity,
    Span,
    Verification,
    VerifyOutcome,
)
from specflow.stages import questions as qs


def span(quote):
    b = block(quote)
    start = b.text.index(quote)
    return Span(block_id=b.id, start=start, end=start + len(quote), text=quote)


def candidate(rid, quote, text="Какой срок?", role="Аналитик", outcomes=("тест ждёт 3 дня", "тест ждёт 5 дней"),
              grounded=True):
    return QuestionCandidate(
        requirement_id=rid, role=role, text=text, quote=quote, evidence=span(quote) if grounded else None,
        options=[QuestionOption(answer=f"вариант {i}", outcome=o) for i, o in enumerate(outcomes, 1)])


def review(rid, candidates=(), missing=None, finding_ids=()):
    results = [CriterionResult(requirement_id=rid, criterion_id="complete", status=CriterionStatus.not_assessable,
                               missing_fact=missing)] if missing else []
    return RequirementReview(requirement_id=rid, checked=True, criterion_results=results,
                             question_candidates=list(candidates), finding_ids=list(finding_ids))


REVIEWS = [
    review("R-002", [candidate("R-002", "refunded within 3 days"), candidate("R-002", "not in text", grounded=False)]),
    review("R-003", [candidate("R-003", "refunded within 5 days", role="аналитик API")]),
    review("R-004", missing="перечень причин отмены"),
]


def model_q(sources, outcomes=("статус 3 дня", "статус 5 дней"), role="business_owner", **facts):
    base = {"blocks_acceptance_test": False, "affects_money_or_balance": False,
            "affects_security_or_personal_data": False}
    base.update(facts)
    return {"sources": list(sources), "role": role, "text": "Какой срок возврата действует?",
            "options": [{"answer": f"ответ {i}", "outcome": o} for i, o in enumerate(outcomes, 1)],
            "why_it_matters": "w", "unblocks": "u", **base}


def answer(*questions):
    return qs.QuestionsAnswer.model_validate({"questions": list(questions)})


def gate(findings=(), *answers, reviews=REVIEWS):
    sources = qs.collect(REQS, reviews, list(findings))
    return sources, qs.gate(DOCUMENT, REQS, list(findings), sources, list(answers))


# --- sources ------------------------------------------------------------------------------

def test_sources_are_collected_by_code():
    inconclusive = review_finding("F-001")
    inconclusive.status = FindingStatus.unverified
    inconclusive.verification = Verification(outcome=VerifyOutcome.inconclusive, reason="нужен владелец")
    refuted = review_finding("F-002")
    refuted.status = FindingStatus.refuted
    sources = qs.collect(REQS, REVIEWS, [inconclusive, refuted])
    assert list(sources.items) == ["C-001", "C-002", "M-001", "F-001"]
    assert sources.candidates_without_evidence == 1
    assert sources.items["M-001"].mandatory and sources.items["M-001"].spans[0].text.startswith("The cancellation")
    assert sources.items["F-001"].mandatory and sources.items["F-001"].note == "нужен владелец"


def test_open_set_conflicts_are_offered_as_sources():
    from test_setreview import set_conflict_finding

    s = set_conflict_finding()
    sources = qs.collect(REQS, [], [s])
    assert sources.items["S-001"].set_scope and not sources.items["S-001"].mandatory
    assert len(sources.items["S-001"].spans) == 2


# --- the gate -------------------------------------------------------------------------------

def test_merged_question_inherits_the_evidence_of_its_sources():
    _, (questions, dropped, not_formed) = gate((), answer(model_q(["C-001", "C-002"])))
    (q,) = questions
    assert [sp.text for sp in q.evidence] == ["refunded within 3 days", "refunded within 5 days"]
    assert q.requirement_ids == ["R-002", "R-003"] and q.sources == ["C-001", "C-002"] and q.merged
    assert q.addressee_role == "Владелец продукта (бизнес)"
    assert not_formed == ["M-001"]  # the missing fact got no question


def test_uncovered_candidates_pass_through_unmerged_with_a_normalised_role():
    _, (questions, _, _) = gate((), answer())
    assert sorted(q.sources[0] for q in questions) == ["C-001", "C-002"]
    roles = {q.sources[0]: q.addressee_role for q in questions}
    assert roles == {"C-001": "Бизнес-аналитик", "C-002": "Системный аналитик (интеграции и API)"}
    assert not any(q.merged for q in questions)


def test_gate_drops_questions_without_two_different_outcomes_or_a_known_source():
    _, (questions, dropped, _) = gate((), answer(
        model_q(["C-001"], outcomes=("тест ждёт 3 дня",)),
        model_q(["C-002"], outcomes=("Тест ждёт 3 дня.", "тест ждёт 3 дня")),
        model_q(["C-404"]),
    ))
    reasons = [d.reason for d in dropped]
    assert reasons == ["меньше двух вариантов ответа", "варианты не ведут к разным наблюдаемым результатам",
                       "вопрос не опирается ни на один источник"]
    assert sorted(q.sources[0] for q in questions) == ["C-001", "C-002"]  # their candidates still get through


def test_a_candidate_with_one_option_is_dropped_and_counted():
    bad = review("R-002", [candidate("R-002", "refunded within 3 days", outcomes=("одно",))])
    _, (questions, dropped, _) = gate((), answer(), reviews=[bad])
    assert not questions and dropped[0].reason == "меньше двух вариантов ответа"


def test_mandatory_inconclusive_finding_without_a_question_is_listed():
    f = review_finding("F-001")
    f.status = FindingStatus.unverified
    f.verification = Verification(outcome=VerifyOutcome.inconclusive, reason="r")
    _, (_, _, not_formed) = gate([f], answer(model_q(["C-001", "C-002", "M-001"])), reviews=REVIEWS)
    assert not_formed == ["F-001"]


# --- priority and ids ---------------------------------------------------------------------------

def test_priority_comes_from_linked_findings_and_stated_facts():
    critical = review_finding("F-001", sev=Severity.critical)
    critical.status = FindingStatus.unverified
    critical.verification = Verification(outcome=VerifyOutcome.inconclusive, reason="r")
    sources = qs.collect(REQS, REVIEWS, [critical])
    by = {critical.id: critical}

    def prio(src, **facts):
        d = qs._from_model(qs.ModelQuestion.model_validate(model_q(src, **facts)))
        return qs.priority(d, sources, by)

    assert prio(["F-001"]) == QuestionPriority.high
    assert prio(["C-002"], blocks_acceptance_test=True, affects_money_or_balance=True) == QuestionPriority.high
    assert prio(["C-002"], blocks_acceptance_test=True) == QuestionPriority.medium
    assert prio(["M-001"]) == QuestionPriority.medium
    assert prio(["C-002"]) == QuestionPriority.low


def test_ids_are_stable_and_collisions_get_a_suffix_not_a_merge():
    same_block = review("R-002", [candidate("R-002", "refunded within 3 days", text="Первый?"),
                                  candidate("R-002", "within 3 days after", text="Второй?")])
    _, (first, _, _) = gate((), answer(), reviews=[same_block])
    _, (again, _, _) = gate((), answer(), reviews=[same_block])
    assert [q.id for q in first] == [q.id for q in again]
    assert len(first) == 2 and first[1].id == first[0].id + "-2"
    assert re.fullmatch(r"Q-[0-9a-f]{6}", first[0].id)


# --- the stage --------------------------------------------------------------------------------------

def test_failed_merge_call_falls_back_to_the_candidates():
    backend = FakeBackend({"questions": [ok("not json"), ok("still not")]})
    result = asyncio.run(qs.run_questions(DOCUMENT, REQS, REVIEWS, [], scheduler(backend)))
    assert not result.merge_call and result.degraded and len(result.questions) == 2
    assert result.not_formed == ["M-001"] and result.candidates_without_evidence == 1


def test_fatal_error_on_the_questions_call_does_not_stop_the_run():
    backend = FakeBackend({"questions": [QuotaExhausted("no credit", status=429)]})
    result = asyncio.run(qs.run_questions(DOCUMENT, REQS, REVIEWS, [], scheduler(backend)))
    assert not result.merge_call and "объединение не выполнено" in result.degraded[0] and len(result.questions) == 2


def test_call_switched_off_or_nothing_to_ask_makes_no_request():
    backend = FakeBackend()
    off = asyncio.run(qs.run_questions(DOCUMENT, REQS, REVIEWS, [], scheduler(backend), merge_call=False))
    empty = asyncio.run(qs.run_questions(DOCUMENT, REQS, [], [], scheduler(backend)))
    assert not backend.requests and len(off.questions) == 2 and not off.degraded and empty.questions == []


def test_prompt_lists_sources_with_their_passages():
    sources = qs.collect(REQS, REVIEWS, [])
    prompt = qs.build_prompt(DOCUMENT, sources)
    assert "[C-001] question candidate · requirements R-002" in prompt
    assert f"passage [{block('refunded within 3 days').id}]: «refunded within 3 days»" in prompt
    assert "[M-001] missing fact" in prompt and "<document>" in prompt


# --- the whole run --------------------------------------------------------------------------------

def review_with_question(request):
    batch = request.prompt.rsplit("Requirements to review (", 1)[1]
    ids = re.findall(r"^\[(R-\d{3})\]", batch, re.M)
    q = {"role": "Владелец продукта", "text": "Сколько дней?", "quote": "refunded within 3 days",
         "options": [{"answer": "3", "outcome": "тест ждёт 3 дня"}, {"answer": "5", "outcome": "тест ждёт 5 дней"}]}
    return ok({"reviews": [{"requirement_id": i, "findings": [], "cannot_judge": [], "not_applicable": [],
                            "test_sketch": "t", "no_test_reason": None, "questions": [q] if i == "R-002" else []}
                           for i in ids]})


def test_run_high_priority_question_keeps_a_clean_set_from_ready(tmp_path, monkeypatch):
    import test_setreview

    monkeypatch.setattr(test_setreview, "clean_review", review_with_question)
    merged = ok({"questions": [model_q(["C-001"], blocks_acceptance_test=True, affects_money_or_balance=True)]})
    outcome, text, backend = run_with(tmp_path, [ok(full_trace())], questions=[merged])
    assert "**Можно начинать с оговорками.**" in text and "Открытых вопросов высокого приоритета: 1." in text
    assert "## 7. Вопросы для уточнения" in text and "— раздел 7." in text
    section7 = text.split("## 7.")[1]
    assert "### Владелец продукта (бизнес)" in section7 and "высокий приоритет" in section7
    assert "1. ответ 1 → статус 3 дня" in section7
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    (q,) = data["questions"]["questions"]
    assert q["sources"] == ["C-001"] and q["requirement_ids"] == ["R-002"] and q["evidence"][0]["block_id"]


def test_run_without_any_source_asks_nothing(tmp_path):
    outcome, text, backend = run_with(tmp_path, [ok(full_trace())])
    assert not any(r.stage == "questions" for r, _ in backend.requests)
    assert "Вопросов нет: проверка не нашла" in text and "**Можно начинать разработку и тестирование.**" in text


def test_run_failed_questions_call_keeps_report_exit_code_and_verdict(tmp_path, monkeypatch):
    import test_setreview
    from specflow.engine.sequential import EXIT_OK

    monkeypatch.setattr(test_setreview, "clean_review", review_with_question)
    outcome, text, _ = run_with(tmp_path, [ok(full_trace())], questions=[ok("x"), ok("y")])
    assert outcome.exit_code == EXIT_OK and "**Можно начинать разработку и тестирование.**" in text
    assert "без объединения, поэтому возможны близкие повторы" in text and "### Бизнес-аналитик" not in text
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["questions"]["merge_call"] is False and len(data["questions"]["questions"]) == 1
    assert any(s.startswith("вопросы: объединение не выполнено") for s in data["passport"]["degraded_stages"])


def test_question_call_can_be_switched_off_in_settings(tmp_path):
    from specflow.config import load_settings

    env = tmp_path / ".env"
    env.write_text("SPECFLOW_QUESTION_CALL=0", encoding="utf-8")
    assert load_settings(env).question_call is False
    env.write_text("", encoding="utf-8")
    assert load_settings(env).question_call is True


# --- duplicates and trace findings ---------------------------------------------------------------

def test_trace_findings_are_not_question_sources():
    from test_setreview import gated, set_answer, trace_rows
    from specflow.stages import setreview as sr

    g = gated(set_answer(trace=trace_rows([r.id for r in REQS])))
    trace = [f for f in sr.number(DOCUMENT, REQS, sr.trace_drafts(REQS, g.trace))]
    trace[0].status = FindingStatus.unverified
    trace[0].verification = Verification(outcome=VerifyOutcome.inconclusive, reason="r")
    assert trace[0].id not in qs.collect(REQS, [], trace).items


def test_fix_first_lists_each_place_once_and_counts_places():
    from specflow.stages.verdict import fix_first, places

    a = review_finding("F-001", sev=Severity.critical)
    b = review_finding("F-002", quote="within 3 days", sev=Severity.critical)  # overlaps F-001
    c = review_finding("F-003", quote="refunded within 5 days", sev=Severity.critical)
    assert places([a, b, c]) == 2
    listed = fix_first([a, b, c])
    assert len(listed) == 2 and listed[0].startswith("R-002") and "F-002" not in " ".join(listed)


def test_places_phrase_agrees_with_the_number():
    from specflow.stages.verdict import in_places

    from specflow.stages.verdict import n_findings

    assert [n_findings(n) for n in (1, 3, 12, 25, 22)] == ["1 находка", "3 находки", "12 находок", "25 находок", "22 находки"]
    assert [in_places(n) for n in (1, 2, 11, 14, 21)] == ["в 1 месте", "в 2 местах", "в 11 местах", "в 14 местах",
                                                         "в 21 месте"]


def test_place_groups_keep_one_line_per_place():
    from specflow.stages.verdict import place_groups

    a = review_finding("F-001", sev=Severity.critical)
    b = review_finding("F-002", quote="refunded within 5 days", sev=Severity.critical)
    c = review_finding("F-003", quote="within 3 days", sev=Severity.critical)
    assert [[f.id for f in g] for g in place_groups([a, b, c])] == [["F-001", "F-003"], ["F-002"]]
