# requirements-pdf: requirements-clean.pdf against requirements.yaml

Recorded 2026-11-27T21:28:15+05:00; 1 run(s), cache off; golden version 3.

| Metric | run 1 |
| :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры |
| Calls / cache hits | 13 / 0 |
| Seconds | 398.2 |
| Tokens in / out | 87203 / 54874 |
| Requirements extracted | 60 |
| Slice recall | 1.0 |
| Defect recall | 0.8 |
| Defect recall by severity | critical 4/5, major 4/5 |
| Defect recall before verification | 0.8 |
| Found under another criterion | — |
| Missed | unit-conversion, test-section-placeholder |
| Open findings by severity | critical 16, major 28, minor 4 |
| Severity vs golden (same / higher / lower) | 8 / 0 / 0 |
| False flags (clean + traps) | 2 |
| False flags before verification | 2 |
| Real defects refuted by the verifier | — |
| Open findings / not matching the golden file | 48 / 8 |
| Evidence gate pass share | 1.0 |
| Question coverage | 0.875 (30 asked) |
| Re-flagged blocks (real requirement) | 8 (0) |

## False flags, run 1

- clean «Переводы и снятие наличных исключаются.»: F-024 unambiguous (confirmed) ['Покупка 31 января в 23:58 на 4 000 ₸ | Провести 1 февраля в 00:03 по Алматы | Февральский счётчик вырос на 4 000 ₸', 'Ф-2. Месяц определяется по дате совершения покупки в Алматы. В расходы входят проведённые покупки. Возврат уменьшает рас']
- clean «По умолчанию уведомление выключено.»: S-001 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']
