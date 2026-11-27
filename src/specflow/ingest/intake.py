"""Read a file and decide whether it can be reviewed.

Returns a SourceDocument, or a Diagnostic that explains in Russian why not.
No model is involved: this runs before any credential is looked at.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from specflow.config import Settings
from specflow.ingest.common import finalize
from specflow.ingest.markdown import parse_markdown, parse_text
from specflow.ingest.pdf import PdfOpenError, TooManyPages, parse_pdf
from specflow.models import (
    Diagnostic,
    DiagnosticCode,
    DocFormat,
    PageStatus,
    SourceDocument,
)

MARKDOWN_SUFFIXES = {".md", ".markdown"}
TEXT_SUFFIXES = {".txt", ".text"}
BINARY_SIGNATURES = {
    b"PK\x03\x04": "архив ZIP или документ Office (DOCX, XLSX, ODT)",
    b"\xd0\xcf\x11\xe0": "документ старого формата Microsoft Office (DOC, XLS)",
    b"{\\rtf": "документ RTF",
    b"\x89PNG": "изображение PNG",
    b"\xff\xd8\xff": "изображение JPEG",
    b"GIF8": "изображение GIF",
    b"II*\x00": "изображение TIFF",
    b"MM\x00*": "изображение TIFF",
}
SUPPORTED = "PDF с текстовым слоем, Markdown (.md) или текст в UTF-8 (.txt)"


def _diag(code: DiagnosticCode, cause: str, next_step: str, *details: str) -> Diagnostic:
    return Diagnostic(code=code, cause=cause, next_step=next_step, details=list(details))


def detect_format(path: Path, head: bytes) -> DocFormat | str:
    """A DocFormat, or a Russian description of an unsupported binary type."""
    if b"%PDF-" in head[:1024]:
        return DocFormat.pdf
    for signature, label in BINARY_SIGNATURES.items():
        if head.startswith(signature):
            return label
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return DocFormat.pdf  # no signature: reported as corrupt by the PDF reader
    if suffix in MARKDOWN_SUFFIXES:
        return DocFormat.markdown
    if b"\x00" in head:
        return "двоичный файл неизвестного формата"
    return DocFormat.text if suffix in TEXT_SUFFIXES or suffix == "" else DocFormat.markdown


def ingest(path: Path, settings: Settings) -> SourceDocument | Diagnostic:
    name = path.name
    if not path.exists():
        return _diag(
            DiagnosticCode.missing,
            f"Файл «{path}» не найден.",
            "Проверьте путь к документу и запустите проверку снова.",
        )
    if not path.is_file():
        return _diag(
            DiagnosticCode.not_a_file,
            f"«{path}» — это не файл (например, папка).",
            "Укажите путь к самому документу с требованиями.",
        )

    size = path.stat().st_size
    if size == 0:
        return _diag(
            DiagnosticCode.empty,
            f"Файл «{name}» пустой (0 байт).",
            "Проверьте, что документ сохранён полностью, и передайте его снова.",
        )
    limit = int(settings.max_input_mb * 1024 * 1024)
    if size > limit:
        return _diag(
            DiagnosticCode.too_large,
            f"Файл «{name}» занимает {size / 1024 / 1024:.1f} МБ, допустимо до {settings.max_input_mb:g} МБ.",
            "Разделите документ на части или увеличьте SPECFLOW_MAX_INPUT_MB в .env.",
        )

    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    fmt = detect_format(path, data[:2048])
    if not isinstance(fmt, DocFormat):
        return _diag(
            DiagnosticCode.unsupported_format,
            f"Файл «{name}» распознан как {fmt}. Этот формат не поддерживается.",
            f"Сохраните документ как {SUPPORTED} и передайте его снова.",
        )

    if fmt == DocFormat.pdf:
        return _ingest_pdf(path, data, digest, settings)
    return _ingest_text(path, data, digest, fmt)


def _ingest_text(path: Path, data: bytes, digest: str, fmt: DocFormat) -> SourceDocument | Diagnostic:
    name = path.name
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return _diag(
            DiagnosticCode.not_utf8,
            f"Файл «{name}» не в кодировке UTF-8 (ошибка в байте {exc.start}).",
            "Пересохраните файл в UTF-8 (в большинстве редакторов: «Сохранить как» → кодировка UTF-8).",
        )
    if not source.strip():
        return _diag(
            DiagnosticCode.empty,
            f"Файл «{name}» не содержит текста: только пробелы и переводы строк.",
            "Проверьте, что передан нужный документ.",
        )
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    raw = parse_markdown(source) if fmt == DocFormat.markdown else parse_text(source)
    blocks = finalize(raw)
    if not any(b.text.strip() for b in blocks):
        return _diag(
            DiagnosticCode.no_blocks,
            f"В файле «{name}» не найдено ни одного абзаца, пункта списка или строки таблицы с текстом.",
            "Проверьте, что передан нужный документ.",
        )
    return SourceDocument(
        path=str(path),
        name=name,
        sha256=digest,
        size_bytes=len(data),
        format=fmt,
        blocks=blocks,
    )


def _ingest_pdf(path: Path, data: bytes, digest: str, settings: Settings) -> SourceDocument | Diagnostic:
    name = path.name
    try:
        result = parse_pdf(data, settings.max_pages)
    except PdfOpenError as exc:
        if exc.kind == "encrypted":
            return _diag(
                DiagnosticCode.encrypted,
                f"PDF «{name}» защищён паролем или зашифрован, текст прочитать нельзя.",
                "Снимите защиту (сохраните копию без пароля) и передайте файл снова.",
                f"Сообщение библиотеки: {exc.detail}",
            )
        return _diag(
            DiagnosticCode.corrupt,
            f"Файл «{name}» не читается как PDF: он повреждён или это не PDF.",
            "Откройте файл в программе просмотра PDF; если он открывается, экспортируйте его заново, иначе запросите исходник.",
            f"Сообщение библиотеки: {exc.detail}",
        )
    except TooManyPages as exc:
        return _diag(
            DiagnosticCode.too_many_pages,
            f"В PDF «{name}» {exc.count} страниц, допустимо до {settings.max_pages}.",
            "Разделите документ на части или увеличьте SPECFLOW_MAX_PAGES в .env.",
        )

    pages = result.pages
    if not pages:
        return _diag(
            DiagnosticCode.textless,
            f"В PDF «{name}» нет ни одной страницы.",
            "Экспортируйте документ заново и передайте его снова.",
        )
    with_text = [p for p in pages if p.status == PageStatus.text]
    if not with_text:
        image_pages = [p.number for p in pages if p.status == PageStatus.image_only]
        broken = [p.number for p in pages if p.status == PageStatus.error]
        if image_pages:
            return _diag(
                DiagnosticCode.scanned,
                f"В PDF «{name}» нет текстового слоя: страницы — изображения (скан или снимок экрана).",
                "Передайте PDF, экспортированный из редактора (Word, Google Docs, браузер), или текст в Markdown. "
                "Распознавание сканов не поддерживается: распознанный текст нельзя использовать как доказательство.",
                f"Страниц с изображениями без текста: {len(image_pages)} из {len(pages)}.",
            )
        if broken:
            return _diag(
                DiagnosticCode.corrupt,
                f"Ни одну страницу PDF «{name}» не удалось прочитать.",
                "Экспортируйте документ заново и передайте его снова.",
                *[f"Страница {i.page}: {i.message}" for i in result.issues if i.page in broken][:5],
            )
        return _diag(
            DiagnosticCode.textless,
            f"В PDF «{name}» нет текста: все {len(pages)} стр. пустые.",
            "Проверьте, что передан нужный документ.",
        )

    blocks = finalize(result.blocks)
    if not any(b.text.strip() for b in blocks):
        return _diag(
            DiagnosticCode.no_blocks,
            f"В PDF «{name}» есть символы, но из них не собрался ни один абзац или строка таблицы.",
            "Экспортируйте документ заново или передайте его в Markdown.",
        )
    return SourceDocument(
        path=str(path),
        name=name,
        sha256=digest,
        size_bytes=len(data),
        format=DocFormat.pdf,
        blocks=blocks,
        pages=pages,
        extraction_issues=result.issues,
    )
