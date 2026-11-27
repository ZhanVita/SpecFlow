"""The single owner of attempts, pacing, the run's time limit and model fallback.

- Every backend attempt counts against the run budget (`max_attempts`), which
  also covers repairs and retries. Part of the budget is reserved for named
  stages (set review, verification) so earlier batches cannot starve them.
- 429, 5xx, timeouts and connection errors are retried with exponential
  backoff and jitter, honouring the server's retry hint when it fits the time
  limit. A 429 never switches the model.
- A model that is unknown, retired or not permitted is replaced by the next
  one in the fallback list, for the rest of the run.
- Results are cached only after the caller's `parse` accepted them.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from specflow.llm.cache import CallCache, cache_key
from specflow.llm.journal import Journal, fingerprint
from specflow.llm.port import (
    Backend,
    BackendError,
    ModelRequest,
    ModelResult,
    ModelUnavailable,
    RateLimited,
    UnexpectedBackendError,
)
from specflow.llm.redact import redact

T = TypeVar("T")


class OutputRejected(Exception):
    """Raised by a `parse` callback: the answer arrived but is not acceptable."""

    def __init__(self, reason: str, detail: str, text: str | None = None):
        super().__init__(detail)
        self.reason = reason  # "invalid", "refusal", "truncated", "empty"
        self.detail = detail
        self.text = text


class BudgetExhausted(Exception):
    pass


class TimeLimitReached(Exception):
    pass


@dataclass
class SchedulerConfig:
    max_attempts: int = 12
    reserved: dict[str, int] = field(default_factory=lambda: {"setreview": 1, "verify": 1})
    retries_per_call: int = 3
    time_limit_s: float = 900.0
    concurrency: int = 1
    requests_per_minute: float | None = None
    base_delay_s: float = 2.0
    max_delay_s: float = 60.0


@dataclass(frozen=True)
class Served(Generic[T]):
    value: T
    result: ModelResult
    model: str
    cached: bool


class Scheduler:
    def __init__(
        self,
        backend: Backend,
        config: SchedulerConfig,
        journal: Journal,
        cache: CallCache,
        fallbacks: tuple[str, ...] = (),
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ):
        self.backend = backend
        self.config = config
        self.journal = journal
        self.cache = cache
        self.model = backend.model
        self.fallbacks = [m for m in fallbacks if m != backend.model]
        self.unavailable: list[str] = []
        self.budget_notes: list[str] = []
        self.prompted_json = not backend.capabilities.native_schema  # sticky once a provider rejects a schema
        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random(0)
        self._deadline = clock() + config.time_limit_s
        self._used = 0
        self._used_by_reserved: dict[str, int] = {}
        self._sem = asyncio.Semaphore(max(1, config.concurrency))
        self._pace_lock = asyncio.Lock()
        self._last_start: float | None = None

    # -- budget -----------------------------------------------------------
    @property
    def attempts_used(self) -> int:
        return self._used

    def _take_attempt(self, stage: str) -> None:
        reserved_left = sum(
            max(0, n - self._used_by_reserved.get(s, 0)) for s, n in self.config.reserved.items() if s != stage
        )
        if self._used + reserved_left >= self.config.max_attempts:
            raise BudgetExhausted(f"run budget of {self.config.max_attempts} attempts is spent")
        self._used += 1
        if stage in self.config.reserved:
            self._used_by_reserved[stage] = self._used_by_reserved.get(stage, 0) + 1

    def ensure_capacity(self, attempts: int, *, stage: str) -> None:
        """Grow the run budget so a stage's planned calls fit beside the reserve.

        The budget is a guard against runaway retries, not a cap on document
        size: a longer document plans more calls and gets the room for them.
        The growth is recorded for the passport.
        """
        reserved_left = sum(
            max(0, n - self._used_by_reserved.get(s, 0)) for s, n in self.config.reserved.items() if s != stage
        )
        free = self.config.max_attempts - self._used - reserved_left
        # Leave room for one retry or repair per planned call as well.
        needed = attempts * 2
        if free < needed:
            self.config.max_attempts += needed - free
            self.budget_notes.append(f"{stage}: бюджет обращений увеличен до {self.config.max_attempts}")

    def ensure_time(self, calls: int, *, stage: str, seconds_per_call: float = 150.0) -> None:
        """Extend the run's time limit so a stage's planned calls fit at the
        configured concurrency. Recorded for the passport, like the budget."""
        rounds = -(-calls // max(1, self.config.concurrency))
        needed = rounds * seconds_per_call
        if self.remaining_s() < needed:
            self._deadline = self._clock() + needed
            self.budget_notes.append(f"{stage}: предел времени продлён до {needed:.0f} с")

    def remaining_s(self) -> float:
        return self._deadline - self._clock()

    async def _pace(self) -> None:
        rpm = self.config.requests_per_minute
        if not rpm:
            return
        async with self._pace_lock:
            gap = 60.0 / rpm
            now = self._clock()
            if self._last_start is not None and now - self._last_start < gap:
                await self._sleep(gap - (now - self._last_start))
            self._last_start = self._clock()

    def _backoff(self, retry: int, hint: float | None) -> float:
        if hint is not None and hint >= 0:
            return min(hint, self.config.max_delay_s * 2)
        delay = min(self.config.max_delay_s, self.config.base_delay_s * (2**retry))
        return delay * (0.5 + self._rng.random() / 2)

    # -- the call ---------------------------------------------------------
    async def call(self, request: ModelRequest, parse: Callable[[ModelResult], T]) -> Served[T]:
        async with self._sem:
            return await self._call(request, parse)

    async def _call(self, request: ModelRequest, parse: Callable[[ModelResult], T]) -> Served[T]:
        base = {
            "stage": request.stage,
            "prompt_fp": fingerprint(request.system + "\x00" + request.prompt),
            "schema": request.schema_name,
            "native_schema": request.native_schema,
        }
        hit = self._from_cache(request, parse, base)
        if hit is not None:
            return hit

        retry = 0
        while True:
            if self.remaining_s() <= 0:
                raise TimeLimitReached(f"time limit of {self.config.time_limit_s:.0f} s reached")
            self._take_attempt(request.stage)
            await self._pace()
            model = self.model
            started = self._clock()
            try:
                result = await asyncio.wait_for(
                    self.backend.complete(request, model=model),
                    timeout=max(1.0, min(request.timeout_s, self.remaining_s())),
                )
            except asyncio.TimeoutError:
                error: BackendError = _Timeout(f"no answer within {request.timeout_s:.0f} s")
            except BackendError as exc:
                error = exc
            except Exception as exc:  # an adapter missed a mapping; never let it escape as a traceback
                error = UnexpectedBackendError(redact(f"{type(exc).__name__}: {exc}", self.journal.secrets)[:500])
            else:
                seconds = round(self._clock() - started, 2)
                meta = {
                    **base,
                    "model": model,
                    "served_model": result.model,
                    "seconds": seconds,
                    "input_tokens": result.usage.input_tokens,
                    "output_tokens": result.usage.output_tokens,
                    "cached_tokens": result.usage.cached_tokens,
                    "finish": result.finish.value,
                }
                try:
                    value = parse(result)
                except OutputRejected as rejected:
                    self.journal.attempt(**meta, outcome=f"rejected_{rejected.reason}", error=rejected.detail[:300])
                    self.journal.call_record(request.stage, request.system, request.prompt, result.text, meta)
                    raise
                self.journal.attempt(**meta, outcome="ok")
                self.journal.call_record(request.stage, request.system, request.prompt, result.text, meta)
                key = cache_key(self.backend.name, model, request)
                self.cache.put(key, result)
                return Served(value, result, result.model or model, cached=False)

            seconds = round(self._clock() - started, 2)
            self.journal.attempt(
                **base,
                model=model,
                seconds=seconds,
                outcome=type(error).__name__,
                status=error.status,
                code=error.code,
                error=error.detail[:300],
            )
            if isinstance(error, ModelUnavailable):
                if model != self.model:
                    continue  # another call already switched models; retry on the new one
                self.unavailable.append(model)
                if self.fallbacks:
                    self.model = self.fallbacks.pop(0)
                    hit = self._from_cache(request, parse, base)
                    if hit is not None:
                        return hit
                    continue
                raise error
            if not error.retryable or retry >= self.config.retries_per_call:
                raise error
            hint = error.retry_after_s if isinstance(error, RateLimited) else None
            delay = self._backoff(retry, hint)
            if delay >= self.remaining_s():
                raise error
            retry += 1
            await self._sleep(delay)


    def _from_cache(self, request: ModelRequest, parse: Callable[[ModelResult], T], base: dict) -> Served[T] | None:
        key = cache_key(self.backend.name, self.model, request)
        cached = self.cache.get(key)
        if cached is None:
            return None
        try:
            value = parse(cached)
        except OutputRejected:
            self.cache.drop(key)
            return None
        self.journal.attempt(**base, model=self.model, served_model=cached.model, outcome="cache_hit")
        return Served(value, cached, cached.model or self.model, cached=True)


class _Timeout(BackendError):
    retryable = True
