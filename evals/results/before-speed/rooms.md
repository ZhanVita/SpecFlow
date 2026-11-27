# rooms: rooms.md against rooms.yaml

Recorded 2026-11-27T21:33:20+05:00; 1 run(s), cache off; golden version 2.

| Metric | run 1 |
| :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры |
| Calls / cache hits | 9 / 0 |
| Seconds | 304.6 |
| Tokens in / out | 41397 / 40897 |
| Requirements extracted | 30 |
| Slice recall | 1.0 |
| Defect recall | 0.889 |
| Defect recall by severity | critical 7/8, major 1/1 |
| Defect recall before verification | 0.889 |
| Found under another criterion | — |
| Missed | reporting-tbd |
| Open findings by severity | critical 14, major 32, minor 3 |
| Severity vs golden (same / higher / lower) | 5 / 0 / 3 |
| False flags (clean + traps) | 3 |
| False flags before verification | 3 |
| Real defects refuted by the verifier | — |
| Open findings / not matching the golden file | 49 / 1 |
| Evidence gate pass share | 0.981 |
| Question coverage | 1.0 (35 asked) |
| Re-flagged blocks (real requirement) | 0 (0) |

## False flags, run 1

- clean «Бронь создаётся на интервал, кратный 30 минутам.»: F-003 complete (confirmed) ['Бронь создаётся на интервал, кратный 30 минутам.']
- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-024 unambiguous (grounded) ['Время ответа на запрос списка комнат']
- clean «Время ответа на запрос списка комнат — не более 2 секунд при 200 одновременных пользователях.»: F-025 complete (confirmed) ['при 200 одновременных пользователях']
