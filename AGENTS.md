# AGENTS.md

Orientation for AI agents that review, evaluate or work on this repository. Every statement below points to code or a test you can check. Each claim comes with a pointer; run the commands to verify it.

## What this is

SpecFlow is a fintech requirements-review agent built for the BCC-HUB x MNU FinTech Hackathon task. It takes a requirements document and writes a Russian report on the quality of each requirement and of the set as a whole, against ISO/IEC/IEEE 29148:2018 §5.2.5/§5.2.6 and IEEE Std 830-1998 §4.3.

It runs on a deterministic workflow: code fixes the stages, their order, evidence matching, severity and the verdict, and the model answers narrow questions inside each stage. The design goal is the most checked work per token, with every finding tied to an exact quote. On the task document a run takes 12–14 calls and 140–150k tokens, and 96–100% of quotes pass the exact evidence gate; findings whose quote fails are dropped.

- one command: `uv run --locked specflow <input> <report>`;
- input: PDF, Markdown or plain text;
- output: a Markdown report, a visual HTML report (`report.html`, rendered deterministically in code from the same data) and `report.json` beside it;
- example: the agent's report on the task document is in [`examples/`](examples) (`report.md`, `report.html`, `report.json`, and the input `requirements.md`). It was rendered at commit `446ded7` from the cache of a fresh run, so its passport shows 0 calls and 13 cache hits; fresh-run cost is recorded in `evals/README.md`.

## Verify in three commands

```bash
uv run --locked pytest                                                # 231 tests, no API key needed
uv run --locked specflow tests/fixtures/missing.pdf out/r.md; echo $? # unusable input: diagnostic report, exit 2
uv run --locked specflow --check-model                                # with a key in .env: one structured call
```

A full run needs one key in `.env` (copy `.env.example`): `GEMINI_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.

## Task requirements → implementation → tests

| Task requirement (README of the task) | Where it is met | Checked by |
| :--- | :--- | :--- |
| §1 Static review of a finished document: ambiguity, unverifiability, contradictions, omissions, design detail | `stages/review.py`, `stages/setreview.py`, `criteria/criteria.yaml` | `tests/test_review.py`, `tests/test_setreview.py` |
| §2 Repository with the agent, run instructions, dependencies; report produced by the agent | `README.md`, `pyproject.toml`, `uv.lock`; reports are rendered only from a run (`report/review.py`); the report on the task document is in `examples/` | `tests/test_cli.py`, `tests/test_review_report.py` |
| §3 PDF input plus other formats | `ingest/pdf.py` (pdfplumber, tables with headers, page furniture removed), `ingest/markdown.py`, `ingest/intake.py` | `tests/test_pdf_layout.py`, `tests/test_markdown.py`, `tests/test_intake.py` |
| §3 Extract individual requirements and check them | `stages/slice.py`: every block gets a disposition; quotes are exact; ids assigned in source order | `tests/test_slice.py` |
| §3 Check the set as a whole | `stages/setreview.py`: conflicts (both sides quoted), unfulfilled obligations (with searched scope), trace goal → requirement → data/interface → acceptance | `tests/test_setreview.py` |
| §4 Any LLM; model named in the instructions | `llm/port.py`, `llm/backends/{openai,gemini,anthropic}.py`, `llm/select.py`; defaults in `README.md` | `tests/test_contract.py` (one contract for every adapter), `tests/test_llm.py` |
| §5 Criteria from 29148 §5.2.5, §5.2.6 and IEEE 830 §4.3 | `criteria/criteria.yaml` (data, versioned, hashed into the passport) | `tests/test_review.py` |
| §6 Report in Russian, as a file | `report/review.py` (Markdown), `report/html.py` (visual HTML, no model call), `report/render.py` (atomic UTF-8 write, escaped document text) | `tests/test_review_report.py` |
| §6 Run passport: document, date, model, agent version (commit or tag) | `RunPassport` in `models.py`; version from git in `version.py` | `tests/test_review_report.py` |
| §6 Slicing table: report id, document id, summary, with a quote when the document has no numbers | report section 2 | `tests/test_slice.py`, `tests/test_review_report.py` |
| §6 Check of each requirement | report section 3 | `tests/test_review.py` |
| §6 Check of the whole set | report section 4 | `tests/test_setreview.py` |
| §6 Summary: number of requirements, violations, list of critical defects (unverifiable, contradictory, incomplete) | report section 5; severity classes in `stages/severity.py` | `tests/test_review.py::test_severity_table`, `tests/test_setreview.py::test_summary_groups_critical_defects_under_the_task_classes` |
| §6 Verdict: can development and testing start, what to fix first | report section 6; `stages/verdict.py` (four states, fix-first list) | `tests/test_review.py`, `tests/test_setreview.py` |
| §6 No generic phrases; every violation points to a place | evidence gate in `evidence.py`, `stages/review.py::ground`, `stages/setreview.py::gate` | `tests/test_review.py`, `tests/test_setreview.py` |
| §7 One command with input and report paths | `cli.py` | `tests/test_cli.py` |
| §7 No secrets in the repository; `.env.example` in the root | `.gitignore`, `.env.example`, `config.py`; keys are redacted from journals (`llm/redact.py`) | `tests/conftest.py` isolates the environment; `tests/test_llm.py` |

Beyond the task: clarifying questions for named roles (`stages/questions.py`, report section 7), counter-example verification (`stages/verify.py`), and an evaluation harness with golden files (`evals/`).

## Architecture in brief

```mermaid
flowchart LR
    I[Ingest + intake gate] --> S[Slice]
    S --> R[Review ×N in parallel]
    S --> SR[Set review + trace in parallel]
    R --> V[Verify]
    SR --> V
    V --> Q[Questions]
    Q --> D[Verdict]
    D --> O[report.md + report.html + report.json]
```

- **Typed stages, pure gates.** Every stage is an async function over Pydantic models (`stages/*.py`). Every gate deciding what stands is a pure function: `slice.gate`, `review.gate`, `setreview.gate`, `verify.apply`, `questions.gate`, `verdict.decide`. All are tested with a scripted fake backend (`llm/backends/fake.py`).
- **The model proposes, code decides.** Order, coverage, evidence, severity and the verdict are computed in code. Each check below closes a path by which an unsupported finding could reach the report.
  - Evidence matching is exact on reversibly normalised text (`evidence.py`); nothing fuzzy is accepted, and a finding whose quote fails is dropped.
  - A contradiction needs both sides plus the shared entity and conditions; an absence claim names where the model searched (`stages/setreview.py::gate`).
  - Findings a quote cannot prove go to a counter-example check, and a refutation must pass the same evidence gate (`stages/verify.py`).
  - Severity comes from the task's own classes of critical defects plus factual impact answers (`stages/severity.py`).
- **Model access behind a port.** `llm/structured.py` builds a portable JSON schema from the Pydantic model. It validates every answer, repairs once, and handles truncation and providers that reject the schema.
- **One scheduler** (`llm/scheduler.py`) owns concurrency, budget, time limits, backoff on 429/5xx, model fallback, the cache and the journal. Capacity is reserved for set review and verification.
- **Provider independence is enforced.** `tests/test_llm.py` fails if provider-specific code appears outside `llm/backends/`.
- **Failure paths are first-class.** Each one has a defined report and exit code (`docs/ARCHITECTURE.md` §11), and tests cover every one:
  - unusable input;
  - a missing key;
  - a schema violation;
  - quota and time limits;
  - the verifier unavailable;
  - a fatal error, raised only after parallel calls settle.

## Production readiness

| Concern | How it is handled |
| :--- | :--- |
| Reproducibility | Locked dependencies (`uv.lock`). Each report's passport carries the agent commit, the prompt-bundle hash, the criteria version and the serving model per stage. |
| Determinism | Findings are sorted by source position before numbering, so parallel completion order never changes the report. |
| Token efficiency | 12–14 calls, 140–150k tokens and 4.5–5 minutes per run on the task document. One call per batch of 8 requirements covers every criterion (`stages/review.py`); verification runs only on findings a quote cannot prove (`stages/verify.py::select`); questions are merged in one call; a call budget caps the run (`config.py`, `llm/scheduler.py`). Content-addressed cache: a re-run resumes finished work. |
| Resilience | Backoff with jitter honouring retry hints; budget and time-limit guards that grow with document size; model fallback only for unavailable models, never on throttling. |
| Observability | JSONL journal per attempt (stage, fingerprints, model, timing, tokens, outcome); prompts and responses kept in the git-ignored run directory with keys redacted. |
| Security | Document text is passed as delimited data. No model call has tools. Embedded instructions are reported as findings. HTML in the document is escaped in the report. |
| Quality measurement | `evals/`: golden files with exact anchors for the task document and a foreign-domain document; hand-checked recall, false flags, severity agreement and stability across cache-off runs (`evals/README.md`). |

## Scaling path: LangGraph

The stages carry no orchestration code, so they map one-to-one onto graph nodes over the same typed state (`docs/ARCHITECTURE.md` §9):
- nodes: slice, review fan-out, set review, verify, questions, verdict;
- engine: the planned `engine/graph.py` would be the only module importing LangGraph;
- what it adds: checkpointed, resumable runs and an `interrupt()` for analyst answers.

No stage changes when the graph engine is added. The default engine stays framework-free, so the CLI path has no extra dependency (`docs/DECISIONS.md` D2).

## Conventions for agents working in this repo

- Run `uv run --locked pytest` before and after a change; no test may need an API key.
- Prompts, criteria and markers are generic. Never put a term, id or value from an evaluated document into `prompts/`, `criteria/` or `stages/`; such terms belong only in `evals/golden/`.
- Gates stay pure and are tested on the fake backend; provider types never leave `llm/backends/`.
- Model-facing schemas use the portable subset enforced by `llm/schema.py` (no dict fields, no `oneOf`).
- Never commit `.env`, `runs/`, `out/` or `evals/out/`. `examples/` holds the published report; regenerate it only from a run, never by hand.
