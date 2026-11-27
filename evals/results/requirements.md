# requirements: requirements.md against requirements.yaml

Recorded 2026-11-27T21:21:36+05:00; 1 run(s), cache off; golden version 3.

| Metric | run 1 |
| :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры |
| Calls / cache hits | 13 / 0 |
| Seconds | 442.7 |
| Tokens in / out | 85855 / 58559 |
| Requirements extracted | 60 |
| Slice recall | 1.0 |
| Defect recall | 0.9 |
| Defect recall by severity | critical 5/5, major 4/5 |
| Defect recall before verification | 0.9 |
| Found under another criterion | — |
| Missed | test-section-placeholder |
| Open findings by severity | critical 15, major 34, minor 4 |
| Severity vs golden (same / higher / lower) | 8 / 0 / 1 |
| False flags (clean + traps) | 1 |
| False flags before verification | 1 |
| Real defects refuted by the verifier | — |
| Open findings / not matching the golden file | 53 / 9 |
| Evidence gate pass share | 1.0 |
| Question coverage | 0.875 (27 asked) |
| Re-flagged blocks (real requirement) | 8 (0) |

## False flags, run 1

- clean «По умолчанию уведомление выключено.»: S-001 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']
