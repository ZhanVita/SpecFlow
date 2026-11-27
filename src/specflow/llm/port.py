"""The model access port. Nothing outside `llm/backends/` knows a provider.

A backend turns one ModelRequest into one ModelResult, or raises a
BackendError subclass. It never retries: attempts, pacing and the time limit
belong to the scheduler, so SDK-level retries are switched off in every
adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Finish(StrEnum):
    stop = "stop"
    refusal = "refusal"
    length = "length"  # stopped by the output token limit
    other = "other"


@dataclass(frozen=True)
class Capabilities:
    native_schema: bool  # the provider enforces the JSON schema
    reports_usage: bool
    reports_model_version: bool
    default_concurrency: int = 1  # parallel calls when SPECFLOW_CONCURRENCY is not set


@dataclass(frozen=True)
class ModelRequest:
    stage: str
    system: str
    prompt: str
    schema_name: str
    json_schema: dict[str, Any]  # portable strict schema, see llm/schema.py
    max_output_tokens: int = 16000  # includes reasoning tokens on providers that count them
    timeout_s: float = 600.0
    native_schema: bool = True  # False: the schema travels in the prompt only


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass(frozen=True)
class ModelResult:
    text: str
    finish: Finish
    model: str | None  # the model the provider says served the call
    usage: Usage = field(default_factory=Usage)
    refusal: str | None = None
    rate_limits: dict[str, str] = field(default_factory=dict)  # provider headers, if exposed


class BackendError(Exception):
    """Base for every failure a backend reports. `detail` is safe to print."""

    retryable = False

    def __init__(self, detail: str, *, status: int | None = None, code: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.code = code


class RateLimited(BackendError):
    """Throttled; try again later. Never a reason to switch models."""

    retryable = True

    def __init__(self, detail: str, *, retry_after_s: float | None = None, **kw):
        super().__init__(detail, **kw)
        self.retry_after_s = retry_after_s


class QuotaExhausted(BackendError):
    """The account's quota or credit is used up. Waiting a few seconds will not help."""


class Transient(BackendError):
    """Server error, timeout or connection failure."""

    retryable = True


class ModelUnavailable(BackendError):
    """The model id is unknown, retired or not permitted for this key."""


class AuthFailed(BackendError):
    """The key is missing, invalid or lacks permission."""


class BadRequest(BackendError):
    """The provider rejected the request itself (for example its schema)."""

    def __init__(self, detail: str, *, schema_rejected: bool = False, **kw):
        super().__init__(detail, **kw)
        self.schema_rejected = schema_rejected


class UnexpectedBackendError(BackendError):
    """An exception the adapter did not map; converted so it cannot escape as a traceback."""


FATAL = (AuthFailed, QuotaExhausted, ModelUnavailable)


class Backend(Protocol):
    name: str
    model: str
    capabilities: Capabilities

    async def complete(self, request: ModelRequest, *, model: str | None = None) -> ModelResult: ...

    async def aclose(self) -> None: ...
