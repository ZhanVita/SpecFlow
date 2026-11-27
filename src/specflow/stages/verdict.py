"""The verdict, in code, from findings and coverage (ARCHITECTURE §6).

What other stages provide (set review, verification, answered questions)
arrives as inputs, so all four states are testable without a model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from specflow.criteria import criteria
from specflow.models import Finding, FindingOrigin, FindingStatus, RequirementReview, Severity, Verdict, VerdictDecision

OPEN = {FindingStatus.grounded, FindingStatus.confirmed, FindingStatus.unverified}
SEVERITY_ORDER = {Severity.critical: 0, Severity.major: 1, Severity.minor: 2}


@dataclass
class Coverage:
    requirements: int
    unchecked_requirements: list[str] = field(default_factory=list)
    set_review_done: bool = False
    unchecked_set_scopes: list[str] = field(default_factory=list)
    unreadable_pages: list[int] = field(default_factory=list)
    undecided_blocks: list[str] = field(default_factory=list)  # slice gave no decision (failed window)
    degraded_stages: list[str] = field(default_factory=list)
    high_priority_open_questions: int = 0
    unverifiable_findings: list[str] = field(default_factory=list)  # selected, but no verdict came back


def is_confirmed_critical(f: Finding) -> bool:
    """Critical and settled: confirmed by the verifier, or needing no verification."""
    if f.severity != Severity.critical or f.status not in OPEN:
        return False
    return f.status == FindingStatus.confirmed or (f.status == FindingStatus.grounded and not f.verify_reasons)


def is_unverified_critical(f: Finding) -> bool:
    return f.severity == Severity.critical and f.status in OPEN and not is_confirmed_critical(f)


def decide(findings: list[Finding], coverage: Coverage) -> Verdict:
    open_findings = [f for f in findings if f.status in OPEN]
    gaps: list[str] = []
    if coverage.unchecked_requirements:
        gaps.append(f"Не проверены требования: {', '.join(coverage.unchecked_requirements)}.")
    if coverage.unchecked_set_scopes:
        gaps.append(f"Набор требований проверен не целиком. Не проверено: {'; '.join(coverage.unchecked_set_scopes)}.")
    elif not coverage.set_review_done:
        gaps.append("Набор требований целиком не проверен: проверка набора не выполнена.")
    if coverage.undecided_blocks:
        shown = ", ".join(coverage.undecided_blocks[:8]) + ("…" if len(coverage.undecided_blocks) > 8 else "")
        gaps.append(f"Нарезка не дала решения по блокам: {len(coverage.undecided_blocks)} ({shown}).")
    if coverage.unreadable_pages:
        gaps.append(f"Нечитаемые страницы: {', '.join(map(str, coverage.unreadable_pages))}.")
    # Criticals that are not settled yet. They keep the verdict "insufficient"
    # only while nothing else blocks the start: a confirmed critical already
    # decides "blocked", and settling the others cannot change that.
    unverified = [f for f in open_findings if is_unverified_critical(f)]
    pending = [f for f in unverified if f.status == FindingStatus.grounded]
    unsettled = [f for f in unverified if f.status == FindingStatus.unverified]

    def ids(items: list[Finding]) -> str:
        return ", ".join(f.id for f in items[:8]) + ("…" if len(items) > 8 else "")

    open_criticals: list[str] = []
    if pending:
        open_criticals.append(f"Критичные дефекты ещё не проверены поиском контрпримера: {len(pending)} ({ids(pending)}).")
    if unsettled:
        open_criticals.append(f"Проверка контрпримером не подтвердила и не опровергла критичные дефекты: {len(unsettled)} "
                              f"({ids(unsettled)}); по ним нужен ответ владельца требований.")
    notes = ["Этапы выполнены не полностью: " + "; ".join(coverage.degraded_stages) + "."] if coverage.degraded_stages else []
    if coverage.unverifiable_findings:
        shown = ", ".join(coverage.unverifiable_findings[:8]) + ("…" if len(coverage.unverifiable_findings) > 8 else "")
        notes.insert(0, f"Проверка контрпримером не выполнена для находок: {len(coverage.unverifiable_findings)} "
                        f"({shown}); без неё вывод «можно начинать» невозможен.")

    fix = fix_first(open_findings)
    if gaps:
        return Verdict(decision=VerdictDecision.insufficient, reasons=gaps + open_criticals + notes, fix_first=fix)

    critical = [f for f in open_findings if is_confirmed_critical(f)]
    if critical:
        return Verdict(
            decision=VerdictDecision.blocked,
            reasons=[f"Подтверждённых критичных дефектов: {len(critical)} {in_places(places(critical))} документа."]
            + open_criticals + notes,
            fix_first=fix,
        )
    if open_criticals:
        return Verdict(decision=VerdictDecision.insufficient, reasons=open_criticals + notes, fix_first=fix)
    majors = [f for f in open_findings if f.severity == Severity.major]
    if majors or coverage.high_priority_open_questions or coverage.unverifiable_findings:
        why = []
        if majors:
            why.append(f"Существенных дефектов: {len(majors)}.")
        if coverage.high_priority_open_questions:
            why.append(f"Открытых вопросов высокого приоритета: {coverage.high_priority_open_questions}.")
        return Verdict(decision=VerdictDecision.with_reservations, reasons=why + notes, fix_first=fix)
    return Verdict(
        decision=VerdictDecision.ready,
        reasons=["Критичных и существенных дефектов не найдено."] + notes,
        fix_first=fix,
    )


def same_place(a: Finding, b: Finding) -> bool:
    """Two findings cite an overlapping passage. Trace findings cite every
    requirement they name, so they never count as the same place."""
    if FindingOrigin.set_trace in (a.origin, b.origin):
        return False
    return any(x.block_id == y.block_id and x.start < y.end and y.start < x.end for x in a.evidence for y in b.evidence)


def place_groups(findings: list[Finding]) -> list[list[Finding]]:
    """Findings grouped by place: linked by overlapping evidence. Groups and
    the findings inside them keep the input order."""
    groups: list[list[Finding]] = []
    for f in findings:
        hit = [g for g in groups if any(same_place(f, o) for o in g)]
        if not hit:
            groups.append([f])
            continue
        first = hit[0]
        first.append(f)
        for g in hit[1:]:
            first.extend(g)
            groups.remove(g)
    order = {f.id: i for i, f in enumerate(findings)}
    for g in groups:
        g.sort(key=lambda f: order[f.id])
    return sorted(groups, key=lambda g: order[g[0].id])


def places(findings: list[Finding]) -> int:
    """How many distinct places the findings point at."""
    return len(place_groups(findings))


def in_places(n: int) -> str:
    """«в 1 месте», «в 21 месте», «в 14 местах»."""
    return f"в {n} месте" if n % 10 == 1 and n % 100 != 11 else f"в {n} местах"


def n_findings(n: int) -> str:
    """«1 находка», «3 находки», «25 находок»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} находка"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} находки"
    return f"{n} находок"


def fix_first_findings(findings: list[Finding], limit: int = 5) -> list[Finding]:
    """The findings to fix first: most severe and confirmed first, one per place."""
    ranked = sorted(
        (f for f in findings if f.severity in (Severity.critical, Severity.major)),
        key=lambda f: (SEVERITY_ORDER[f.severity], f.status != FindingStatus.confirmed, f.scope != "set", f.id),
    )
    chosen: list[Finding] = []
    for f in ranked:
        if len(chosen) >= limit:
            break
        if not any(same_place(f, c) for c in chosen):
            chosen.append(f)
    return chosen


def fix_first(findings: list[Finding], limit: int = 5) -> list[str]:
    out = []
    for f in fix_first_findings(findings, limit):
        ids = f.requirement_ids
        where = ", ".join(ids[:3]) + (f" и ещё {len(ids) - 3}" if len(ids) > 3 else "") if ids else "набор"
        if f.scope == "set":
            where = f"{f.id}, {where}"
        out.append(f"{where} — {criteria().name(f.criterion_id)}: {f.explanation}")
    return out


def unchecked(reviews: list[RequirementReview]) -> list[str]:
    return [r.requirement_id for r in reviews if not r.checked]
