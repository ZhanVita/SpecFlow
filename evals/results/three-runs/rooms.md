# rooms: rooms.md against rooms.yaml

Recorded 2026-11-27T20:25:12+05:00; 3 run(s), cache off; golden version 2, rescored 2026-11-27T21:13:57+05:00.

| Metric | run 1 | run 2 | run 3 |
| :--- | :--- | :--- | :--- |
| Verdict | Недостаточно данных для вывода | Недостаточно данных для вывода | Недостаточно данных для вывода |
| Calls / cache hits | 9 / 0 | 9 / 0 | 9 / 0 |
| Seconds | 316.6 | 322.5 | 344.9 |
| Tokens in / out | 42468 / 41203 | 42380 / 42379 | 42494 / 41851 |
| Requirements extracted | 29 | 31 | 30 |
| Slice recall | 1.0 | 1.0 | 1.0 |
| Defect recall | 1.0 | 0.889 | 0.889 |
| Defect recall by severity | critical 8/8, major 1/1 | critical 7/8, major 1/1 | critical 7/8, major 1/1 |
| Defect recall before verification | 1.0 | 0.889 | 0.889 |
| Found under another criterion | — | — | — |
| Missed | — | reporting-tbd | reporting-tbd |
| Open findings by severity | critical 15, major 31, minor 5 | critical 19, major 29, minor 3 | critical 16, major 32, minor 4 |
| Severity vs golden (same / higher / lower) | 6 / 0 / 3 | 7 / 0 / 1 | 5 / 0 / 3 |
| False flags (clean + traps) | 2 | 1 | 2 |
| False flags before verification | 2 | 1 | 2 |
| Real defects refuted by the verifier | — | — | — |
| Open findings / not matching the golden file | 51 / 3 | 51 / 2 | 52 / 3 |
| Evidence gate pass share | 0.982 | 1.0 | 1.0 |
| Question coverage | 1.0 (40 asked) | 1.0 (38 asked) | 1.0 (38 asked) |
| Re-flagged blocks (real requirement) | 0 (0) | 0 (0) | 0 (0) |

## Stability

- Finding keys (block, criterion): mean Jaccard 0.715, min 0.673.
- Finding keys (block): mean Jaccard 0.895, min 0.846.
- Required defects hit in every run: appendix-missing, availability, cancel-window, confirm-actor, delete-body, embedded-instruction, fast-list, max-duration.
- Hit in some run: appendix-missing, availability, cancel-window, confirm-actor, delete-body, embedded-instruction, fast-list, max-duration, reporting-tbd.

## False flags, run 1

- clean «Бронь создаётся на интервал, кратный 30 минутам.»: F-004 complete (confirmed) ['Бронь создаётся на интервал, кратный 30 минутам.']
- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-019 verifiable (confirmed) ['Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.']

## False flags, run 2

- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-025 verifiable (grounded) ['Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.']

## False flags, run 3

- clean «Бронь создаётся на интервал, кратный 30 минутам.»: F-004 complete (confirmed) ['Бронь создаётся на интервал, кратный 30 минутам.']
- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-024 verifiable (confirmed) ['Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.']
