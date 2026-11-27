"""Russian Markdown reports, written atomically as UTF-8.

Every piece of document text that goes into a table cell passes through
`cell()`, so a `|` or a line break in the source cannot break the layout.
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from specflow.models import BlockKind, Diagnostic, DocFormat, IssueKind, SourceDocument
from specflow.version import agent_version

FORMAT_NAMES = {DocFormat.pdf: "PDF", DocFormat.markdown: "Markdown", DocFormat.text: "текст"}
KIND_NAMES = {
    BlockKind.heading: "заголовки",
    BlockKind.paragraph: "абзацы",
    BlockKind.list_item: "пункты списков",
    BlockKind.table_row: "строки таблиц",
    BlockKind.table_cell: "ячейки таблиц",
    BlockKind.code: "блоки кода",
}
ISSUE_NAMES = {
    IssueKind.page_unreadable: "страница не прочитана",
    IssueKind.page_image_only: "страница без текстового слоя",
    IssueKind.furniture_removed: "удалены колонтитулы",
    IssueKind.decoding: "ошибка декодирования",
}


@dataclass(frozen=True)
class PassportFacts:
    document: str
    sha256: str | None
    started: datetime
    model: str
    exit_code: int


def cell(text: object) -> str:
    s = str(text).replace("\\", "\\\\").replace("|", "\\|")
    return " ".join(s.split()) or "—"


def _when(moment: datetime) -> str:
    offset = moment.utcoffset()
    if offset is None:
        return moment.strftime("%d.%m.%Y %H:%M")
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return f"{moment.strftime('%d.%m.%Y %H:%M')} (UTC{sign}{hours:02d}:{mins:02d})"


def _passport(f: PassportFacts) -> list[str]:
    return [
        "## Паспорт прогона",
        "",
        "| Поле | Значение |",
        "| :--- | :--- |",
        f"| Документ | {cell(f.document)} |",
        f"| SHA-256 документа | {cell(f.sha256 or 'не вычислен')} |",
        f"| Дата прогона | {_when(f.started)} |",
        f"| Модель | {cell(f.model)} |",
        f"| Версия агента | {cell('specflow ' + agent_version())} |",
        f"| Код завершения | {f.exit_code} |",
        "",
    ]


def render_diagnostic(diag: Diagnostic, facts: PassportFacts) -> str:
    out = ["# Отчёт о проверке требований", "", *_passport(facts)]
    out += [
        "## Документ не принят к проверке",
        "",
        f"**Причина.** {diag.cause}",
        "",
        f"**Что сделать.** {diag.next_step}",
        "",
    ]
    if diag.details:
        out += ["**Подробности.**", ""] + [f"- {d}" for d in diag.details] + [""]
    out += [
        "Требования не выделялись и не проверялись, обращений к модели не было.",
        "",
        f"_Код диагностики: `{diag.code.value}`._",
        "",
    ]
    return "\n".join(out)


def render_ingest_summary(doc: SourceDocument, facts: PassportFacts) -> str:
    """The step-1 report for a readable document: what was read, nothing judged."""
    kinds = Counter(b.kind for b in doc.blocks)
    tables = len({b.table_id for b in doc.blocks if b.table_id})
    out = ["# Отчёт о проверке требований", "", *_passport(facts)]
    out += [
        "## Проверка не завершена",
        "",
        "Документ прочитан, но этапы выделения и проверки требований в этой версии агента ещё не подключены. "
        "Этот файл — не результат проверки: в нём только сведения о прочитанном тексте.",
        "",
        "## Что прочитано",
        "",
        "| Показатель | Значение |",
        "| :--- | :--- |",
        f"| Формат | {FORMAT_NAMES[doc.format]} |",
        f"| Размер | {doc.size_bytes} байт |",
    ]
    if doc.pages:
        out.append(f"| Страниц | {len(doc.pages)} |")
    out.append(f"| Блоков текста | {len(doc.blocks)} |")
    for kind in BlockKind:
        if kinds.get(kind):
            out.append(f"| — {KIND_NAMES[kind]} | {kinds[kind]} |")
    out += [f"| Таблиц | {tables} |", ""]

    unreadable = doc.unreadable_pages
    if unreadable:
        out += [
            f"**Нечитаемые страницы:** {', '.join(map(str, unreadable))}. "
            "Их содержимое не будет проверено, поэтому итог проверки не сможет быть положительным.",
            "",
        ]
    if doc.extraction_issues:
        out += ["**Замечания при извлечении текста.**", ""]
        for issue in doc.extraction_issues:
            where = f"стр. {issue.page}: " if issue.page else ""
            out.append(f"- {ISSUE_NAMES[issue.kind]} — {where}{issue.message}")
        out.append("")
    return "\n".join(out)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(text.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
