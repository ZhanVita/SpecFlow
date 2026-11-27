"""One JSONL line per attempt, plus the prompt and response of each call.

Everything lands in the run directory, which is git-ignored. Text is passed
through `redact` before it is written.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from specflow.llm.redact import redact


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


@dataclass
class JournalTotals:
    attempts: int = 0
    calls_ok: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    models: dict[str, set[str]] = field(default_factory=dict)  # stage -> models that served it


class Journal:
    def __init__(self, run_dir: Path | None, secrets: tuple[str, ...] = ()):
        self.run_dir = run_dir
        self.secrets = secrets
        self.totals = JournalTotals()
        self._lock = threading.Lock()
        self._n = 0
        if run_dir is not None:
            (run_dir / "calls").mkdir(parents=True, exist_ok=True)

    def attempt(self, **entry: Any) -> None:
        outcome = entry.get("outcome")
        with self._lock:
            t = self.totals
            if outcome == "cache_hit":
                t.cache_hits += 1
            else:
                t.attempts += 1
            if outcome in ("ok", "cache_hit"):
                t.calls_ok += outcome == "ok"
                t.models.setdefault(entry.get("stage", "?"), set()).add(entry.get("served_model") or entry.get("model") or "?")
            elif outcome:
                t.failures[outcome] = t.failures.get(outcome, 0) + 1
            t.input_tokens += entry.get("input_tokens") or 0
            t.output_tokens += entry.get("output_tokens") or 0
            if self.run_dir is None:
                return
            entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **entry}
            line = redact(json.dumps(entry, ensure_ascii=False, default=str), self.secrets)
            with (self.run_dir / "journal.jsonl").open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def call_record(self, stage: str, system: str, prompt: str, response: str | None, meta: dict[str, Any]) -> None:
        if self.run_dir is None:
            return
        with self._lock:
            self._n += 1
            n = self._n
        record = {"stage": stage, "system": system, "prompt": prompt, "response": response, **meta}
        text = redact(json.dumps(record, ensure_ascii=False, indent=2, default=str), self.secrets)
        (self.run_dir / "calls" / f"{n:03d}-{stage}.json").write_text(text, encoding="utf-8")
