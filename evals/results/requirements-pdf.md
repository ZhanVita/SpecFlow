# requirements-pdf: requirements-clean.pdf against requirements.yaml

Recorded 2026-11-27T20:51:35+05:00; 1 run(s), cache off; golden version 2, rescored 2026-11-27T20:53:40+05:00.

| Metric | run 1 |
| :--- | :--- |
| Verdict | Недостаточно данных для вывода |
| Calls / cache hits | 12 / 0 |
| Seconds | 365.8 |
| Tokens in / out | 82689 / 53490 |
| Requirements extracted | 57 |
| Slice recall | 1.0 |
| Defect recall | 0.9 |
| Defect recall by severity | critical 2/3, major 7/7 |
| Defect recall before verification | 0.9 |
| Found under another criterion | — |
| Missed | unit-conversion |
| Open findings by severity | critical 21, major 18, minor 10 |
| Severity vs golden (same / higher / lower) | 3 / 4 / 2 |
| False flags (clean + traps) | 1 |
| False flags before verification | 1 |
| Real defects refuted by the verifier | — |
| Open findings / not matching the golden file | 49 / 7 |
| Evidence gate pass share | 0.982 |
| Question coverage | 0.875 (31 asked) |
| Re-flagged blocks (real requirement) | 8 (0) |

## False flags, run 1

- clean «По умолчанию уведомление выключено.»: S-003 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']
