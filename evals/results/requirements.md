# requirements: requirements.md against requirements.yaml

Recorded 2026-11-27T20:45:27+05:00; 3 run(s), cache off; golden version 2, rescored 2026-11-27T20:53:39+05:00.

| Metric | run 1 | run 2 | run 3 |
| :--- | :--- | :--- | :--- |
| Verdict | Начинать нельзя: есть блокеры | Начинать нельзя: есть блокеры | Начинать нельзя: есть блокеры |
| Calls / cache hits | 13 / 0 | 13 / 0 | 12 / 0 |
| Seconds | 407.7 | 426.3 | 380.5 |
| Tokens in / out | 85461 / 54648 | 85699 / 58541 | 80346 / 54693 |
| Requirements extracted | 59 | 62 | 57 |
| Slice recall | 1.0 | 1.0 | 1.0 |
| Defect recall | 0.8 | 0.9 | 0.8 |
| Defect recall by severity | critical 2/3, major 6/7 | critical 2/3, major 7/7 | critical 2/3, major 6/7 |
| Defect recall before verification | 0.8 | 0.9 | 0.8 |
| Found under another criterion | — | — | — |
| Missed | unit-conversion, test-section-placeholder | unit-conversion | unit-conversion, test-section-placeholder |
| Open findings by severity | critical 23, major 16, minor 10 | critical 24, major 18, minor 7 | critical 23, major 16, minor 10 |
| Severity vs golden (same / higher / lower) | 3 / 4 / 1 | 2 / 4 / 3 | 3 / 4 / 1 |
| False flags (clean + traps) | 1 | 2 | 2 |
| False flags before verification | 1 | 2 | 2 |
| Real defects refuted by the verifier | — | — | — |
| Open findings / not matching the golden file | 49 / 7 | 49 / 8 | 49 / 3 |
| Evidence gate pass share | 1.0 | 1.0 | 0.982 |
| Question coverage | 0.875 (26 asked) | 0.875 (28 asked) | 0.875 (29 asked) |
| Re-flagged blocks (real requirement) | 8 (0) | 8 (0) | 8 (0) |

## Stability

- Finding keys (block, criterion): mean Jaccard 0.573, min 0.564.
- Finding keys (block): mean Jaccard 0.771, min 0.706.
- Required defects hit in every run: error-status, get-changes-state, month-boundary, no-read-contract, prod-url-missing, push-amount, push-limit-vs-reset, redelivery-total.
- Hit in some run: error-status, get-changes-state, month-boundary, no-read-contract, prod-url-missing, push-amount, push-limit-vs-reset, redelivery-total, test-section-placeholder.

## False flags, run 1

- clean «По умолчанию уведомление выключено.»: S-001 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']

## False flags, run 2

- clean «Переводы и снятие наличных исключаются.»: F-019 unambiguous (confirmed) ['Покупка 31 января в 23:58 на 4 000 ₸ | Провести 1 февраля в 00:03 по Алматы | Февральский счётчик вырос на 4 000 ₸', 'Ф-2. Месяц определяется по дате совершения покупки в Алматы. В расходы входят проведённые покупки. Возврат уменьшает рас']
- clean «По умолчанию уведомление выключено.»: S-002 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']

## False flags, run 3

- clean «По умолчанию уведомление выключено.»: S-001 ranked (grounded) ['Ф-1. Держатель активной карты KZT задаёт целый порог от 1 000 до 1 000 000 ₸ включительно. По умолчанию уведомление выкл']
- clean «По умолчанию уведомление выключено.»: S-002 set_complete (confirmed) ['По умолчанию уведомление выключено.']
