"""Russian Markdown reports, written atomically as UTF-8.

Every piece of document text that goes into a table cell passes through
`cell()`, so a `|` or a line break in the source cannot break the layout.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from specflow.models import BlockKind, Diagnostic, DocFormat, IssueKind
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


def esc(text: object) -> str:
    """Document and model text in Markdown that also carries HTML: no tag may form."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def cell(text: object) -> str:
    s = esc(text).replace("\\", "\\\\").replace("|", "\\|")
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


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(text.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
