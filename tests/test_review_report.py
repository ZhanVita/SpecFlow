import json

from specflow.config import Settings
from specflow.engine.sequential import EXIT_INCOMPLETE, run
from specflow.llm.backends.fake import FakeBackend, ok
from specflow.report.review import HEADINGS


def test_report_has_all_six_headings_and_a_passport(tmp_path):
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nThe system shall log every login.\n", encoding="utf-8")
    out = tmp_path / "out" / "report.md"
    settings = Settings(run_dir=tmp_path / "runs", env={})
    backend = FakeBackend({"slice": [ok({
        "dispositions": [{"block_id": "b0002", "status": "normative", "reason": "обязанность"}],
        "requirements": [{"block_id": "b0002", "quote": None, "source_id": None, "kind": "functional",
                          "summary": "Система журналирует каждый вход"}],
    })]}, model="fake-1")
    outcome = run(src, out, settings, backend=backend)
    assert outcome.exit_code == EXIT_INCOMPLETE
    text = out.read_text(encoding="utf-8")
    for n, heading in enumerate(HEADINGS, 1):
        assert f"## {n}. {heading}" in text
    assert "| Модель (настроена) | fake-1 |" in text
    assert "| Провайдер | fake |" in text
    assert "Недостаточно данных для вывода" in text
    assert "| R-001 | — | функциональное | Система журналирует каждый вход | «The system shall log every login.» |" in text
    assert "| Модель (ответила) | нарезка: fake-1 |" in text
    data = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert data["passport"]["document"] == "spec.md"
    assert data["passport"]["exit_code"] == EXIT_INCOMPLETE
    assert data["verdict"]["decision"] == "Недостаточно данных для вывода"
    assert len(data["passport"]["document_sha256"]) == 64


def test_report_named_json_keeps_its_data_file_apart(tmp_path):
    src = tmp_path / "spec.md"
    src.write_text("# Spec\n\nText here.\n", encoding="utf-8")
    out = tmp_path / "report.json"
    run(src, out, Settings(run_dir=tmp_path / "runs", env={}), backend=FakeBackend())
    assert out.read_text(encoding="utf-8").startswith("# Отчёт")
    assert (tmp_path / "report.data.json").exists()
