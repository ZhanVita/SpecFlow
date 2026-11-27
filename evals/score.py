"""Score a run's report.json against a golden file (ARCHITECTURE §12).

Anchors are exact quotes. Each must occur, on normalised text, in exactly one
block of the document, or the golden file is rejected: a scorer that guesses
where an anchor is would measure its own guesses.

A finding hits an anchor when one of its evidence spans overlaps the anchor's
span. Trace findings are left out of matching: one of them cites dozens of
requirements and would touch almost every anchor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from specflow.evidence import normalise
from specflow.models import Block, SourceDocument, Span

OPEN = {"grounded", "confirmed", "unverified"}
BEFORE_VERIFY = OPEN | {"refuted"}  # what was open before the verifier ruled


class GoldenError(ValueError):
    pass


# --- golden file -----------------------------------------------------------------------

@dataclass
class Item:
    id: str
    anchors: list[str]
    criteria: list[str] | None = None  # None: any criterion
    defect_types: list[str] = field(default_factory=list)
    severity: str | None = None
    wrong_criteria: list[str] = field(default_factory=list)
    wrong_defect_types: list[str] = field(default_factory=list)
    note: str = ""
    spans: list[Span] = field(default_factory=list)


@dataclass
class Golden:
    document: str
    version: int
    requirements: list[Item]
    required: list[Item]
    acceptable: list[Item]
    clean: list[Item]
    traps: list[Item]
    questions: list[Item]

    @property
    def all_items(self) -> list[Item]:
        return self.requirements + self.required + self.acceptable + self.clean + self.traps + self.questions


def _items(raw: list, prefix: str) -> list[Item]:
    out = []
    for n, entry in enumerate(raw or [], 1):
        if isinstance(entry, str):
            out.append(Item(id=f"{prefix}-{n:02d}", anchors=[entry]))
            continue
        criteria = entry.get("criteria")
        out.append(Item(
            id=entry["id"], anchors=list(entry["anchors"]),
            criteria=None if criteria in (None, "any") else list(criteria),
            defect_types=list(entry.get("defect_types", [])), severity=entry.get("severity"),
            wrong_criteria=list(entry.get("wrong_criteria", [])),
            wrong_defect_types=list(entry.get("wrong_defect_types", [])), note=entry.get("note", ""),
        ))
    return out


def load_golden(path: Path) -> Golden:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Golden(
        document=data["document"], version=int(data.get("version", 1)),
        requirements=_items(data.get("requirements"), "req"), required=_items(data.get("required"), "def"),
        acceptable=_items(data.get("acceptable"), "ok"), clean=_items(data.get("clean"), "clean"),
        traps=_items(data.get("traps"), "trap"), questions=_items(data.get("questions"), "q"),
    )


def resolve_anchor(blocks: list[Block], quote: str) -> Span:
    """Strict: exact on normalised text, exactly one occurrence in the whole document."""
    needle = normalise(quote).text
    if not needle:
        raise GoldenError("empty anchor")
    hits = []
    for b in blocks:
        hay = normalise(b.text)
        at = hay.text.find(needle)
        while at >= 0:
            hits.append((b, hay, at))
            at = hay.text.find(needle, at + 1)
    if len(hits) != 1:
        where = ", ".join(b.id for b, _, _ in hits[:5])
        raise GoldenError(f"anchor occurs {len(hits)} times{f' ({where})' if hits else ''}: {quote!r}")
    b, hay, at = hits[0]
    start, end = hay.original_span(at, at + len(needle))
    return Span(block_id=b.id, start=start, end=end, text=b.text[start:end])


def bind(golden: Golden, doc: SourceDocument) -> Golden:
    """Resolve every anchor against this document; all problems are reported at once."""
    errors = []
    for item in golden.all_items:
        item.spans = []
        for quote in item.anchors:
            try:
                item.spans.append(resolve_anchor(doc.blocks, quote))
            except GoldenError as exc:
                errors.append(f"{item.id}: {exc}")
    if errors:
        raise GoldenError(f"{doc.name}: " + "; ".join(errors))
    return golden


# --- matching ----------------------------------------------------------------------------

def _overlaps(a: dict | Span, b: Span) -> bool:
    a = a if isinstance(a, Span) else Span.model_validate(a)
    return a.block_id == b.block_id and a.start < b.end and b.start < a.end


def touches(finding: dict, item: Item) -> bool:
    return any(_overlaps(e, s) for e in finding["evidence"] for s in item.spans)


def criterion_fits(finding: dict, item: Item) -> bool:
    if item.defect_types and finding["defect_type"] in item.defect_types:
        return True
    if item.criteria is None:
        return not item.defect_types
    return finding["criterion_id"] in item.criteria


def is_trap_hit(finding: dict, trap: Item) -> bool:
    return touches(finding, trap) and (finding["criterion_id"] in trap.wrong_criteria
                                       or finding["defect_type"] in trap.wrong_defect_types)


def _brief(f: dict) -> dict:
    return {"id": f["id"], "criterion": f["criterion_id"], "defect": f["defect_type"], "status": f["status"],
            "severity": f["severity"], "quotes": [e["text"][:120] for e in f["evidence"][:2]]}


def _recall(golden: Golden, findings: list[dict], statuses: set[str]) -> dict:
    pool = [f for f in findings if f["status"] in statuses]
    hits, wrong, missed = [], [], []
    for item in golden.required:
        on = [f for f in pool if touches(f, item)]
        if any(criterion_fits(f, item) for f in on):
            hits.append(item.id)
        elif on:
            wrong.append(item.id)
        else:
            missed.append(item.id)
    by_sev: dict[str, list[int]] = {}
    for item in golden.required:
        got = by_sev.setdefault(item.severity or "unset", [0, 0])
        got[1] += 1
        got[0] += item.id in hits
    total = len(golden.required)
    return {"recall": round(len(hits) / total, 3) if total else None, "hit": hits,
            "wrong_criterion": wrong, "missed": missed,
            "by_severity": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_sev.items())}}


RANK = {"minor": 0, "major": 1, "critical": 2}


def _severity(golden: Golden, findings: list[dict]) -> dict:
    """For each required defect that was hit: the highest severity among its
    open findings against the golden severity."""
    pool = [f for f in findings if f["status"] in OPEN]
    same = higher = lower = 0
    rows = []
    for item in golden.required:
        on = [f for f in pool if touches(f, item) and criterion_fits(f, item)]
        if not on or not item.severity:
            continue
        got = max((f["severity"] for f in on), key=RANK.get)
        diff = RANK[got] - RANK[item.severity]
        same += diff == 0
        higher += diff > 0
        lower += diff < 0
        rows.append({"id": item.id, "golden": item.severity, "agent": got})
    counts = {k: sum(1 for f in pool if f["severity"] == k) for k in ("critical", "major", "minor")}
    return {"same": same, "higher": higher, "lower": lower, "defects": rows, "open_findings_by_severity": counts}


def _false_flags(golden: Golden, findings: list[dict], statuses: set[str]) -> dict:
    pool = [f for f in findings if f["status"] in statuses]
    clean = [{"anchor": item.anchors[0], **_brief(f)} for item in golden.clean for f in pool if touches(f, item)]
    traps = [{"trap": item.id, **_brief(f)} for item in golden.traps for f in pool if is_trap_hit(f, item)]
    return {"count": len(clean) + len(traps), "clean": clean, "traps": traps}


def resettle_report(report: dict) -> dict:
    """Severity of every stored finding recomputed with the current code, from
    its own class, impact facts and verification. No model call."""
    from specflow.models import Finding
    from specflow.stages.severity import finding_severity

    for part in ("review", "set_review"):
        for f in (report.get(part) or {}).get("findings", []):
            f["severity"] = finding_severity(Finding.model_validate(f)).value
    return report


def score(doc: SourceDocument, report: dict, golden: Golden, *, resettle: bool = False) -> dict[str, Any]:
    if resettle:
        report = resettle_report(report)
    passport = report["passport"]
    if passport["document_sha256"] != doc.sha256:
        raise GoldenError(f"report is for another document ({passport['document_sha256'][:12]} != {doc.sha256[:12]})")
    bind(golden, doc)
    findings_all = (report.get("review") or {}).get("findings", []) + (report.get("set_review") or {}).get("findings", [])
    findings = [f for f in findings_all if f.get("origin") != "set_trace"]
    trace = [f for f in findings_all if f.get("origin") == "set_trace"]

    requirements = (report.get("slice") or {}).get("requirements", [])
    req_spans = [Span.model_validate(s) for r in requirements for s in r["spans"]]
    covered = [i for i in golden.requirements if any(any(_overlaps(r, s) for r in req_spans) for s in i.spans)]
    missed_reqs = [i.anchors[0] for i in golden.requirements if i not in covered]

    golden_items = golden.required + golden.acceptable + golden.clean + golden.traps
    unexpected = [_brief(f) for f in findings if f["status"] in OPEN and not any(touches(f, i) for i in golden_items)]
    per_defect = {item.id: sum(1 for f in findings if f["status"] in OPEN and touches(f, item))
                  for item in golden.required}
    refuted_real = sorted({item.id for item in golden.required for f in findings
                           if f["status"] == "refuted" and touches(f, item) and criterion_fits(f, item)})

    qs = (report.get("questions") or {}).get("questions", [])
    q_covered = [i.id for i in golden.questions
                 if any(_overlaps(e, s) for q in qs for e in q["evidence"] for s in i.spans)]

    by_id = {b.id: b for b in doc.blocks}
    golden_req_blocks = {s.block_id for i in golden.requirements for s in i.spans}
    reflagged = [{"block": d["block_id"], "text": by_id[d["block_id"]].text[:120],
                  "golden_requirement": d["block_id"] in golden_req_blocks}
                 for d in (report.get("slice") or {}).get("dispositions", []) if d.get("reflagged")]

    rejected = passport.get("rejected_findings", 0)
    passed = len(findings_all)
    open_findings = [f for f in findings if f["status"] in OPEN]
    return {
        "document": doc.name,
        "golden_version": golden.version,
        "verdict": report["verdict"]["decision"],
        "exit_code": passport["exit_code"],
        "calls": passport["attempts"],
        "cache_hits": passport["cache_hits"],
        "input_tokens": passport["input_tokens"],
        "output_tokens": passport["output_tokens"],
        "requirements": {"extracted": len(requirements), "golden": len(golden.requirements),
                         "recall": round(len(covered) / len(golden.requirements), 3) if golden.requirements else None,
                         "missed": missed_reqs},
        "defects": _recall(golden, findings, OPEN),
        "defects_before_verify": _recall(golden, findings, BEFORE_VERIFY),
        "false_flags": _false_flags(golden, findings, OPEN),
        "false_flags_before_verify": _false_flags(golden, findings, BEFORE_VERIFY),
        "refuted_real_defects": refuted_real,
        "severity": _severity(golden, findings),
        "findings": {"open": len(open_findings), "trace": len(trace), "unexpected": len(unexpected),
                     "per_required_defect": per_defect},
        "unexpected": unexpected,
        "evidence_gate_pass_share": round(passed / (passed + rejected), 3) if passed + rejected else None,
        "questions": {"asked": len(qs), "golden": len(golden.questions), "covered": q_covered,
                      "coverage": round(len(q_covered) / len(golden.questions), 3) if golden.questions else None},
        "reflagged": reflagged,
        "keys": {"block_criterion": sorted({f"{e['block_id']}:{f['criterion_id']}" for f in open_findings
                                           for e in f["evidence"][:1]}),
                 "block": sorted({e["block_id"] for f in open_findings for e in f["evidence"][:1]})},
    }


# --- across runs ------------------------------------------------------------------------------

def jaccard(a: set, b: set) -> float:
    return round(len(a & b) / len(a | b), 3) if a | b else 1.0


def stability(scores: list[dict]) -> dict[str, Any]:
    if len(scores) < 2:
        return {}
    out = {}
    for key in ("block_criterion", "block"):
        sets = [set(s["keys"][key]) for s in scores]
        pairs = [jaccard(a, b) for a, b in combinations(sets, 2)]
        out[key] = {"mean": round(sum(pairs) / len(pairs), 3), "min": min(pairs)}
    hits = [set(s["defects"]["hit"]) for s in scores]
    out["defects_hit_in_every_run"] = sorted(set.intersection(*hits))
    out["defects_hit_in_some_run"] = sorted(set.union(*hits))
    out["verdicts"] = [s["verdict"] for s in scores]
    return out
