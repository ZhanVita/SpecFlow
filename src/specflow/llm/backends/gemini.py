"""Gemini adapter through google-genai.

The portable schema goes in `response_json_schema` with JSON output. SDK
retries are off (`attempts=1` also disables the implicit reconnect retry).
Provider types never leave this module.
"""

from __future__ import annotations

import re
from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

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

DEFAULT_MODEL = "gemini-4-hydrogen"
BUILTIN_FALLBACKS = ("gemini-3.8-flash",)  # tried when the default is not available to the account

REFUSAL_REASONS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"}
TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (httpx2.TimeoutException, httpx2.TransportError)
try:  # google-genai can also run on plain httpx when it is installed
    import httpx

    TRANSPORT_ERRORS += (httpx.TimeoutException, httpx.TransportError)
except ImportError:
    pass


class GeminiBackend:
    name = "gemini"
    default_model = DEFAULT_MODEL
    builtin_fallbacks = BUILTIN_FALLBACKS

    def __init__(self, api_key: str, model: str | None = None, http_client: Any = None):
        self.model = model or DEFAULT_MODEL
        self._key = api_key
        self.capabilities = Capabilities(
            native_schema=True, reports_usage=True, reports_model_version=True, default_concurrency=1
        )  # free-tier keys allow few requests per minute
        options = types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1),
            httpx_async_client=http_client,
        )
        self._client = genai.Client(api_key=api_key, http_options=options)

    async def aclose(self) -> None:
        await self._client.aio.aclose()

    async def complete(self, request: ModelRequest, *, model: str | None = None) -> ModelResult:
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_output_tokens,
            http_options=types.HttpOptions(
                timeout=int(request.timeout_s * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        if request.native_schema:
            config.response_mime_type = "application/json"
            config.response_json_schema = request.json_schema
        try:
            response = await self._client.aio.models.generate_content(
                model=model or self.model, contents=request.prompt, config=config
            )
        except errors.APIError as exc:
            raise self._map_error(exc) from None
        except TRANSPORT_ERRORS as exc:
            raise Transient(redact(f"{type(exc).__name__}: {exc}", [self._key])) from None
        return _result(response)

    def _map_error(self, exc: errors.APIError) -> BackendError:
        message = exc.message or ""
        detail = redact(f"{exc.code} {exc.status or ''}: {message}".strip(), [self._key])
        status, code = exc.code, exc.status
        low = message.lower()
        kw = {"status": status, "code": code}
        details = exc.details if isinstance(exc.details, dict) else {}
        entries = (details.get("error") or {}).get("details") or []
        if status == 429 or code == "RESOURCE_EXHAUSTED":
            quota_ids = " ".join(
                str(v.get("quotaId", "")) for e in entries for v in (e.get("violations") or []) if isinstance(v, dict)
            )
            if "PerDay" in quota_ids or "billing" in low or "credit" in low:
                return QuotaExhausted(detail, **kw)
            return RateLimited(detail, retry_after_s=_retry_delay(entries), **kw)
        if status == 404 or code == "NOT_FOUND" or ("model" in low and ("not found" in low or "not supported" in low)):
            return ModelUnavailable(detail, **kw)
        if status == 401 or code == "UNAUTHENTICATED" or "api key" in low:
            return AuthFailed(detail, **kw)
        if status == 403 or code == "PERMISSION_DENIED":
            if "model" in low:
                return ModelUnavailable(detail, **kw)
            return AuthFailed(detail, **kw)
        if status is not None and (status >= 500 or status == 408):
            return Transient(detail, **kw)
        if status == 400 or code == "INVALID_ARGUMENT":
            return BadRequest(detail, schema_rejected="schema" in low, **kw)
        return BackendError(detail, **kw)


def _retry_delay(entries: list) -> float | None:
    for entry in entries:
        if isinstance(entry, dict) and str(entry.get("@type", "")).endswith("RetryInfo"):
            m = re.match(r"^([\d.]+)s$", str(entry.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None


def _result(response: types.GenerateContentResponse) -> ModelResult:
    texts: list[str] = []
    finish = Finish.other
    refusal: str | None = None
    feedback = response.prompt_feedback
    if feedback is not None and feedback.block_reason:
        refusal = f"prompt blocked: {feedback.block_reason}"
        finish = Finish.refusal
    elif response.candidates:
        candidate = response.candidates[0]
        for part in (candidate.content.parts if candidate.content and candidate.content.parts else []):
            if part.text and not part.thought:
                texts.append(part.text)
        reason = candidate.finish_reason.name if candidate.finish_reason else None
        if reason == "STOP":
            finish = Finish.stop
        elif reason == "MAX_TOKENS":
            finish = Finish.length
        elif reason in REFUSAL_REASONS:
            finish = Finish.refusal
            refusal = f"finish_reason {reason}"
    usage = Usage()
    meta = response.usage_metadata
    if meta is not None:
        usage = Usage(
            input_tokens=meta.prompt_token_count,
            output_tokens=meta.candidates_token_count,
            cached_tokens=meta.cached_content_token_count,
        )
    return ModelResult(
        text="".join(texts), finish=finish, model=response.model_version, usage=usage, refusal=refusal
    )
