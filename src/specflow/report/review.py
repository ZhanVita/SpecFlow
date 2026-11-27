"""The review report: the six sections the task statement requires, always.

A section whose stage did not run says so in place; it is never silently
omitted, and the verdict cannot be positive while one is missing.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from specflow.models import BlockKind, RunPassport, SourceDocument, Verdict
from specflow.report.render import FORMAT_NAMES, ISSUE_NAMES, KIND_NAMES, _when, cell

HEADINGS = (
    "Паспорт прогона",
    "Как агент нарезал требования",
    "Проверка каждого требования",
    "Проверка всего набора требований",
    "Сводка",
    "Итог",
)

NOT_RUN = "_Этап не выполнялся: в этой версии агента он ещё не подключён._"


def _passport(p: RunPassport) -> list[str]:
    started = datetime.fromisoformat(p.started_at)
    if p.served_by:
        served = "; ".join(f"{s.stage}: {', '.join(s.models)}" for s in p.served_by)
    else:
        served = "обращений к модели не было"
    rows = [
        ("Документ", p.document),
        ("Формат", FORMAT_NAMES[p.document_format]),
        ("SHA-256 документа", p.document_sha256),
        ("Дата прогона", _when(started)),
        ("Провайдер", p.backend),
        ("Модель (настроена)", p.configured_model),
        ("Модель (ответила)", served),
        ("Версия агента", "specflow " + p.agent_version),
        ("Профиль", p.profile),
        ("Хеш набора промптов", p.prompt_bundle_sha256[:16]),
        ("Версия критериев", p.criteria_version or "критерии ещё не подключены"),
        ("Обращений к модели", f"{p.attempts} (из кэша: {p.cache_hits})"),
        ("Токены", f"вход {p.input_tokens}, выход {p.output_tokens}"),
        ("Идентификатор прогона", p.run_id),
        ("Код завершения", str(p.exit_code)),
    ]
    if p.fallback_models:
        rows.insert(6, ("Резервные модели", ", ".join(p.fallback_models)))
    if p.unavailable_models:
        rows.insert(7, ("Недоступные модели", ", ".join(p.unavailable_models)))
    if p.degraded_stages:
        rows.append(("Этапы с деградацией", "; ".join(p.degraded_stages)))
    out = ["| Поле | Значение |", "| :--- | :--- |"]
    out += [f"| {k} | {cell(v)} |" for k, v in rows]
    return out


def render_review(doc: SourceDocument, passport: RunPassport, verdict: Verdict) -> str:
    kinds = Counter(b.kind for b in doc.blocks)
    tables = len({b.table_id for b in doc.blocks if b.table_id})
    out = ["# Отчёт о проверке требований", ""]

    out += [f"## 1. {HEADINGS[0]}", "", *_passport(passport), ""]

    out += [f"## 2. {HEADINGS[1]}", "", NOT_RUN, ""]
    out += [f"## 3. {HEADINGS[2]}", "", NOT_RUN, ""]
    out += [f"## 4. {HEADINGS[3]}", "", NOT_RUN, ""]

    out += [f"## 5. {HEADINGS[4]}", ""]
    out += [
        "| Показатель | Значение |",
        "| :--- | :--- |",
        "| Требований выделено | этап не выполнялся |",
        "| Нарушений найдено | этап не выполнялся |",
        f"| Блоков текста прочитано | {len(doc.blocks)} |",
    ]
    for kind in BlockKind:
        if kinds.get(kind):
            out.append(f"| — {KIND_NAMES[kind]} | {kinds[kind]} |")
    out.append(f"| Таблиц | {tables} |")
    if doc.pages:
        out.append(f"| Страниц | {len(doc.pages)} |")
    out.append("")
    out += ["**Критичные дефекты.** Не определялись: проверка требований не выполнялась.", ""]
    if doc.unreadable_pages:
        out += [f"**Нечитаемые страницы:** {', '.join(map(str, doc.unreadable_pages))}.", ""]
    if doc.extraction_issues:
        out += ["**Замечания при извлечении текста.**", ""]
        for issue in doc.extraction_issues:
            where = f"стр. {issue.page}: " if issue.page else ""
            out.append(f"- {ISSUE_NAMES[issue.kind]} — {where}{issue.message}")
        out.append("")

    out += [f"## 6. {HEADINGS[5]}", "", f"**{verdict.decision.value}.**", ""]
    out += [f"- {r}" for r in verdict.reasons]
    out.append("")
    if verdict.fix_first:
        out += ["**Что исправить в первую очередь.**", ""] + [f"{i}. {x}" for i, x in enumerate(verdict.fix_first, 1)]
        out.append("")
    return "\n".join(out)
