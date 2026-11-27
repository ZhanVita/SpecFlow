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
            env=env,
        )
    except ValidationError as exc:
        field = exc.errors()[0]["loc"][0]
        raise ConfigError(f"{field} must be a positive number; fix it in .env") from None
