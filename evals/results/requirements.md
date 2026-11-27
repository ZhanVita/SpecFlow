# requirements: requirements.md against requirements.yaml

Recorded 2026-11-27T21:52:46+05:00; 2 run(s), cache off; golden version 3.

| Metric | run 1 | run 2 |
| :--- | :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры | Начинать нельзя: есть блокеры |
| Calls / cache hits | 12 / 0 | 14 / 0 |
| Seconds | 274.1 | 300.2 |
| Tokens in / out | 83763 / 52169 | 95895 / 55630 |
| Requirements extracted | 56 | 60 |
| Slice recall | 1.0 | 1.0 |
| Defect recall | 0.8 | 1.0 |
| Defect recall by severity | critical 4/5, major 4/5 | critical 5/5, major 5/5 |
| Defect recall before verification | 0.8 | 1.0 |
| Found under another criterion | — | — |
| Missed | unit-conversion, test-section-placeholder | — |
| Open findings by severity | critical 12, major 29, minor 3 | critical 10, major 34, minor 4 |
| Severity vs golden (same / higher / lower) | 8 / 0 / 0 | 8 / 0 / 2 |
| False flags (clean + traps) | 2 | 3 |
| False flags before verification | 2 | 3 |
| Real defects refuted by the verifier | — | — |
| Open findings / not matching the golden file | 44 / 6 | 48 / 10 |
| Evidence gate pass share | 0.98 | 0.981 |
| Question coverage | 0.875 (25 asked) | 1.0 (27 asked) |
| Re-flagged blocks (real requirement) | 8 (0) | 8 (0) |

## Stability

- Finding keys (block, criterion): mean Jaccard 0.475, min 0.475.
- Finding keys (block): mean Jaccard 0.818, min 0.818.
- Required defects hit in every run: error-status, get-changes-state, month-boundary, no-read-contract, prod-url-missing, push-amount, push-limit-vs-reset, redelivery-total.
- Hit in some run: error-status, get-changes-state, month-boundary, no-read-contract, prod-url-missing, push-amount, push-limit-vs-reset, redelivery-total, test-section-placeholder, unit-conversion.

## False flags, run 1

- clean «Переводы и снятие наличных исключаются.»: F-014 unambiguous (confirmed) ['Покупка 31 января в 23:58 на 4 000 ₸ | Провести 1 февраля в 00:03 по Алматы | Февральский счётчик вырос на 4 000 ₸', 'Ф-2. Месяц определяется по дате совершения покупки в Алматы. В расходы входят проведённые покупки. Возврат уменьшает рас']
- clean «По умолчанию уведомление выключено.»: S-002 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']

## False flags, run 2

- clean «Переводы и снятие наличных исключаются.»: F-020 unambiguous (confirmed) ['Покупка 31 января в 23:58 на 4 000 ₸ | Провести 1 февраля в 00:03 по Алматы | Февральский счётчик вырос на 4 000 ₸', 'Ф-2. Месяц определяется по дате совершения покупки в Алматы. В расходы входят проведённые покупки. Возврат уменьшает рас']
- clean «По умолчанию уведомление выключено.»: S-003 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']
- clean «По умолчанию уведомление выключено.»: S-004 set_complete (confirmed) ['По умолчанию уведомление выключено.']
