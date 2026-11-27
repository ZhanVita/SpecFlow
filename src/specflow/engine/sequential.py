"""The default engine: stages in a fixed order, no framework.

Step 1 runs ingest and the intake gate only. An unusable input ends here with a
diagnostic report and no model call; credentials are never looked at before the
input has been diagnosed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from specflow.config import Settings
from specflow.ingest.intake import ingest
from specflow.models import Diagnostic
from specflow.report.render import PassportFacts, render_diagnostic, render_ingest_summary, write_atomic

EXIT_OK = 0
EXIT_UNUSABLE_INPUT = 2
EXIT_CONFIG = 3
EXIT_INCOMPLETE = 4

NO_MODEL = "не вызывалась"


@dataclass(frozen=True)
class RunOutcome:
    exit_code: int
    report_path: Path
    diagnostic: Diagnostic | None = None


def _sha256_or_none(path: Path) -> str | None:
    try:
        if path.is_file() and path.stat().st_size > 0:
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        pass
    return None


def run(input_path: Path, output_path: Path, settings: Settings) -> RunOutcome:
    started = datetime.now().astimezone()
    result = ingest(input_path, settings)

    if isinstance(result, Diagnostic):
        sha = _sha256_or_none(input_path)
        facts = PassportFacts(input_path.name, sha, started, NO_MODEL, EXIT_UNUSABLE_INPUT)
        write_atomic(output_path, render_diagnostic(result, facts))
        return RunOutcome(EXIT_UNUSABLE_INPUT, output_path, result)

    facts = PassportFacts(result.name, result.sha256, started, NO_MODEL, EXIT_INCOMPLETE)
    write_atomic(output_path, render_ingest_summary(result, facts))
    return RunOutcome(EXIT_INCOMPLETE, output_path)
