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
from specflow.engine.sequential import html_path, EXIT_CONFIG, EXIT_INCOMPLETE, EXIT_UNUSABLE_INPUT, json_path, run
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
    p.add_argument(
        "--check-model",
        action="store_true",
        help="сделать один пробный запрос к модели из .env и показать результат (документ не нужен)",
    )
    p.add_argument("--record", metavar="DIR", help=argparse.SUPPRESS)  # dev: save the wire response for fixtures
    return p


def check_model(settings, record_dir: str | None) -> int:
    import asyncio
    import json

    from specflow.llm.probe import run_probe
    from specflow.llm.select import build, choose

    choice = choose(settings)
    http_client = _recording_client(Path(record_dir), choice.api_key) if record_dir else None
    backend = build(choice, http_client=http_client)

    async def go():
        try:
            return await run_probe(backend)
        finally:
            await backend.aclose()

    report = asyncio.run(go())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else EXIT_CONFIG


def _recording_client(directory: Path, key: str):
    import json

    import httpx2

    from specflow.llm.redact import redact

    directory.mkdir(parents=True, exist_ok=True)

    async def save(response):
        await response.aread()
        record = {
            "status": response.status_code,
            "headers": {k: v for k, v in response.headers.items() if k.startswith(("x-ratelimit", "retry-after", "content-type"))},
            "body": redact(response.text, [key]),
        }
        n = len(list(directory.glob("*.json"))) + 1
        (directory / f"{n:02d}-{response.status_code}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return httpx2.AsyncClient(event_hooks={"response": [save]})


def preflight(input_path: Path, output_path: Path) -> None:
    out = output_path.resolve()
    if out.exists() and out.is_dir():
        raise PreflightError(f"Путь отчёта «{output_path}» — это папка; укажите имя файла, например {output_path / 'report.md'}")
    if input_path.exists() and input_path.resolve() in (out, json_path(out)):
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
    if args.check_model:
        try:
            return check_model(load_settings(), args.record)
        except ConfigError as exc:
            print(f"specflow: {exc}", file=sys.stderr)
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
    if outcome.config_error:
        print(f"specflow: {outcome.config_error}", file=sys.stderr)
        return outcome.exit_code
    if outcome.exit_code == EXIT_UNUSABLE_INPUT and outcome.diagnostic:
        print(f"specflow: документ не принят — {outcome.diagnostic.cause}", file=sys.stderr)
        print(f"Отчёт с диагнозом: {outcome.report_path}")
    elif outcome.exit_code == EXIT_INCOMPLETE:
        print(f"Проверка не завершена; итог — «недостаточно данных». Отчёт: {outcome.report_path}")
        print(f"Наглядный отчёт: {html_path(outcome.report_path)}")
    else:
        print(f"Отчёт: {outcome.report_path}")
        print(f"Наглядный отчёт: {html_path(outcome.report_path)}")
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
