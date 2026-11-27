# SpecFlow architecture

SpecFlow reviews a requirements document before development starts and writes a report in Russian. This document describes how it works. The reasons behind each choice are in [DECISIONS.md](DECISIONS.md); measured quality is in [`evals/README.md`](../evals/README.md).

## 1. Shape

- **A fintech agent on a deterministic workflow.** A fixed chain of typed stages with code gates between them, two parallel fan-outs, and one selective verification step. The steps of a requirements review are known in advance, so code owns the control flow and the model answers narrow questions inside each stage. This keeps unsupported findings out of the report (every quote is matched exactly) and keeps token use low: 12–14 calls per run on the task document (D1).
- **Division of labour.** The model proposes: requirement boundaries, findings, impact facts, counter-evidence, questions. Code decides: order, coverage, evidence, severity, the verdict and the report layout.
- **Stages are plain async functions over Pydantic models.** Every gate is a pure function tested without a model. The orchestration engine is a thin layer over the stages (§9).
- **Provider-agnostic model access** through our own port, with adapters for OpenAI, Gemini and Anthropic (§8).

## 2. Pipeline

```mermaid
flowchart TD
    A[Input: PDF, Markdown, text] --> B[Ingest: blocks with page and line]
    B --> C{Intake gate}
    C -- unusable --> D[Diagnostic report, exit 2, no model call]
    C -- usable --> E[Slice: blocks to requirements]
    E --> F[Set review: conflicts, gaps, set issues]
    E --> G[Set review: trace table]
    E --> H[Review: batches of 8 requirements]
    F --> I[Evidence gate]
    G --> I
    H --> I
    I --> J[Verify: try to refute selected findings]
    J --> K[Severity: code, from defect class and facts]
    K --> L[Questions: merge, sharpen, gate]
    L --> M[Verdict: code, four states]
    M --> N[report.md, report.html, report.json]
```

| # | Stage | Who | Gate enforced in code |
|---|---|---|---|
| 0 | Preflight | code | Input exists; output path differs from input and is writable. |
| 1 | Ingest | code | Per-page extraction accounting; tables as rows with their header; explicit UTF-8. |
| 2 | Intake gate | code | Missing, empty, encrypted, corrupt, textless, too large: a Russian diagnostic report, exit 2, no model call. Partly unreadable files continue with the pages named. |
| 3 | Slice | 1 call per window | Every block gets a disposition; quotes are exact substrings; a normative block is never silently dropped; dismissed blocks with normative markers are re-flagged for a human; report ids are assigned by code in source order. |
| 4 | Review | 1 call per batch of ≤ 8, in parallel | Every requirement comes back or gets one repair, else it is `unchecked`; a criterion is `violated` only with a grounded finding. |
| 5 | Set review | 1 main call + 1 trace call per 80 requirements, in parallel | A conflict cites both sides as two different passages and names the shared entity and conditions; a gap cites the obligating passage and the searched scope; one trace row per requirement, else one repair, else that scope is unchecked. |
| 6 | Evidence gate | code | Exact match on reversibly normalised text in the cited block; a long quote cited from the wrong block may move to the one block that holds it. Nothing fuzzy is accepted (D8). |
| 7 | Verify | 1 batched call per 40 findings | Missing verdict → `unverified`; a refutation must quote a passage that passes the evidence gate; a refutation that fails the gate leaves the finding `unverified` (D7). |
| 8 | Severity | code | Defect class and impact facts mapped by a table (§5). |
| 9 | Questions | 1 call + code | Evidence inherited from sources; a named role; at least two options with different observable outcomes (§7). |
| 10 | Verdict | code | Four states (§6). |
| 11 | Render | code | Seven sections; quotes cut from source spans; document text escaped; atomic write; `report.html` (visual summary, no model call) and `report.json` beside the report. |

On the organizer's sample a run makes 12–14 model calls and takes 4.5–5 minutes with `gpt-6.1-terra`; set review starts together with the review batches, and verify and questions follow (D18).

### What gets verified

A quote proves a sentence exists; it cannot prove that two sentences conflict or that something is absent. So the verifier looks at findings that relate two places, findings that assert absence, contradictions, every critical finding, and local findings whose cited clause carries a condition or exception marker («кроме», «если», «только», "unless"…). Other local findings stand on the evidence gate.

### Determinism

Findings are sorted by source position and criterion before de-duplication and numbering, so parallel batches finishing in another order cannot change the report.

## 3. Criteria

`criteria/criteria.yaml` is data: id, standard reference, scope, assessability, meaning and a checklist of concrete questions.

| Scope | Source | Criteria |
|---|---|---|
| Requirement | ISO/IEC/IEEE 29148:2018 §5.2.5 | Appropriate, Unambiguous, Complete, Singular, Verifiable; Necessary, Feasible, Correct, Conforming need outside context and are stated once at document level |
| Set | ISO/IEC/IEEE 29148:2018 §5.2.6 | Complete, Consistent, Feasible, Comprehensible, Able to be validated |
| Set | IEEE Std 830-1998 §4.3 | Traceable, Modifiable, Ranked for importance |

No checklist, marker or prompt names a term from any document the agent is evaluated on.

## 4. Data model

Pydantic v2 with `extra="forbid"` and enums for every status (`models.py`). Ids and timestamps are assigned by code.

| Type | Holds |
|---|---|
| `Block` | id, kind, section path, page, lines, table header and cells, text |
| `Span` | block id, offsets, text cut from the source |
| `Requirement` | report id, document id when present, kind, spans, summary |
| `Finding` | scope, requirement ids, criterion, defect type, evidence spans, explanation, consequence, impact facts, severity, status, verification |
| `SetReviewResult` | set findings, per-criterion results, trace rows, comparisons attempted, unchecked scopes, rejected findings |
| `VerifyResult` | selected findings, outcomes, severity counts before and after |
| `Question` | stable id, role, text, evidence, options with observable outcomes, priority, linked findings |
| `RunPassport` | document and hash, date, backend, configured and serving models, agent version (git commit), prompt-bundle hash, criteria version, calls, tokens, cache hits, degraded stages |

## 5. Severity

The model never names a severity. It answers factual impact questions per finding (blocks test design, two readings differ in behaviour, affects money or balance, affects security or personal data, contradicts other text, cosmetic only); code maps them.

The task statement defines the critical defects: «непроверяемые, противоречивые, неполные формулировки». Code puts every finding into one of those classes from its criterion and defect type:

- **contradictory**: a set conflict, a contradiction defect, or "contradicts other text";
- **unverifiable**: the verifiability criterion, or an untestable, unmeasurable or vague formulation;
- **incomplete**: the completeness criteria, a placeholder, an undefined term, a missing value, condition, actor, boundary, error case or reference;
- **other**.

| Severity | Rule |
|---|---|
| Critical | A contradiction confirmed by the verifier with both sides quoted; or an unverifiable or incomplete formulation on a normative requirement for which no pass/fail test can be written until it is fixed |
| Major | Any other finding of the three classes; two readings that differ in behaviour; a blocked test in another class; a broken trace link; a defect touching money or access; a design decision the need does not call for; an instruction inside the document |
| Minor | Cosmetic; wording with one reasonable reading |

The summary lists the critical defects grouped under the three classes, one line per place in the document (D17).

## 6. Verdict

Computed in code from findings and coverage (`stages/verdict.py`).

| Decision | Condition |
|---|---|
| «Недостаточно данных для вывода» | A requirement `unchecked`, a set scope unchecked, unreadable pages or blocks without a decision; or an unverified critical while no critical is confirmed |
| «Начинать нельзя: есть блокеры» | Complete coverage and at least one confirmed critical; unsettled criticals are listed as reasons (D16) |
| «Можно начинать с оговорками» | No critical; open majors, open high-priority questions, or findings the verifier could not reach |
| «Можно начинать разработку и тестирование» | No critical, no major, no high-priority question |

The fix-first list names each place once, most severe and confirmed first.

## 7. Clarifying questions

- **Sources, collected by code:**
  - question candidates drafted by the review;
  - open set conflicts and gaps;
  - every inconclusive verification;
  - every criterion the review could not judge, with the concrete missing fact.
  Trace findings describe the document's structure and produce no question.
- **One merge-and-sharpen call returns source ids, not quotes.** A question's evidence is the union of its sources' grounded spans, so merging cannot lose or invent evidence. Roles come from a closed list.
- **Code gate:** evidence maps to a requirement or to the set; a role is named; at least two options lead to different observable outcomes. A review candidate that no accepted question covers passes through on its own.
- **Priority is computed in code** from linked findings and stated facts; the model never names it. No default answer is ever suggested.
- **Ids** are a stable hash of the evidence blocks and the criterion group.
- **The call can be switched off** (`SPECFLOW_QUESTION_CALL=0`). Then, and on any failure, the review's candidates go through the same gate unmerged.

## 8. Model access

```
stage ──► structured(schema) ──► Scheduler ──► Backend (openai | gemini | anthropic | fake)
                                   │
            attempts · reserved capacity · time limit · pacing · backoff · fallback · cache · journal
```

- **Port.** `Backend.complete(ModelRequest) -> ModelResult`, with declared capabilities (native schema, usage reporting, default concurrency). Provider types never leave the adapter. A test enforces that no stage imports a provider SDK.
- **Structured helper.** Sends a portable JSON schema derived from the Pydantic model. Validates every answer with Pydantic, makes one repair attempt with the validation errors, and retries once with a larger budget on truncation. If a provider rejects the schema, it switches to prompted JSON for the rest of the run.
- **Scheduler.** The single owner of attempts, concurrency (8 for OpenAI and Anthropic, 1 for Gemini by default), the run's time limit, and backoff with jitter on 429/5xx/timeouts, honouring retry hints. Capacity is reserved for set review and verification so review batches cannot starve them.
- **Model fallback** happens only when a model is unknown, retired or not permitted, never on throttling. The passport names the model that served each stage.
- **Backend selection.** `LLM_BACKEND` if set, otherwise the one provider whose key is present. Several keys without `LLM_BACKEND` is a configuration error with a one-line fix. Each adapter has a default model: `gpt-6.1-terra`, `gemini-4-hydrogen`, `claude-opus-5-5`. `OPENAI_BASE_URL` points the OpenAI adapter at any service implementing the Responses API.
- **Contract test.** Every adapter passes the same one: a schema-constrained call, a repair, throttling, an unavailable model, a refusal.
- **Cache.** Content-addressed on disk and keyed by backend, model, prompt, schema and settings; it stores only validated results. Re-running the same command resumes from it.
- **Journal.** One JSONL line per attempt; prompts and responses are kept in the git-ignored run directory with keys redacted.

## 9. Engines

The default engine (`engine/sequential.py`) runs the stages in order over a typed `RunState`, with `asyncio` fan-out inside stages and between review and set review. It has no framework dependency.

The stages are framework-free functions with explicit inputs and outputs, so they map one-to-one onto graph nodes:

| Node | Function | Reads | Writes |
|---|---|---|---|
| slice | `run_slice` | document | `SliceResult` |
| review | `run_review` | document, requirements | `ReviewResult` |
| setreview | `run_setreview` | document, slice | `SetReviewResult` |
| verify | `run_verify` | document, requirements, findings | findings, `VerifyResult` |
| questions | `run_questions` | requirements, reviews, findings | `QuestionsResult` |
| verdict | `decide` | findings, coverage | `Verdict` |

The planned second engine is LangGraph, in `engine/graph.py`, the only module allowed to import it. It would be selected with `--engine graph` and installed as an optional extra.
- **What it adds:** durable checkpoints, and an `interrupt()` before the answers recheck. This is for a service where a review pauses for an analyst and resumes after a restart.
- **What stays the same:** it calls the same stage functions, so adding it means writing the node wiring, not changing a stage.
- **When it can become the default:** after an equivalence test on the fake backend shows the same report from both engines, and a recovery test (an injected 429, then a killed process) shows no finished call is repeated.

## 10. Ingest

- **Markdown and text** are parsed directly into blocks with line numbers. Inline markup is removed from the matched text, and the line range still points at the raw file.
- **PDF** is read with `pdfplumber`: text by page, tables as rows and cells with their header, repeated page furniture removed. Block identity rests on page and line, not on the guessed heading level.
- **Normalisation for matching** covers whitespace, line breaks inside cells, non-breaking spaces, typographic quotes and dashes, and soft hyphens. It is reversible, so the report always shows the original text.
- **Scans** get a diagnostic report. A model transcription cannot serve as evidence.

## 11. Failure behaviour

| Situation | Result |
|---|---|
| File missing, empty, encrypted, corrupt, textless | Russian diagnostic report at the requested path; exit 2; no model call |
| Some pages unreadable | The readable part is reviewed; the pages are named; verdict «недостаточно данных» |
| Key missing or model rejected | One-line fix; exit 3; checked after the input is diagnosed |
| Schema violation | One repair; then the stage is marked degraded and the affected items `unchecked` |
| Quota or time limit | Partial report from finished work; degraded stages listed; a re-run resumes from the cache |
| Verifier unavailable | Selected findings become `unverified`; the verdict cannot be "ready" |
| Questions call fails | Review candidates go through the gate unmerged; the report and verdict are kept |
| Instructions inside the document | Treated as text and reported as a finding; no model call has tools |

Exit codes: 0 review completed, 2 unusable input, 3 configuration, 4 incomplete review.

## 12. Evaluation

Golden files for the organizer's document and for a document written in another domain hold:
- expected requirements and required defects by exact anchor, with allowed criteria and expected severity;
- acceptable findings;
- clean statements and traps;
- expected questions.

The runner scores `report.json` on:
- slice recall, defect recall by severity, before and after verification;
- false flags;
- severity agreement, evidence-gate pass share and question coverage;
- stability across cache-off runs, keyed on place rather than report id.

Every automatic hit is also read by hand. The numbers and their limits are in [`evals/README.md`](../evals/README.md).
