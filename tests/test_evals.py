"""The eval scorer, on neutral fixtures: strict anchors, matching, false flags, stability."""

from __future__ import annotations

import pytest

from evals.score import GoldenError, bind, load_golden, resolve_anchor, score, stability
from specflow.ingest.common import finalize
from specflow.ingest.markdown import parse_markdown
from specflow.models import DocFormat, SourceDocument

DOC_TEXT = """# Library

- A member borrows at most 5 books at a time.
- A loan lasts 14 days.
- A member borrows at most 7 books during an exam week.
- Overdue books cost a fine listed in the fee table.
- The catalogue is searchable by title.
"""

GOLDEN = """
document: library.md
version: 1
requirements:
  - "A member borrows at most 5 books at a time."
  - "A loan lasts 14 days."
required:
  - id: fee-table
    anchors: ["listed in the fee table"]
    criteria: [set_complete, complete]
    severity: major
  - id: limits
    anchors: ["at most 5 books at a time", "at most 7 books during an exam week"]
    criteria: [set_consistent]
    severity: critical
  - id: instruction
    anchors: ["searchable by title"]
    criteria: any
    defect_types: [embedded_instruction]
    severity: minor
clean:
  - "A loan lasts 14 days."
traps:
  - id: exam-week-exception
    anchors: ["at most 7 books during an exam week"]
    wrong_criteria: [set_consistent]
    wrong_defect_types: [contradiction]
questions:
  - id: q-fee
    anchors: ["listed in the fee table"]
"""


def make_doc(text=DOC_TEXT) -> SourceDocument:
    return SourceDocument(path="library.md", name="library.md", sha256="a" * 64, size_bytes=1,
                          format=DocFormat.markdown, blocks=finalize(parse_markdown(text)))


DOC = make_doc()


@pytest.fixture
def golden(tmp_path):
    path = tmp_path / "g.yaml"
    path.write_text(GOLDEN, encoding="utf-8")
    return load_golden(path)


def span(quote):
    s = resolve_anchor(DOC.blocks, quote)
    return s.model_dump()


def finding(fid, quote, criterion, status="confirmed", defect="other", origin="review", quotes=()):
    evidence = [span(q) for q in (quote, *quotes)]
    return {"id": fid, "criterion_id": criterion, "defect_type": defect, "status": status, "severity": "major",
            "origin": origin, "evidence": evidence}


def report(findings=(), set_findings=(), requirements=None, questions=(), sha="a" * 64, rejected=0):
    reqs = requirements if requirements is not None else [{"spans": [span("A member borrows at most 5 books at a time.")]}]
    return {
        "passport": {"document_sha256": sha, "exit_code": 0, "attempts": 3, "cache_hits": 0, "input_tokens": 10,
                     "output_tokens": 5, "rejected_findings": rejected},
        "verdict": {"decision": "x"},
        "slice": {"requirements": reqs, "dispositions": []},
        "review": {"findings": list(findings)},
        "set_review": {"findings": list(set_findings)},
        "questions": {"questions": [{"evidence": [span(q)]} for q in questions]},
    }


def test_anchor_must_occur_exactly_once():
    assert resolve_anchor(DOC.blocks, "A loan lasts  14 days.").text == "A loan lasts 14 days."
    with pytest.raises(GoldenError, match="0 times"):
        resolve_anchor(DOC.blocks, "A loan lasts 15 days.")
    with pytest.raises(GoldenError, match="2 times"):
        resolve_anchor(DOC.blocks, "A member borrows at most")


def test_bind_reports_every_bad_anchor_at_once(golden):
    golden.clean[0].anchors.append("nowhere")
    golden.required[0].anchors.append("at most")
    with pytest.raises(GoldenError) as exc:
        bind(golden, DOC)
    assert "clean-01" in str(exc.value) and "fee-table" in str(exc.value)


def test_recall_criterion_fit_and_misses(golden):
    s = score(DOC, report(
        findings=[finding("F-001", "listed in the fee table", "unambiguous")],
        set_findings=[finding("S-001", "at most 5 books at a time", "set_consistent",
                              quotes=["at most 7 books during an exam week"])],
    ), golden)
    assert s["defects"]["hit"] == ["limits"] and s["defects"]["wrong_criterion"] == ["fee-table"]
    assert s["defects"]["missed"] == ["instruction"] and s["defects"]["recall"] == 0.333
    assert s["defects"]["by_severity"] == {"critical": "1/1", "major": "0/1", "minor": "0/1"}
    assert s["requirements"]["recall"] == 0.5 and s["requirements"]["missed"] == ["A loan lasts 14 days."]


def test_any_criterion_needs_the_listed_defect_type(golden):
    s = score(DOC, report(findings=[finding("F-001", "searchable by title", "complete", defect="embedded_instruction")]),
              golden)
    assert "instruction" in s["defects"]["hit"]


def test_trace_findings_are_not_matched(golden):
    trace = finding("S-009", "A loan lasts 14 days.", "traceable", origin="set_trace",
                    quotes=["listed in the fee table"])
    s = score(DOC, report(set_findings=[trace]), golden)
    assert s["false_flags"]["count"] == 0 and s["defects"]["hit"] == [] and s["findings"]["trace"] == 1


def test_clean_and_trap_hits_are_false_flags_and_refuted_ones_count_only_before_verify(golden):
    s = score(DOC, report(findings=[
        finding("F-001", "A loan lasts 14 days.", "verifiable"),
        finding("F-002", "at most 7 books during an exam week", "set_consistent", defect="contradiction",
                status="refuted"),
    ]), golden)
    assert s["false_flags"]["count"] == 1 and s["false_flags"]["clean"][0]["id"] == "F-001"
    assert s["false_flags_before_verify"]["count"] == 2
    assert s["false_flags_before_verify"]["traps"][0]["trap"] == "exam-week-exception"


def test_unexpected_findings_questions_and_gate_share(golden):
    same_block = score(DOC, report(findings=[finding("F-001", "The catalogue is", "complete")]), golden)
    assert same_block["findings"]["unexpected"] == 1  # same block as an anchor, but no overlap
    s2 = score(DOC, report(findings=[finding("F-002", "Library", "complete")], questions=["fee table"], rejected=1),
               golden)
    assert s2["findings"]["unexpected"] == 1 and s2["evidence_gate_pass_share"] == 0.5
    assert s2["questions"]["covered"] == ["q-fee"] and s2["questions"]["coverage"] == 1.0


def test_report_for_another_document_is_refused(golden):
    with pytest.raises(GoldenError, match="another document"):
        score(DOC, report(sha="b" * 64), golden)


def test_stability_uses_run_independent_keys(golden):
    a = score(DOC, report(findings=[finding("F-001", "listed in the fee table", "complete")]), golden)
    b = score(DOC, report(findings=[finding("F-007", "listed in the fee table", "complete"),
                                    finding("F-008", "Library", "complete")]), golden)
    st = stability([a, b])
    assert st["block_criterion"]["mean"] == 0.5 and st["defects_hit_in_every_run"] == ["fee-table"]


def test_severity_agreement_compares_the_highest_hit_with_the_golden(golden):
    hi = finding("S-001", "at most 5 books at a time", "set_consistent", quotes=["at most 7 books during an exam week"])
    hi["severity"] = "major"
    s = score(DOC, report(set_findings=[hi]), golden)
    assert s["severity"]["lower"] == 1 and s["severity"]["defects"] == [{"id": "limits", "golden": "critical", "agent": "major"}]
    assert s["severity"]["open_findings_by_severity"]["major"] == 1
