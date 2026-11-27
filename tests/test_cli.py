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


def test_readable_input_without_a_key_exits_3_after_intake(tmp_path, capsys):
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nThe system shall log every login.\n", encoding="utf-8")
    out = tmp_path / "report.md"
    assert main(["--input", str(src), "--output", str(out)]) == 3
    assert "no API key found" in capsys.readouterr().err
    assert not out.exists()


def test_several_keys_without_backend_choice_is_a_config_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "k1-placeholder")
    monkeypatch.setenv("GEMINI_API_KEY", "k2-placeholder")
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nText.\n", encoding="utf-8")
    assert main([str(src), str(tmp_path / "r.md")]) == 3
    assert "LLM_BACKEND" in capsys.readouterr().err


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


def test_argparse_errors_exit_3_not_2(capsys):
    try:
        main(["a.md", "b.md", "--no-such-flag"])
    except SystemExit as exc:
        assert exc.code == 3
    else:
        raise AssertionError("expected SystemExit")


def test_settings_keep_only_specflow_variables(tmp_path, monkeypatch):
    from specflow.config import load_settings

    env_file = tmp_path / ".env"
    env_file.write_text("OPENAI_MODEL=m1\nUNRELATED_SECRET=x\nSPECFLOW_MAX_PAGES=7\n", encoding="utf-8")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "should-not-be-kept")
    monkeypatch.setenv("OPENAI_MODEL", "m2")  # the process environment wins
    s = load_settings(env_file)
    assert s.max_pages == 7
    assert s.get("OPENAI_MODEL") == "m2"
    assert "UNRELATED_SECRET" not in s.env and "AWS_SECRET_ACCESS_KEY" not in s.env
    assert "env" not in s.model_dump() and "should-not" not in repr(s)
