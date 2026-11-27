"""specflow <input> <output>

Exit codes: 0 review completed, 2 unusable input, 3 configuration, 4 incomplete review.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from specflow.config import ConfigError, load_settings
from specflow.engine.sequential import EXIT_CONFIG, EXIT_INCOMPLETE, EXIT_UNUSABLE_INPUT, run
from specflow.version import agent_version


class PreflightError(Exception):
    """A path problem found before any work. Exit code 3."""


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse exits 2, which here means "unusable input"
        self.print_usage(sys.stderr)
        print(f"specflow: {message}", file=sys.stderr)
        raise SystemExit(EXIT_CONFIG)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="specflow",
        description="Проверяет документ с требованиями и пишет отчёт на русском языке.",
    )
    p.add_argument("input", nargs="?", help="путь к документу: PDF, Markdown или текст")
    p.add_argument("output", nargs="?", help="путь к файлу отчёта, например out/report.md")
    p.add_argument("--input", dest="input_opt", metavar="PATH", help="то же, что первый аргумент")
    p.add_argument("--output", dest="output_opt", metavar="PATH", help="то же, что второй аргумент")
    p.add_argument("--version", action="version", version=f"specflow {agent_version()}")
    return p


def preflight(input_path: Path, output_path: Path) -> None:
    out = output_path.resolve()
    if out.exists() and out.is_dir():
        raise PreflightError(f"Путь отчёта «{output_path}» — это папка; укажите имя файла, например {output_path / 'report.md'}")
    if input_path.exists() and out == input_path.resolve():
        raise PreflightError("Путь отчёта совпадает с путём документа; укажите другой файл для отчёта")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(dir=out.parent, prefix=".specflow-probe-")
        os.close(fd)
        os.unlink(probe)
    except OSError as exc:
        raise PreflightError(f"Нельзя записать отчёт в «{out.parent}»: {exc.strerror or exc}") from None


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = _parser().parse_args(argv)
    if args.input and args.input_opt or args.output and args.output_opt:
        print("specflow: путь задан дважды — позиционно и через --input/--output; оставьте один", file=sys.stderr)
        return EXIT_CONFIG
    raw_in = args.input or args.input_opt
    raw_out = args.output or args.output_opt
    if not raw_in or not raw_out:
        print("specflow: нужны два пути — документ и файл отчёта. Пример: specflow docs/requirements.pdf out/report.md", file=sys.stderr)
        return EXIT_CONFIG

    input_path, output_path = Path(raw_in), Path(raw_out)
    try:
        settings = load_settings()
        preflight(input_path, output_path)
    except (ConfigError, PreflightError) as exc:
        print(f"specflow: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    outcome = run(input_path, output_path, settings)
    if outcome.exit_code == EXIT_UNUSABLE_INPUT and outcome.diagnostic:
        print(f"specflow: документ не принят — {outcome.diagnostic.cause}", file=sys.stderr)
        print(f"Отчёт с диагнозом: {outcome.report_path}")
    elif outcome.exit_code == EXIT_INCOMPLETE:
        print(f"Документ прочитан; проверка требований в этой версии ещё не подключена. Отчёт: {outcome.report_path}")
    else:
        print(f"Отчёт: {outcome.report_path}")
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
