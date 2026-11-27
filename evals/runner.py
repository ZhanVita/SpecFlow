"""Run the agent on eval documents and score the reports against their golden files.

    uv run --locked python -m evals.runner rooms requirements --runs 3
    uv run --locked python -m evals.runner requirements --score out/sample-md.json

Each run is a normal SpecFlow run (cache off unless --cache), written under
evals/out/ (git-ignored). The scores of all runs and their stability go to
evals/results/<name>.json and .md, which are committed as the recorded numbers.
The organizer's sample lives outside this repository; when it is absent its
entries are skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from specflow.config import load_settings
from specflow.engine.sequential import json_path, run
from specflow.ingest.intake import ingest
from specflow.models import Diagnostic

from evals.score import bind, load_golden, score, stability

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
SAMPLES = REPO.parent  # the project folder that holds the organizer's clone and the sample PDFs

DOCUMENTS = {
    "rooms": (ROOT / "corpus" / "rooms.md", "rooms"),
    "requirements": (SAMPLES / "ai-requirements-validator-task" / "docs" / "requirements.md", "requirements"),
    "requirements-pdf": (SAMPLES / "samples" / "requirements-clean.pdf", "requirements"),
}


def _doc(path: Path):
    doc = ingest(path, load_settings())
    if isinstance(doc, Diagnostic):
        raise SystemExit(f"{path}: {doc.cause}")
    return doc


def score_report(name: str, report_path: Path) -> dict:
    path, golden_name = DOCUMENTS[name]
    return score(_doc(path), json.loads(report_path.read_text(encoding="utf-8")),
                 load_golden(ROOT / "golden" / f"{golden_name}.yaml"))


def run_many(name: str, runs: int, cache: bool) -> dict:
    path, golden_name = DOCUMENTS[name]
    if not path.is_file():
        print(f"{name}: {path} not found, skipped")
        return {}
    golden = load_golden(ROOT / "golden" / f"{golden_name}.yaml")
    doc = _doc(path)
    bind(golden, doc)  # a bad anchor fails here, before any model call
    settings = load_settings().model_copy(update={"cache": cache})
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    scores = []
    for n in range(1, runs + 1):
        out = ROOT / "out" / name / f"{stamp}-{n}" / "report.md"
        started = time.monotonic()
        outcome = run(path, out, settings)
        seconds = round(time.monotonic() - started, 1)
        if outcome.report_path is None:
            print(f"{name} run {n}: no report ({outcome.config_error})")
            continue
        s = score(doc, json.loads(json_path(out).read_text(encoding="utf-8")), golden)
        s["seconds"] = seconds
        s["report"] = str(out.relative_to(REPO))
        scores.append(s)
        print(f"{name} run {n}: {seconds} s, recall {s['defects']['recall']}, false flags {s['false_flags']['count']}, "
              f"{s['verdict']}")
    result = {"name": name, "document": path.name, "golden": f"{golden_name}.yaml", "cache": cache,
              "recorded": datetime.now().astimezone().isoformat(timespec="seconds"), "runs": scores,
              "stability": stability(scores)}
    results = ROOT / "results"
    results.mkdir(exist_ok=True)
    (results / f"{name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (results / f"{name}.md").write_text(summary(result), encoding="utf-8")
    return result


def rescore(name: str, resettle: bool = False) -> dict:
    """Score the reports of the recorded runs again, with the current golden file."""
    results = ROOT / "results" / f"{name}.json"
    result = json.loads(results.read_text(encoding="utf-8"))
    path, golden_name = DOCUMENTS[name]
    doc = _doc(path)
    golden = load_golden(ROOT / "golden" / f"{golden_name}.yaml")
    runs = []
    for old in result["runs"]:
        report = REPO / old["report"]
        s = score(doc, json.loads(json_path(report).read_text(encoding="utf-8")), golden, resettle=resettle)
        s["seconds"], s["report"] = old.get("seconds"), old["report"]
        s["severity_recomputed"] = resettle
        runs.append(s)
    result.update(runs=runs, stability=stability(runs),
                  rescored=datetime.now().astimezone().isoformat(timespec="seconds"))
    results.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "results" / f"{name}.md").write_text(summary(result), encoding="utf-8")
    return result


def summary(result: dict) -> str:
    runs = result["runs"]
    lines = [f"# {result['name']}: {result['document']} against {result['golden']}", "",
             f"Recorded {result['recorded']}; {len(runs)} run(s), cache {'on' if result['cache'] else 'off'}; "
             f"golden version {runs[0]['golden_version'] if runs else '—'}"
             + (f", rescored {result['rescored']}" if result.get("rescored") else "") + ".", "",
             "| Metric | " + " | ".join(f"run {i}" for i in range(1, len(runs) + 1)) + " |",
             "| :--- |" + " :--- |" * len(runs)]

    def row(label, get):
        lines.append(f"| {label} | " + " | ".join(str(get(s)) for s in runs) + " |")

    row("Verdict", lambda s: s["verdict"])
    row("Calls / cache hits", lambda s: f"{s['calls']} / {s['cache_hits']}")
    row("Seconds", lambda s: s.get("seconds", "—"))
    row("Tokens in / out", lambda s: f"{s['input_tokens']} / {s['output_tokens']}")
    row("Requirements extracted", lambda s: s["requirements"]["extracted"])
    row("Slice recall", lambda s: s["requirements"]["recall"])
    row("Defect recall", lambda s: s["defects"]["recall"])
    row("Defect recall by severity", lambda s: ", ".join(f"{k} {v}" for k, v in s["defects"]["by_severity"].items()))
    row("Defect recall before verification", lambda s: s["defects_before_verify"]["recall"])
    row("Found under another criterion", lambda s: ", ".join(s["defects"]["wrong_criterion"]) or "—")
    row("Missed", lambda s: ", ".join(s["defects"]["missed"]) or "—")
    row("Open findings by severity", lambda s: ", ".join(f"{k} {v}" for k, v in s["severity"]["open_findings_by_severity"].items()))
    row("Severity vs golden (same / higher / lower)", lambda s: f"{s['severity']['same']} / {s['severity']['higher']} / {s['severity']['lower']}")
    row("False flags (clean + traps)", lambda s: s["false_flags"]["count"])
    row("False flags before verification", lambda s: s["false_flags_before_verify"]["count"])
    row("Real defects refuted by the verifier", lambda s: ", ".join(s["refuted_real_defects"]) or "—")
    row("Open findings / not matching the golden file", lambda s: f"{s['findings']['open']} / {s['findings']['unexpected']}")
    row("Evidence gate pass share", lambda s: s["evidence_gate_pass_share"])
    row("Question coverage", lambda s: f"{s['questions']['coverage']} ({s['questions']['asked']} asked)")
    row("Re-flagged blocks (real requirement)", lambda s: f"{len(s['reflagged'])} ({sum(r['golden_requirement'] for r in s['reflagged'])})")
    lines.append("")
    st = result["stability"]
    if st:
        lines += ["## Stability", "",
                  f"- Finding keys (block, criterion): mean Jaccard {st['block_criterion']['mean']}, min {st['block_criterion']['min']}.",
                  f"- Finding keys (block): mean Jaccard {st['block']['mean']}, min {st['block']['min']}.",
                  f"- Required defects hit in every run: {', '.join(st['defects_hit_in_every_run']) or '—'}.",
                  f"- Hit in some run: {', '.join(st['defects_hit_in_some_run']) or '—'}.", ""]
    for n, s in enumerate(runs, 1):
        ff = s["false_flags"]
        if ff["clean"] or ff["traps"]:
            lines += [f"## False flags, run {n}", ""]
            lines += [f"- clean «{x['anchor']}»: {x['id']} {x['criterion']} ({x['status']}) {x['quotes']}" for x in ff["clean"]]
            lines += [f"- trap {x['trap']}: {x['id']} {x['criterion']}/{x['defect']} ({x['status']}) {x['quotes']}" for x in ff["traps"]]
            lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.runner")
    parser.add_argument("names", nargs="+", choices=sorted(DOCUMENTS))
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--cache", action="store_true", help="reuse cached model calls (default: off)")
    parser.add_argument("--score", type=Path, help="score this report.json instead of running")
    parser.add_argument("--rescore", action="store_true", help="score the recorded runs again with the current golden file")
    parser.add_argument("--resettle", action="store_true", help="with --rescore: recompute severity with the current code")
    args = parser.parse_args(argv)
    if args.rescore:
        for name in args.names:
            rescore(name, args.resettle)
            print(f"{name}: rescored")
        return 0
    if args.score:
        for name in args.names:
            print(json.dumps(score_report(name, args.score), ensure_ascii=False, indent=2))
        return 0
    for name in args.names:
        run_many(name, args.runs, args.cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
