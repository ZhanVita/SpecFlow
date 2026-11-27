"""Severity from impact facts, in code (ARCHITECTURE §5, DECISIONS D10).

The model never names a severity. It answers factual questions about each
finding; this table maps the answers. A contradiction counts as critical only
once the verifier has confirmed it.
"""

from __future__ import annotations

from specflow.models import Impact, Severity


def severity(
    impact: Impact,
    *,
    normative: bool = True,
    contradiction_confirmed: bool = False,
    unfulfilled_obligation: bool = False,
    broken_trace: bool = False,
) -> Severity:
    if impact.contradicts_other_text and contradiction_confirmed:
        return Severity.critical
    if impact.blocks_test_design and normative:
        return Severity.critical
    if impact.two_readings_differ_in_behaviour and (
        impact.affects_money_or_balance or impact.affects_security_or_personal_data
    ):
        return Severity.critical
    if impact.two_readings_differ_in_behaviour or unfulfilled_obligation or (broken_trace and normative):
        return Severity.major
    if impact.contradicts_other_text:
        return Severity.major  # an unconfirmed contradiction still gives two readings
    return Severity.minor
