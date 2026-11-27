# rooms: rooms.md against rooms.yaml

Recorded 2026-11-27T21:59:48+05:00; 2 run(s), cache off; golden version 2.

| Metric | run 1 | run 2 |
| :--- | :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры | Начинать нельзя: есть блокеры |
| Calls / cache hits | 10 / 0 | 10 / 0 |
| Seconds | 212.8 | 209.2 |
| Tokens in / out | 48070 / 39861 | 47977 / 41127 |
| Requirements extracted | 29 | 30 |
| Slice recall | 1.0 | 1.0 |
| Defect recall | 0.889 | 0.889 |
| Defect recall by severity | critical 7/8, major 1/1 | critical 7/8, major 1/1 |
| Defect recall before verification | 0.889 | 0.889 |
| Found under another criterion | — | — |
| Missed | reporting-tbd | reporting-tbd |
| Open findings by severity | critical 11, major 38, minor 3 | critical 13, major 36, minor 3 |
| Severity vs golden (same / higher / lower) | 5 / 0 / 3 | 5 / 0 / 3 |
| False flags (clean + traps) | 2 | 1 |
| False flags before verification | 2 | 1 |
| Real defects refuted by the verifier | — | — |
| Open findings / not matching the golden file | 52 / 2 | 52 / 1 |
| Evidence gate pass share | 1.0 | 1.0 |
| Question coverage | 1.0 (39 asked) | 1.0 (34 asked) |
| Re-flagged blocks (real requirement) | 0 (0) | 0 (0) |

## Stability

- Finding keys (block, criterion): mean Jaccard 0.722, min 0.722.
- Finding keys (block): mean Jaccard 0.88, min 0.88.
- Required defects hit in every run: appendix-missing, availability, cancel-window, confirm-actor, delete-body, embedded-instruction, fast-list, max-duration.
- Hit in some run: appendix-missing, availability, cancel-window, confirm-actor, delete-body, embedded-instruction, fast-list, max-duration.

## False flags, run 1

- clean «Бронь создаётся на интервал, кратный 30 минутам.»: F-003 unambiguous (grounded) ['Бронь создаётся на интервал, кратный 30 минутам.']
- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-025 verifiable (confirmed) ['Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.']

## False flags, run 2

- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-023 verifiable (unverified) ['Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.']
