# Decision log

Each entry records what was decided, why, and what would reverse it. The architecture is in [ARCHITECTURE.md](ARCHITECTURE.md).

## D1. A deterministic workflow

- **Decision.** Fixed stages with code gates between them, parallel fan-out inside stages, one selective verifier. Code owns the control flow; the model answers narrow, typed questions inside a stage.
- **Why.** The steps of a requirements review are known before the run starts. A deterministic workflow covers every requirement and every report section, keeps the number of calls bounded (12–14 on the task document), and has gates that can be tested without a model. Each gate also stops errors from passing to the next stage, which is how the workflow keeps hallucinated findings out of the report.
- **Reverses if.** The product gains a task whose steps depend on what the model finds, such as tracing a requirement through several external documents.

## D2. No framework on the default path; LangGraph as the second engine

- **Decision.** The default engine is a sequential runner over framework-free stage functions. LangGraph is the planned second engine, behind `--engine graph`, with exactly one module importing it.
- **Why.** A file-in, file-out review needs no framework, and the call cache already makes a re-run resume finished work. LangGraph earns its place when a review must pause for an analyst's answers and resume after a process restart; its checkpointer and `interrupt()` give that without a home-grown run store.
- **Promotion to default requires** two fake-backend tests: recovery after an injected 429 and a kill with no repeated work, and identical reports from both engines for the same answers.

## D3. Planning stays in code

- **Decision.** No planning tool, virtual filesystem or model-spawned sub-agents.
- **Why.** Letting the model plan the run makes coverage vary between runs, spends more calls on rate-limited keys, and gives no code-level guarantee that the required report sections exist.

## D4. A thin dependency set

- **Decision.** The provider SDKs, Pydantic, pdfplumber, a Markdown parser and a few small utilities (`pyproject.toml`). No agent SDK.
- **Why.** A heavyweight agent SDK brings a web-server stack and its own session model to a batch job, pins provider SDK versions below the current ones, and would need a translation layer for every backend. The pipeline needs none of its features.

## D5. Our own model port; any supported API key

- **Decision.** One `Backend.complete` interface with OpenAI, Gemini and Anthropic adapters. An OpenAI base URL reaches compatible services. The backend is chosen in `.env`, and a key alone is enough.
- **Why.** Provider independence is a rule the tests enforce: no stage, prompt, gate or report section may depend on one provider. Thin adapters behind our port are easier to test than a universal gateway library with a hundred transitive dependencies. Every adapter passes the same contract test.

## D6. One combined checklist per batch of eight requirements

- **Decision.** One review call per batch of up to eight requirements, covering every requirement-level criterion; batches run in parallel.
- **Why.** A single call over all requirements loses recall; one call per criterion multiplies calls beyond what free tiers allow. Separate lenses remain possible as a profile setting.

## D7. Verification scope

- **Decision.** Verify the findings a quote alone cannot prove:
  - findings relating two places;
  - findings asserting absence;
  - contradictions;
  - every critical finding;
  - local findings whose cited clause carries a condition or exception marker.
- **Rules.**
  - A missing verdict yields `unverified`, never approval and never deletion.
  - A refutation must quote a passage that passes the evidence gate.
  - A contradiction must name the shared entity and conditions and cite both sides.

## D8. Evidence gate: exact match only

- **Decision.** Exact match on reversibly normalised text inside the cited block. A wrong block id may be corrected only when a long quote is unique in the document. Nothing fuzzy is accepted.
- **Why.** Fuzzy acceptance fails on the cases that matter: removing "not" from a sentence still scores above 0.93 similarity.

## D9. Coverage is checked in code and is not treated as sufficient

- **Decision.** Every block gets a disposition. Dismissed blocks that carry normative markers are re-flagged for a human, and non-requirement dispositions are listed in the report. Slice recall is measured against golden files.
- **Measured.** Slice recall was 1.0 on both eval documents. On the organizer's sample the re-flagged blocks are rows of a review-checklist template, so re-flagging stays a listing and does not change the verdict.

## D10. Severity from facts, verdict from coverage, both in code

- **Decision.** The model answers factual impact questions per finding and code maps them to severity (the mapping is D17). The verdict has four states and cannot be "ready" on an incomplete run.
- **Why.** Model-assigned severity drifts between runs and documents; factual answers mapped by a table do not.

## D11. Clarifying questions

- **Decision.** Candidates come from the review, from set conflicts and gaps, from inconclusive verifications and from concrete missing facts. One merge-and-sharpen call follows, then a code gate.
- **Rules.**
  - No model-written default answer.
  - Evidence is inherited from the sources.
  - At least two options with different observable outcomes and a named role.
  - Questions about the document's structure (trace links) are not asked, because nobody owns their answer.

## D12. Model fallback only for an unavailable model

- **Decision.** A fallback list in `.env`, plus each adapter's built-in defaults, used when the configured model is unknown, retired or not permitted. Never on 429.
- **Why.** Model ids are retired on the provider's schedule; falling back on throttling would burn quota and mix judgements from different models.

## D13. PDF through `pdfplumber`; no OCR

- **Why.** MIT licence; tables come out as rows and cells with their header. A model transcription of a scan cannot serve as evidence, so a scan gets a diagnostic report.

## D14. Persistence: a call cache and a journal

- **Decision.** The sequential engine resumes by re-running over a content-addressed cache of validated results. An attempt journal records every call. The graph engine will use LangGraph's checkpointer.

## D15. Python 3.12 through `uv`; the organizer's variable names

- **Decision.** `requires-python = ">=3.12"`, a committed lockfile, and the variable names from the organizer's `.env.example` (`GEMINI_API_KEY`/`GEMINI_MODEL`, `OPENAI_API_KEY`/`OPENAI_MODEL`, `ANTHROPIC_API_KEY`/`ANTHROPIC_MODEL`).

## D16. A confirmed critical decides "blocked"

- **Decision.** On a complete run, one confirmed critical gives «Начинать нельзя: есть блокеры». Criticals the verifier could not settle are listed among the reasons. Coverage gaps still give «Недостаточно данных».
- **Why.** Settling the open criticals cannot make the outcome better than "blocked"; reporting "insufficient" would understate what the run has shown.

## D17. Severity follows the task's own definition of a critical defect

- **Decision.** The task names critical defects as unverifiable, contradictory and incomplete formulations. Code assigns each finding one of those classes from its criterion and defect type. A finding is critical only if it is a contradiction confirmed on both sides, or an unverifiable or incomplete formulation for which no pass/fail test can be written until it is fixed.
- **Why.** An earlier rule also made "two readings × money" critical. On a banking document almost every statement touches money, so half of all findings were critical and the list stopped ranking. With the class gate, the organizer's sample shows 10–16 critical findings per run. They fall in 4–7 places: the same four core places in every run (the month rule against its example, the monthly push limit, the error example under status 200, the missing read contract), plus one to three that vary between runs.

## D18. Eight parallel calls; set review first; the trace table in its own call

- **Decision.** OpenAI and Anthropic default to 8 concurrent calls; Gemini defaults to 1 for free-tier limits. Set review is scheduled before the review batches and runs as a main call plus a trace call in parallel.
- **Why.** Runs became about 30% faster (4.5–5 minutes on the sample) with recall, severity agreement and the critical places unchanged.
