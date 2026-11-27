from pathlib import Path

import pytest

from conftest import LONG
from specflow.config import Settings
from specflow.ingest.intake import ingest
from specflow.ingest.pdf import join_lines
from specflow.models import BlockKind, Diagnostic, DiagnosticCode, DocFormat, IssueKind, SourceDocument

SPEC = [
    ("h1", "Order handling"),
    ("p", LONG),
    ("h2", "Fields"),
    ("table", [("Field", "Rule"), ("order_id", "Unique, 1-64 characters"), ("state", "new, shipped or cancelled")]),
]


def diag(result) -> Diagnostic:
    assert isinstance(result, Diagnostic), result
    return result


def doc(result) -> SourceDocument:
    assert isinstance(result, SourceDocument), result
    return result


def test_text_pdf_is_read_into_blocks(make_pdf, settings):
    d = doc(ingest(make_pdf("spec.pdf", [SPEC]), settings))
    assert d.format == DocFormat.pdf and len(d.pages) == 1
    kinds = [b.kind for b in d.blocks]
    assert kinds[:3] == [BlockKind.heading, BlockKind.paragraph, BlockKind.heading]
    assert d.blocks[0].level == 1 and d.blocks[2].level == 2
    para = d.blocks[1]
    assert para.text == LONG  # wrapped lines rebuilt into one paragraph
    rows = [b for b in d.blocks if b.kind == BlockKind.table_row]
    assert [r.cells for r in rows] == [["Field", "Rule"], ["order_id", "Unique, 1-64 characters"], ["state", "new, shipped or cancelled"]]
    assert all(r.header == ["Field", "Rule"] for r in rows)
    assert rows[1].section_path == ["Order handling", "Fields"]
    assert all(b.page == 1 for b in d.blocks)


def test_furniture_is_removed_and_reported(make_pdf, settings):
    path = make_pdf("two.pdf", [SPEC, [("p", "A second page with one sentence.")]], furniture=True)
    d = doc(ingest(path, settings))
    texts = " ".join(b.text for b in d.blocks)
    assert "Sample Corp" not in texts and "Page 1 of 2" not in texts
    assert any(i.kind == IssueKind.furniture_removed for i in d.extraction_issues)


def test_empty_file(tmp_path, settings):
    p = tmp_path / "empty.pdf"
    p.write_bytes(b"")
    assert diag(ingest(p, settings)).code == DiagnosticCode.empty


def test_corrupt_pdf(tmp_path, settings):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\ngarbage")
    d = diag(ingest(p, settings))
    assert d.code == DiagnosticCode.corrupt
    assert "PDF" in d.cause and d.next_step


def test_pdf_extension_without_pdf_content(tmp_path, settings):
    p = tmp_path / "notes.pdf"
    p.write_text("just some text", encoding="utf-8")
    assert diag(ingest(p, settings)).code == DiagnosticCode.corrupt


def test_blank_pdf_is_textless(make_pdf, settings):
    assert diag(ingest(make_pdf("blank.pdf", blank_pages=(1,)), settings)).code == DiagnosticCode.textless


def test_image_only_pdf_is_scanned(make_pdf, settings):
    d = diag(ingest(make_pdf("scan.pdf", image_pages=(1, 2)), settings))
    assert d.code == DiagnosticCode.scanned
    assert "2 из 2" in d.details[0]


def test_encrypted_pdf(make_pdf, settings):
    assert diag(ingest(make_pdf("locked.pdf", [SPEC], encrypt=True), settings)).code == DiagnosticCode.encrypted


def test_mixed_pdf_continues_and_names_the_image_page(make_pdf, settings):
    d = doc(ingest(make_pdf("mixed.pdf", [SPEC], image_pages=(2,)), settings))
    assert d.unreadable_pages == [2]
    assert any(i.kind == IssueKind.page_image_only and i.page == 2 for i in d.extraction_issues)


def test_page_limit(make_pdf):
    path = make_pdf("long.pdf", [SPEC, SPEC, SPEC])
    d = diag(ingest(path, Settings(max_pages=2, env={})))
    assert d.code == DiagnosticCode.too_many_pages


def test_size_limit(tmp_path):
    p = tmp_path / "big.md"
    p.write_bytes(b"a" * 2048)
    assert diag(ingest(p, Settings(max_input_mb=0.001, env={}))).code == DiagnosticCode.too_large


def test_missing_and_directory(tmp_path, settings):
    assert diag(ingest(tmp_path / "nope.md", settings)).code == DiagnosticCode.missing
    assert diag(ingest(tmp_path, settings)).code == DiagnosticCode.not_a_file


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"   \n\n\t \n", DiagnosticCode.empty),
        ("Текст".encode("cp1251"), DiagnosticCode.not_utf8),
        (b"PK\x03\x04rest-of-zip", DiagnosticCode.unsupported_format),
    ],
)
def test_unusable_text_inputs(tmp_path, settings, data, code):
    p = tmp_path / "input.md"
    p.write_bytes(data)
    assert diag(ingest(p, settings)).code == code


def test_markdown_with_bom_and_crlf(tmp_path, settings):
    p = tmp_path / "spec.md"
    p.write_bytes("﻿# Title\r\n\r\nТребование: система хранит заказ.\r\n".encode("utf-8"))
    d = doc(ingest(p, settings))
    assert [b.text for b in d.blocks] == ["Title", "Требование: система хранит заказ."]
    assert d.blocks[1].line_start == 3


def test_join_lines_rejoins_hyphenated_words():
    assert join_lines(["business-", "requirement is met"]) == "business-requirement is met"
    assert join_lines(["first", "second"]) == "first second"
    assert join_lines(["a­", "b"]) == "ab"
    assert join_lines(["x = 1", "y = 2"], "\n") == "x = 1\ny = 2"


def test_ingest_is_deterministic(make_pdf, settings):
    path: Path = make_pdf("spec.pdf", [SPEC])
    assert doc(ingest(path, settings)).blocks == doc(ingest(path, settings)).blocks
