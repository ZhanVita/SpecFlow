"""Severity in code (ARCHITECTURE §5, DECISIONS D10, D17).

The task statement names the critical defects itself (README §6): "список
критичных дефектов (непроверяемые, противоречивые, неполные формулировки)".
So code first puts each finding into one of those classes, from its criterion
and defect type, never from the model's say-so:

- contradictory: a claimed contradiction (a set conflict, a contradiction
  defect, or "contradicts other text");
- unverifiable: the verifiability criterion, or an untestable, unmeasurable or
  vague formulation;
- incomplete: the completeness criteria, a placeholder, an undefined term, a
  missing value, condition, actor, boundary, error case or reference;
- other: everything else (two readings, design detail, compound statements...).

Then the gate, which is ours:

- critical: a contradiction the verifier confirmed with both sides quoted; or
  an unverifiable or incomplete formulation for which no pass/fail test can be
  written until it is fixed (`blocks_test_design`);
- major: any other defect of the three classes; two readings that differ in
  behaviour; a blocked test; a broken trace link; a defect touching money or
  access; a design decision the need does not call for or an instruction
  inside the document;
- minor: cosmetic, or wording with one reasonable reading.

Money and access no longer make a finding critical on their own: in a banking
document almost every statement touches money, so the old rule made half of
all findings critical and the critical list stopped ranking anything.
"""

from __future__ import annotations

from enum import StrEnum

from specflow.models import ABSENCE_DEFECTS, DefectType, FindingOrigin, Impact, Severity


class DefectClass(StrEnum):
    contradictory = "contradictory"
    unverifiable = "unverifiable"
    incomplete = "incomplete"
    other = "other"


UNVERIFIABLE_CRITERIA = {"verifiable"}
INCOMPLETE_CRITERIA = {"complete", "set_complete"}
UNVERIFIABLE_DEFECTS = {DefectType.untestable, DefectType.unmeasurable, DefectType.vague_term}
INCOMPLETE_DEFECTS = set(ABSENCE_DEFECTS) | {DefectType.placeholder, DefectType.undefined_term}


def defect_class(criterion_id: str, defect_type: DefectType, origin: FindingOrigin, impact: Impact) -> DefectClass:
    if origin == FindingOrigin.set_conflict or defect_type == DefectType.contradiction or impact.contradicts_other_text:
        return DefectClass.contradictory
    if criterion_id in UNVERIFIABLE_CRITERIA or defect_type in UNVERIFIABLE_DEFECTS:
        return DefectClass.unverifiable
    if criterion_id in INCOMPLETE_CRITERIA or defect_type in INCOMPLETE_DEFECTS or origin == FindingOrigin.set_gap:
        return DefectClass.incomplete
    return DefectClass.other


MAJOR_DEFECTS = {DefectType.design_detail, DefectType.embedded_instruction}


def severity(
    impact: Impact,
    klass: DefectClass,
    *,
    defect_type: DefectType | None = None,
    normative: bool = True,
    contradiction_confirmed: bool = False,
    trace: bool = False,
) -> Severity:
    if klass == DefectClass.contradictory and contradiction_confirmed:
        return Severity.critical
    if (klass in (DefectClass.unverifiable, DefectClass.incomplete) and impact.blocks_test_design and normative
            and not trace and not impact.cosmetic_only):
        return Severity.critical
    if impact.cosmetic_only:
        return Severity.minor
    if (klass != DefectClass.other or trace or defect_type in MAJOR_DEFECTS
            or impact.two_readings_differ_in_behaviour or impact.blocks_test_design
            or impact.affects_money_or_balance or impact.affects_security_or_personal_data):
        return Severity.major
    return Severity.minor


def finding_severity(f) -> Severity:
    """Severity of a settled Finding: one function for every stage that sets it."""
    from specflow.models import FindingStatus

    klass = defect_class(f.criterion_id, f.defect_type, f.origin, f.impact)
    two_sided = (f.status == FindingStatus.confirmed and f.verification is not None and f.verification.two_sided)
    return severity(f.impact, klass, defect_type=f.defect_type, contradiction_confirmed=two_sided,
                    trace=f.origin == FindingOrigin.set_trace)
