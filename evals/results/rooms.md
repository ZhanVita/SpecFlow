# rooms: rooms.md against rooms.yaml

Recorded 2026-11-27T20:25:12+05:00; 3 run(s), cache off; golden version 1, rescored 2026-11-27T20:53:39+05:00.

| Metric | run 1 | run 2 | run 3 |
| :--- | :--- | :--- | :--- |
| Verdict | Недостаточно данных для вывода | Недостаточно данных для вывода | Недостаточно данных для вывода |
| Calls / cache hits | 9 / 0 | 9 / 0 | 9 / 0 |
| Seconds | 316.6 | 322.5 | 344.9 |
| Tokens in / out | 42468 / 41203 | 42380 / 42379 | 42494 / 41851 |
| Requirements extracted | 29 | 31 | 30 |
| Slice recall | 1.0 | 1.0 | 1.0 |
| Defect recall | 1.0 | 0.889 | 0.889 |
| Defect recall by severity | critical 1/1, major 8/8 | critical 1/1, major 7/8 | critical 1/1, major 7/8 |
| Defect recall before verification | 1.0 | 0.889 | 0.889 |
| Found under another criterion | — | — | — |
| Missed | — | reporting-tbd | reporting-tbd |
| Open findings by severity | critical 25, major 16, minor 10 | critical 28, major 16, minor 7 | critical 26, major 18, minor 8 |
| Severity vs golden (same / higher / lower) | 3 / 5 / 1 | 1 / 6 / 1 | 2 / 5 / 1 |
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
