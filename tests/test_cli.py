from specflow.cli import main


def test_corrupt_pdf_writes_russian_diagnostic_and_exits_2(tmp_path):
    src = tmp_path / "broken.pdf"
    src.write_bytes(b"%PDF-1.4\nnot really a pdf")
    out = tmp_path / "out" / "report.md"  # parent does not exist yet
    assert main([str(src), str(out)]) == 2
    text = out.read_text(encoding="utf-8")
    assert "## Паспорт прогона" in text
    assert "## Документ не принят к проверке" in text
    assert "повреждён" in text
    assert "обращений к модели не было" in text
    assert "| Модель | не вызывалась |" in text


def test_empty_pdf_writes_diagnostic(tmp_path, make_pdf):
    out = tmp_path / "report.md"
    assert main([str(make_pdf("blank.pdf", blank_pages=(1,))), str(out)]) == 2
    assert "нет текста" in out.read_text(encoding="utf-8")


def test_missing_input_still_writes_report(tmp_path):
    out = tmp_path / "report.md"
    assert main([str(tmp_path / "absent.pdf"), str(out)]) == 2
    assert "не найден" in out.read_text(encoding="utf-8")


def test_readable_input_reports_incomplete_review(tmp_path):
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nThe system shall log every login.\n", encoding="utf-8")
    out = tmp_path / "report.md"
    assert main(["--input", str(src), "--output", str(out)]) == 4
    text = out.read_text(encoding="utf-8")
    assert "## Проверка не завершена" in text
    assert "| Блоков текста | 2 |" in text


def test_output_equal_to_input_is_refused(tmp_path):
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nText.\n", encoding="utf-8")
    assert main([str(src), str(src)]) == 3
    assert src.read_text(encoding="utf-8") == "# Spec\n\nText.\n"


def test_output_directory_is_refused(tmp_path):
    src = tmp_path / "spec.md"
    src.write_text("x", encoding="utf-8")
    assert main([str(src), str(tmp_path)]) == 3


def test_missing_arguments(capsys):
    assert main([]) == 3
    assert "нужны два пути" in capsys.readouterr().err


def test_diagnostic_needs_no_credentials(tmp_path, monkeypatch):
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "LLM_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    src = tmp_path / "e.pdf"
    src.write_bytes(b"")
    assert main([str(src), str(tmp_path / "r.md")]) == 2
