"""Settings from the process environment and a `.env` file.

The process environment wins over `.env`. Credentials are not read or checked
here; that happens after the input has been diagnosed (ARCHITECTURE §11).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ConfigError(Exception):
    """A configuration problem with a one-line fix. Exit code 3."""


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_input_mb: float = Field(default=20.0, gt=0)
    max_pages: int = Field(default=300, gt=0)
    run_dir: Path = Path("runs")  # journal, prompts and responses, call cache; git-ignored
    cache: bool = True
    max_calls: int = Field(default=12, gt=0)  # run budget: attempts, repairs and retries together
    time_limit_s: float = Field(default=900.0, gt=0)
    concurrency: int | None = Field(default=None, gt=0)  # None: the backend's own default
    requests_per_minute: float | None = Field(default=None, gt=0)
    question_call: bool = True  # the merge-and-sharpen call for questions; off saves one request
    # Only SpecFlow's own variables; may hold keys, so never shown or serialised.
    env: dict[str, str] = Field(default_factory=dict, repr=False, exclude=True)

    def get(self, name: str) -> str | None:
        value = self.env.get(name)
        if value is None:
            return None
        value = value.strip()
        return value or None


PROVIDER_PREFIXES = ("OPENAI_", "GEMINI_", "GOOGLE_", "ANTHROPIC_", "SPECFLOW_")
KNOWN_NAMES = {"LLM_BACKEND"}


def is_known(name: str) -> bool:
    return name in KNOWN_NAMES or name.startswith(PROVIDER_PREFIXES)


def load_env(env_file: Path | None = None) -> dict[str, str]:
    """SpecFlow's variables from `.env`, overridden by the process environment."""
    path = env_file or Path(os.environ.get("SPECFLOW_ENV_FILE", ".env"))
    merged: dict[str, str] = {}
    if path.is_file():
        merged.update({k: v for k, v in dotenv_values(path, encoding="utf-8").items() if v is not None})
    merged.update(os.environ)
    return {k: v for k, v in merged.items() if is_known(k)}


def load_settings(env_file: Path | None = None) -> Settings:
    env = load_env(env_file)

    def number(name: str, default: float, kind: type) -> float:
        raw = (env.get(name) or "").strip()
        if not raw:
            return default
        try:
            return kind(raw)
        except ValueError:
            raise ConfigError(f"{name}={raw!r} is not a number; fix it in .env") from None

    try:
        return Settings(
            max_input_mb=number("SPECFLOW_MAX_INPUT_MB", 20.0, float),
            max_pages=int(number("SPECFLOW_MAX_PAGES", 300, int)),
            run_dir=Path(env.get("SPECFLOW_RUN_DIR") or "runs"),
            cache=(env.get("SPECFLOW_CACHE") or "1").strip().lower() not in ("0", "false", "no", "off"),
            max_calls=int(number("SPECFLOW_MAX_CALLS", 12, int)),
            time_limit_s=number("SPECFLOW_TIME_LIMIT_S", 900.0, float),
            concurrency=int(number("SPECFLOW_CONCURRENCY", 0, int)) or None,
            requests_per_minute=number("SPECFLOW_RPM", 0, float) or None,
            question_call=(env.get("SPECFLOW_QUESTION_CALL") or "1").strip().lower() not in ("0", "false", "no", "off"),
            env=env,
        )
    except ValidationError as exc:
        field = exc.errors()[0]["loc"][0]
        raise ConfigError(f"{field} must be a positive number; fix it in .env") from None
