# Evaluation

Golden files in `golden/`, the foreign document in `corpus/`, recorded scores in `results/`.

```
uv run --locked python -m evals.runner rooms requirements --runs 3   # cache off
uv run --locked python -m evals.runner requirements-pdf --runs 1
uv run --locked python -m evals.runner rooms requirements requirements-pdf --rescore   # free: same reports, current golden
```

A fresh run costs about 3.5 minutes and 90k tokens on the foreign document, and 4.5–5 minutes and 140–150k tokens on the sample. The organizer's Markdown sample is [`examples/requirements.md`](../examples/requirements.md); its PDF (`requirements-pdf`) is read from outside this repository and skipped when absent. `--rescore` re-reads the run reports under `evals/out/`, which is git-ignored, so it works only on the machine that made the runs. Decision ids (D…) and section numbers (§…) refer to [`docs/DECISIONS.md`](../docs/DECISIONS.md) and [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md).

## How a run is scored

- **Anchors** are exact quotes. Each must occur once in the document, as Markdown and as PDF, or the golden file is rejected before any model call.
- **A defect is hit** when an open finding (grounded, confirmed or unverified) cites a passage overlapping one of its anchors under an allowed criterion. Trace findings are not matched: one of them cites dozens of requirements.
- **False flags** are open findings on a clean statement, or on a trap anchor under a wrong criterion or as a contradiction.
- **Before verification** counts refuted findings as still open, from the same run.
- **Stability** compares finding keys (block, and block plus criterion) across runs; report ids change between runs and are not used.
- **Limitation.** Overlap plus criterion is an upper bound: a finding about something else that quotes the same sentence counts as a hit, and a whole-block quote can touch a clean statement. Every automatic hit below was therefore read by hand; the hand-checked figures are the ones to quote.

## Recorded on 2026-11-27 (three runs, before the severity change)

Measured at commit `6ac591e` with `gpt-6.1-terra`, cache off. Fixes made afterwards change only questions and rendering, not findings.

| | rooms ×3 | sample, Markdown ×3 | sample, PDF ×1 |
| :--- | :--- | :--- | :--- |
| Defect recall, automatic (golden v2) | 1.0, 0.89, 0.89 | 0.8, 0.9, 0.8 | 0.9 |
| Defect recall, hand-checked (v2) | **0.89, 0.89, 0.78** | **0.8, 0.8, 0.8** | **0.8** |
| Defect recall, automatic (golden v1) | — | 0.727, 0.818, 0.727 | 0.818 |
| Recall before verification (v2) | same as after | same as after | same as after |
| Missed (hand-checked) | who confirms a booking (2 of 3), reporting placeholder (2 of 3) | unit conversion (3 of 3), testing placeholder (3 of 3) | unit conversion, testing placeholder |
| False flags | 2, 1, 2 | 1, 2, 2 | 1 |
| Slice recall | 1.0 | 1.0 | 1.0 |
| Evidence gate pass share | 0.98–1.0 | 0.98–1.0 | 0.98 |
| Question coverage, hand-checked | 0.8, 1.0, 0.8 | 0.875 | 0.875 |
| Open findings, of which critical | 51–52, 25–28 | 49, 23–24 | 49, 21 |
| Severity vs golden (same / higher / lower) | 3/5/1, 1/6/1, 2/5/1 | 3/4/1, 2/4/3, 3/4/1 | 3/4/2 |
| Calls; seconds; tokens in / out | 9; 317–345; 42k / 41–42k | 12–13; 381–426; 80–86k / 55–59k | 12; 366; 83k / 53k |
| Stability, block / block+criterion | 0.90 / 0.72 | 0.77 / 0.57 | — |
| Verdict, as recorded | insufficient ×3 | blocked ×3 | insufficient |
| Verdict under D16, recomputed from the same findings | blocked ×3 | blocked ×3 | blocked |

**What the hand check changed.**
- *Sample, testing placeholder.* It was "hit" in two runs by a finding about acceptance-criteria coverage whose quote overlaps the anchor. It was never actually found.
- *Rooms, who confirms a booking.* It was "hit" in runs 1 and 3 by findings about the statement being compound and about who the participants are. Neither names who confirms.
- *Rooms, question coverage.* The "who confirms" question was really asked only in run 2.
- *Rooms, cancellation window.* Automatic and hand check agree that it was found in all three runs, but the agent frames it as an unclear gap between the 24-hour and 2-hour rules, not as a conflict. That is a fair reading of the same defect.

Per-run tables, false flags with their text, and findings outside the golden file are in `results/three-runs/` (three-run records) and `results/*.md` (latest runs).

## What the numbers say

- **Recall is about 0.8 and stable.**
  - On the sample, the same 8 of 10 required defects are found in every run.
  - On the foreign document, 7–8 of 9 are found; the embedded instruction is reported in every run.
  - The misses are lone placeholder sections and statements that lack an actor; the sample's unit-conversion gap is missed in every run. By the owner's ruling, no prompt or checklist line is added for it.
- **The verifier changed no recall or false-flag figure under golden v2.**
  - Under v1 it lowered recall on the sample by refuting one golden item in all four runs. On rereading, the refutation was right, so the item moved to `acceptable` (golden v2; reason in the file).
  - It does change verdicts (below) and costs 1–2 calls and about 20k tokens a run. The D7 question "does the verifier pay for itself" stays open; these two documents have no case it is needed for.
- **Severity is inflated.**
  - About half the open findings are critical, and the agent rates a defect higher than the golden file in 4–6 of 9 hits.
  - The criticals come from the model's impact facts mapped by the §5 table, mostly `blocks_test_design` and "two readings" combined with money or access. Confirmed contradictions are a minority.
  - Question priority, derived from severity, inherits this.
- **One inconclusive critical made the verdict "insufficient"** even when confirmed criticals existed: all three rooms runs and the PDF run, as §6 then prescribed. The owner ruled that a confirmed critical decides "blocked" (DECISIONS D16); recomputed from the stored findings, all seven runs are "blocked", with the unsettled criticals listed as reasons.
- **False flags are few and repeat across runs.**
  - A "no priorities" set finding cites one requirement as its example.
  - Two clean statements in the foreign document are flagged as incomplete or unmeasurable.

## Decisions taken in this step

- **Verdict rule (D16, owner's decision).** A confirmed critical gives "blocked" while other criticals are unsettled; coverage gaps still give "insufficient".
- **Re-flag markers stay as they are.** Re-flagged blocks are listed for a human and do not affect the verdict.
  - On the sample, all 8 re-flagged blocks in every run are rows of the review-checklist template, none a requirement.
  - On the foreign document there were none.
  - Slice recall was 1.0 everywhere, so the backstop neither rescued nor hid anything.
- **Stability is acceptable as it is; no sampling change now.**
  - Places are fairly stable: block Jaccard 0.77 on the sample, 0.90 on the foreign document.
  - Criterion labels vary more (0.57, 0.72): the same defect is filed under neighbouring criteria.
  - The set of required defects found differs between runs only on the placeholders and the missing actor.
  - The OpenAI adapter sends no sampling or reasoning setting, so the model's defaults apply. Current OpenAI docs show `reasoning.effort` on the Responses API with default `medium`; whether `temperature` is accepted for this model is not settled there. Pinning `reasoning.effort` explicitly would make runs comparable across default changes. That is a proposal, not a change made here.
- **Questions no longer come from trace findings.** They produced "how should traceability be recorded" questions addressed to nobody (D11).
- **Duplicates.** The fix-first list names each place once, and the summary counts distinct places next to the number of critical findings.
- **Not run:** the one-call baseline and the three-lens comparison (D6). They need extra paid runs and would settle nothing these numbers leave open.

## Severity recalibrated (D17), fresh runs on 2026-11-27

Measured at commit `66234ab`, cache off, one run per document. The three-run records above were moved to `results/three-runs/`; their severities there are recomputed with the new rule from the stored findings (`--rescore --resettle`, no model call).

| | sample, Markdown | sample, PDF | rooms |
| :--- | :--- | :--- | :--- |
| Defect recall, automatic / hand-checked | 0.9 / **0.8** | 0.8 / **0.8** | 0.89 / **0.89** |
| Missed (hand-checked) | unit conversion, testing placeholder | unit conversion, testing placeholder | reporting placeholder |
| Open findings: critical / major / minor | 15 / 34 / 4 | 16 / 28 / 4 | 14 / 32 / 3 |
| Critical before the change (same documents, three-run records) | 23–24 | 21 | 25–28 |
| Severity vs golden v3 (same / higher / lower) | 8 / 0 / 1 | 8 / 0 / 0 | 5 / 0 / 3 |
| False flags | 1 | 2 | 3 |
| Question priority (high / medium) | 13 / 14 | 17 / 13 | 16 / 19 |
| Calls; seconds; tokens in / out | 13; 443; 86k / 59k | 13; 398; 87k / 55k | 9; 305; 41k / 41k |
| Verdict | blocked | blocked | blocked |

- The Markdown run's automatic "unit-conversion" hit is again a finding about whether the stored month includes the year, which quotes the same sentence; by hand it is a miss.
- On the sample, the critical list is now 15 findings in 4 places. Thirteen are confirmed contradictions in 3 places: the month rule against its example, the monthly push limit against the push after a threshold change, and the status-200 example with an error body. The other two are the missing read contract, as incomplete. Ambiguities that only touch money, such as which amount the push carries or when a refund counts, are now major.
- Severity agreement is measured against golden v3, whose labels apply the same README classes. It is therefore partly circular: it shows the agent applies the rule consistently, not that the rule is right. The earlier "higher than golden in 4–6 of 9" was measured against labels that predate this reading and is superseded.
- Rooms: the agent rates 3 of the 8 golden-critical defects major, and on all three the model answered `blocks_test_design` false.
  - "Быстро" was judged testable because section 5 gives 2 seconds; availability likewise.
  - The cancellation window was filed as an incomplete relation between two rules, not as a contradiction.
  - The model's fact call decides, not a code path. If this repeats on more documents, it is the condition under which D17 reverses.
- No finding in the ten saved runs is both blocking and a contradiction claim, so the class order (contradiction first) demotes nothing.
- On the organizer's document the critical list holds no unverifiable entry. Its only incomplete entry is the missing read contract. About 25 incomplete findings stay major, among them:
  - which amount the push carries;
  - whether the stored month includes the year;
  - the Prod URL dash;
  - the missing refund and event contracts.
- Critical places per run on the sample, all ten runs: the month rule against its example, the monthly push limit, the status-200 error example, and the missing read contract (cited from one or two blocks). Single runs add one more place: the switch check, the 200/201 sentence, or the 400 example.
- The critical list prints one line per place, with the other finding ids about that place appended.
- Question priority is still mostly high and medium: priority follows linked findings, which on these defect-dense documents are rarely minor.

## Speed: concurrency 8, set review first, trace in its own call (2026-11-27)

Measured at commit `f62ad1e`, cache off, against the fresh runs above (`results/before-speed/`). Hand-checked.

| | sample, Markdown ×2 | sample, PDF ×1 | rooms ×2 |
| :--- | :--- | :--- | :--- |
| Seconds, before → after | 443 → 274, 300 | 398 → 311 | 305 → 213, 209 |
| Calls; tokens in / out | 12–14; 84–96k / 52–56k | 13; 91k / 55k | 10; 48k / 40–41k |
| Defect recall, hand-checked (before: 0.8 / 0.8 / 0.78–0.89) | 0.8, 0.9 | 0.8 | 0.89, 0.78 |
| Severity vs golden v3 (same / higher / lower) | 8/0/0, 8/0/2 | 8/0/0 | 5/0/3, 5/0/3 |
| Critical places | the same four core places as before | same | same seeded blockers |
| Question coverage | 0.875, 1.0 | 0.875 | 1.0 |
| Stability, block / block+criterion | 0.82 / 0.48 | — | 0.88 / 0.72 |

- **About 30% faster with no quality change beyond run-to-run noise.** Set review used to wait for a slot behind the review batches (it started at 150 s in a 398 s run). It now starts with them, and its longest part, the trace table, runs as a separate call.
- **Testing placeholder:** run 2 on Markdown found it for the first time ("Раздел тестирования оставлен для заполнения").
- **Unit conversion:** the automatic "hit" in that run is again a finding about the sent flag that quotes the same sentence; still missed.
- **False flags are up (sample 2–3, PDF 4), mostly from one scoring artifact.** Month-boundary findings quote the whole Ф-2 block, which contains the clean sentence about transfers. The genuine false flags are the two seen before: the "no priorities" example and the switch-check gap.
- **Input tokens rise by about 5–10%,** because the trace call repeats the stable prompt prefix.
- **Criterion-label stability is lower (0.48)** over only two runs; place stability is higher (0.82). Neither moves recall.

## Golden file changes

| Version | Change | Reason |
| :--- | :--- | :--- |
| requirements v2 | `forbidden-vs-not-found` moved from required to acceptable | The document states 404 for a foreign card as an explicit special rule. The verifier refuted the "conflicts with 403" reading in all four runs, and that refutation is right. |
