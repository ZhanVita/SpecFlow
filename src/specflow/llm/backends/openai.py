"""OpenAI adapter: the Responses API with a strict JSON schema.

Also reaches other services that implement the Responses API through
OPENAI_BASE_URL. The schema
is sent as `text.format` and the raw text is returned; validation is done by
the structured helper for every provider alike, so `responses.parse` is not
used. SDK retries are off: the scheduler owns attempts.

Provider types never leave this module.
"""

from __future__ import annotations

from typing import Any

import openai

from specflow.llm.port import (
    AuthFailed,
    BackendError,
    BadRequest,
    Capabilities,
    Finish,
    ModelRequest,
    ModelResult,
    ModelUnavailable,
    QuotaExhausted,
    RateLimited,
    Transient,
    Usage,
)
from specflow.llm.redact import redact

DEFAULT_MODEL = "gpt-6.1-terra"  # unconfirmed as an API id; see ARCHITECTURE §16
RATE_HEADERS = (
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-tokens",
)


class OpenAIBackend:
    name = "openai"
    default_model = DEFAULT_MODEL

    def __init__(self, api_key: str, model: str | None = None, base_url: str | None = None, http_client: Any = None):
        self.model = model or DEFAULT_MODEL
        self._key = api_key
        self.capabilities = Capabilities(
            native_schema=True, reports_usage=True, reports_model_version=True, default_concurrency=4
        )
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=base_url or None,
            max_retries=0,
            http_client=http_client,
        )

    async def aclose(self) -> None:
        await self._client.close()

    async def complete(self, request: ModelRequest, *, model: str | None = None) -> ModelResult:
        params: dict[str, Any] = {
            "model": model or self.model,
            "instructions": request.system,
            "input": request.prompt,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
            "timeout": request.timeout_s,
        }
        if request.native_schema:
            params["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.schema_name,
                    "schema": request.json_schema,
                    "strict": True,
                }
            }
        try:
            raw = await self._client.responses.with_raw_response.create(**params)
        except openai.APIError as exc:
            raise self._map_error(exc) from None
        response = raw.parse()
        limits = {h: raw.headers[h] for h in RATE_HEADERS if h in raw.headers}
        return _result(response, limits)

    def _map_error(self, exc: openai.APIError) -> BackendError:
        detail = redact(f"{type(exc).__name__}: {exc.message}", [self._key])
        code = exc.code
        if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
            return Transient(detail)
        status = getattr(exc, "status_code", None)
        kw = {"status": status, "code": code}
        message = (exc.message or "").lower()
        model_problem = code in ("model_not_found",) or (exc.param == "model") or (
            "model" in message and any(w in message for w in ("does not exist", "not found", "do not have access", "not supported", "deprecated"))
        )
        if isinstance(exc, openai.RateLimitError):
            if code in ("insufficient_quota", "billing_hard_limit_reached"):
                return QuotaExhausted(detail, **kw)
            return RateLimited(detail, retry_after_s=_retry_after(exc), **kw)
        if model_problem and status in (400, 403, 404):
            return ModelUnavailable(detail, **kw)
        if isinstance(exc, openai.AuthenticationError) or status in (401, 403):
            return AuthFailed(detail, **kw)
        if status in (408, 409) or (status is not None and status >= 500):
            return Transient(detail, **kw)
        if status == 400 or status == 422:
            schema_rejected = (exc.param or "").startswith("text.format") or "schema" in message
            return BadRequest(detail, schema_rejected=schema_rejected, **kw)
        return BackendError(detail, **kw)


def _retry_after(exc: openai.APIError) -> float | None:
    response = getattr(exc, "response", None)
    if response is None:
        return None
    headers = response.headers
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        value = headers.get(name)
        if value:
            try:
                return float(value) * scale
            except ValueError:
                return None
    return None


def _result(response: Any, limits: dict[str, str]) -> ModelResult:
    texts: list[str] = []
    refusal: str | None = None
    for item in response.output or []:
        if getattr(item, "type", None) != "message":
            continue
        # Only the final answer is parsed; commentary messages carry other text.
        if getattr(item, "phase", None) not in (None, "final_answer"):
            continue
        for part in item.content or []:
            kind = getattr(part, "type", None)
            if kind == "output_text":
                texts.append(part.text)
            elif kind == "refusal":
                refusal = part.refusal

    finish = Finish.stop
    if refusal is not None:
        finish = Finish.refusal
    elif response.status == "incomplete":
        reason = getattr(response.incomplete_details, "reason", None)
        finish = Finish.length if reason == "max_output_tokens" else Finish.other
    elif response.status not in (None, "completed"):
        finish = Finish.other

    usage = Usage()
    if response.usage is not None:
        details = getattr(response.usage, "input_tokens_details", None)
        usage = Usage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cached_tokens=getattr(details, "cached_tokens", None),
        )
    return ModelResult(
        text="".join(texts),
        finish=finish,
        model=response.model,
        usage=usage,
        refusal=refusal,
        rate_limits=limits,
    )

