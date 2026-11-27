"""Anthropic adapter through the anthropic SDK.

The portable schema goes in `output_config.format`. Models that support the
server-side refusal fallback get `fallbacks="default"`, so a safety decline is
re-run inside the same call; the response's `model` names whoever served it.
SDK retries are off. Provider types never leave this module.
"""

from __future__ import annotations

from typing import Any

import anthropic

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

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
RATE_HEADER_PREFIX = "anthropic-ratelimit-"


class AnthropicBackend:
    name = "anthropic"
    default_model = DEFAULT_MODEL

    def __init__(self, api_key: str, model: str | None = None, http_client: Any = None):
        self.model = model or DEFAULT_MODEL
        self._key = api_key
        self.capabilities = Capabilities(
            native_schema=True, reports_usage=True, reports_model_version=True, default_concurrency=8
        )
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0, http_client=http_client)

    async def aclose(self) -> None:
        await self._client.close()

    async def complete(self, request: ModelRequest, *, model: str | None = None) -> ModelResult:
        chosen = model or self.model
        params: dict[str, Any] = {
            "model": chosen,
            "max_tokens": request.max_output_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.prompt}],
            "timeout": request.timeout_s,
        }
        if request.native_schema:
            params["output_config"] = {"format": {"type": "json_schema", "schema": request.json_schema}}
        try:
            if chosen in FALLBACK_MODELS:
                raw = await self._client.beta.messages.with_raw_response.create(
                    **params, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                raw = await self._client.messages.with_raw_response.create(**params)
        except anthropic.APIError as exc:
            raise self._map_error(exc) from None
        message = await raw.parse()  # async raw responses parse asynchronously in anthropic 1.x+
        limits = {k: v for k, v in raw.headers.items() if k.startswith(RATE_HEADER_PREFIX)}
        return _result(message, limits)

    def _map_error(self, exc: anthropic.APIError) -> BackendError:
        detail = redact(f"{type(exc).__name__}: {exc.message}", [self._key])
        if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
            return Transient(detail)
        status = getattr(exc, "status_code", None)
        kind = getattr(exc, "type", None)
        kw = {"status": status, "code": kind}
        body = exc.body if isinstance(exc.body, dict) else {}
        error_code = ((body.get("error") or {}).get("details") or {}).get("error_code")
        if isinstance(exc, anthropic.RateLimitError):
            if error_code == "enforced_spend_limit_reached":
                return QuotaExhausted(detail, **kw)
            return RateLimited(detail, retry_after_s=_retry_after(exc), **kw)
        if status == 402 or kind == "billing_error":
            return QuotaExhausted(detail, **kw)
        if isinstance(exc, anthropic.NotFoundError) or (status == 404):
            return ModelUnavailable(detail, **kw)
        if isinstance(exc, anthropic.AuthenticationError) or status == 401:
            return AuthFailed(detail, **kw)
        if status == 403:
            if (exc.message or "").lower().startswith("model:"):
                return ModelUnavailable(detail, **kw)
            return AuthFailed(detail, **kw)
        if status in (408, 409, 529) or (status is not None and status >= 500):
            return Transient(detail, **kw)
        if status in (400, 413, 422):
            message = (exc.message or "").lower()
            if message.startswith("model:"):
                return ModelUnavailable(detail, **kw)
            return BadRequest(detail, schema_rejected="schema" in message or "output_config" in message, **kw)
        return BackendError(detail, **kw)


def _retry_after(exc: anthropic.APIError) -> float | None:
    response = getattr(exc, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _result(message: Any, limits: dict[str, str]) -> ModelResult:
    texts = [b.text for b in message.content if getattr(b, "type", None) == "text"]
    stop = message.stop_reason
    refusal = None
    if stop == "refusal":
        finish = Finish.refusal
        details = getattr(message, "stop_details", None)
        refusal = getattr(details, "explanation", None) or getattr(details, "category", None) or "refused"
    elif stop == "max_tokens":
        finish = Finish.length
    elif stop in ("end_turn", "stop_sequence"):
        finish = Finish.stop
    else:
        finish = Finish.other
    usage = Usage(
        input_tokens=message.usage.input_tokens,
        output_tokens=message.usage.output_tokens,
        cached_tokens=getattr(message.usage, "cache_read_input_tokens", None),
    )
    return ModelResult(
        text="".join(texts), finish=finish, model=message.model, usage=usage, refusal=str(refusal) if refusal else None,
        rate_limits=limits,
    )
