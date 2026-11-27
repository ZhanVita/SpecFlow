# Evaluation

Golden files in `golden/`, the foreign document in `corpus/`, recorded scores in `results/`.

```
uv run --locked python -m evals.runner rooms requirements --runs 3   # cache off; ~6 min and ~100k tokens a run
uv run --locked python -m evals.runner requirements-pdf --runs 1
uv run --locked python -m evals.runner rooms requirements requirements-pdf --rescore   # free: same reports, current golden
```

The organizer's sample (`requirements`, `requirements-pdf`) is read from outside this repository and skipped when absent.

## How a run is scored

- **Anchors** are exact quotes; each must occur once in the document (Markdown and PDF), or the golden file is rejected before any model call.
- **A defect is hit** when an open finding (grounded, confirmed or unverified) cites a passage overlapping one of its anchors under an allowed criterion. Trace findings are not matched: one of them cites dozens of requirements.
- **False flags** are open findings on a clean statement, or on a trap anchor under a wrong criterion or as a contradiction.
- **Before verification** counts refuted findings as still open, from the same run.
- **Stability** compares finding keys (block, and block plus criterion) across runs; report ids change between runs and are not used.

## Recorded on 2026-11-27 (golden v2, `gpt-6.1-terra`, cache off)

| | rooms ×3 | sample, Markdown ×3 | sample, PDF ×1 |
| :--- | :--- | :--- | :--- |
| Defect recall | 1.0, 0.89, 0.89 | 0.8, 0.9, 0.8 | 0.9 |
| Recall before verification | same | same | same |
| Missed | reporting placeholder (2 of 3) | unit conversion (3 of 3), testing placeholder (2 of 3) | unit conversion |
| False flags | 2, 1, 2 | 1, 2, 2 | 1 |
| Slice recall | 1.0 | 1.0 | 1.0 |
| Evidence gate pass share | 0.98–1.0 | 0.98–1.0 | 0.98 |
| Question coverage | 1.0 | 0.875 | 0.875 |
| Open findings, of which critical | 51–52, 25–28 | 49, 23–24 | 49, 21 |
| Severity vs golden (same / higher / lower) | 3/5/1, 1/6/1, 2/5/1 | 3/4/1, 2/4/3, 3/4/1 | 3/4/2 |
| Calls; seconds; tokens in / out | 9; 317–345; 42k / 41–42k | 12–13; 381–426; 80–86k / 55–59k | 12; 366; 83k / 53k |
| Stability, block / block+criterion | 0.90 / 0.72 | 0.77 / 0.57 | — |
| Verdict | insufficient ×3 | blocked ×3 | insufficient |

Per-run tables, the false flags with their text, and the findings outside the golden file are in `results/*.md` and `results/*.json`.

## What the numbers say

- **Recall is good and stable on what the agent finds.** Every required defect but two is hit in every run on both documents. The misses are lone placeholder sections (found in one run of three) and the sample's unit-conversion gap, which no generic prompt line finds; by the owner's ruling no prompt or checklist line is added for it.
- **The verifier did not change recall or false flags** on these documents (before = after). It refuted one golden item in all four sample runs; on rereading the refutation was right, and that item was moved to `acceptable` (golden v2, reason in the file). The D7 question "does the verifier pay for itself" is therefore open: on these two documents it cost about 1–2 calls and 20k tokens a run and changed only the verdicts.
- **Severity is inflated.** About half the open findings are critical, and the agent rates a defect higher than the golden file in 4–6 of 9 hits. The criticals come from the model's impact facts (`blocks_test_design`, and "two readings" with money or access) mapped by the §5 table, not from confirmed contradictions. Question priority, derived from severity, inherits this.
- **One inconclusive critical makes the verdict "insufficient"** even when confirmed criticals exist (all three rooms runs, the PDF run), as §6 prescribes.
- **False flags are few and repeatable:** a "no priorities" set finding that cites a requirement as its example; two clean statements in the foreign document flagged as incomplete or unmeasurable.

## Decisions taken in this step

- **Re-flag markers stay as they are.** Re-flagged blocks are listed for a human and do not affect the verdict. On the sample all 8 re-flagged blocks in every run are rows of the review-checklist template, none a requirement; on the foreign document there were none; slice recall was 1.0 everywhere, so the backstop neither rescued nor hid anything.
- **Questions no longer come from trace findings:** they produced "how should traceability be recorded" questions addressed to nobody (D11).
- **Duplicates:** the fix-first list names each place once, and the summary counts distinct places next to the number of critical findings.
- **Not run:** the one-call baseline and the three-lens comparison (D6). They need extra paid runs and decide nothing the numbers above leave open.

## Golden file changes

| Version | Change | Reason |
| :--- | :--- | :--- |
| requirements v2 | `forbidden-vs-not-found` moved from required to acceptable | The document states 404 for a foreign card as an explicit special rule; the verifier refuted the conflict reading in all four runs, and that refutation is right. |
