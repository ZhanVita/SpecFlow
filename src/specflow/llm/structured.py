"""Structured calls: schema out, validated Pydantic object back.

The schema is sent natively where the backend enforces one; the answer is
always validated with Pydantic. An invalid answer gets one repair attempt that
carries the validation errors. A provider that rejects the schema itself gets
one retry with the schema in the prompt (prompted JSON), and the stage is
marked degraded. After that the caller receives a typed StageError.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from specflow.llm.port import FATAL, BackendError, BadRequest, Finish, ModelRequest, ModelResult
from specflow.llm.scheduler import BudgetExhausted, OutputRejected, Scheduler, TimeLimitReached
from specflow.llm.schema import model_schema

T = TypeVar("T", bound=BaseModel)

MAX_OUTPUT_CAP = 64000

FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


class StageFailure(StrEnum):
    invalid_output = "invalid_output"
    refused = "refused"
    backend = "backend"
    budget = "budget"
    time_limit = "time_limit"


class StageError(Exception):
    def __init__(self, stage: str, failure: StageFailure, detail: str, cause: Exception | None = None):
        super().__init__(f"{stage}: {failure.value}: {detail}")
        self.stage = stage
        self.failure = failure
        self.detail = detail
        self.cause = cause


class FatalModelError(StageError):
    """The key, quota or model makes every further call pointless: stop the run (exit 3)."""


@dataclass
class StructuredResult(Generic[T]):
    value: T
    model: str
    cached: bool
    repaired: bool = False
    notes: list[str] = field(default_factory=list)  # degradations worth reporting


def _parser(output: type[T]):
    def parse(result: ModelResult) -> T:
        if result.finish == Finish.refusal:
            raise OutputRejected("refusal", result.refusal or "the model refused", result.text)
        if result.finish == Finish.length:
            raise OutputRejected("truncated", "the answer was cut off by the output token limit", result.text)
        text = result.text.strip()
        if not text:
            raise OutputRejected("empty", "the answer is empty", result.text)
        fenced = FENCE.match(text)
        if fenced:
            text = fenced.group(1)
        try:
            return output.model_validate(json.loads(text))
        except json.JSONDecodeError as exc:
            raise OutputRejected("invalid", f"not JSON: {exc}", result.text) from None
        except ValidationError as exc:
            raise OutputRejected("invalid", _errors(exc), result.text) from None

    return parse


def _errors(exc: ValidationError, limit: int = 12) -> str:
    lines = []
    for err in exc.errors()[:limit]:
        where = ".".join(str(p) for p in err["loc"]) or "(root)"
        lines.append(f"- {where}: {err['msg']}")
    if len(exc.errors()) > limit:
        lines.append(f"- … and {len(exc.errors()) - limit} more")
    return "\n".join(lines)


def _prompted(prompt: str, schema: dict) -> str:
    return (
        prompt
        + "\n\nОтвет — только один JSON-объект по этой JSON-схеме, без пояснений и без разметки:\n"
        + json.dumps(schema, ensure_ascii=False)
    )


async def structured(
    scheduler: Scheduler,
    *,
    stage: str,
    system: str,
    prompt: str,
    output: type[T],
    max_output_tokens: int = 16000,
    timeout_s: float = 600.0,
) -> StructuredResult[T]:
    schema = model_schema(output)
    native = not scheduler.prompted_json
    notes: list[str] = []

    def request(text: str, native_schema: bool) -> ModelRequest:
        return ModelRequest(
            stage=stage,
            system=system,
            prompt=text if native_schema else _prompted(text, schema),
            schema_name=output.__name__.lower(),
            json_schema=schema,
            max_output_tokens=max_output_tokens,
            timeout_s=timeout_s,
            native_schema=native_schema,
        )

    parse = _parser(output)

    async def first_answer():
        nonlocal native
        try:
            return await scheduler.call(request(prompt, native), parse)
        except BadRequest as exc:
            if not (exc.schema_rejected and native):
                raise
            native = False
            scheduler.prompted_json = True  # later calls skip the doomed native attempt
            notes.append(f"провайдер отклонил схему ответа; использован JSON по инструкции ({exc.detail[:120]})")
            return await scheduler.call(request(prompt, native), parse)

    try:
        try:
            served = await first_answer()
            return StructuredResult(served.value, served.model, served.cached, notes=notes)
        except OutputRejected as first:
            if first.reason == "refusal":
                raise StageError(stage, StageFailure.refused, first.detail) from None
            if first.reason == "truncated":
                if max_output_tokens >= MAX_OUTPUT_CAP:
                    raise StageError(stage, StageFailure.invalid_output, first.detail) from None
                bigger = replace(request(prompt, native), max_output_tokens=min(MAX_OUTPUT_CAP, max_output_tokens * 2))
                notes.append(f"ответ не уместился в {max_output_tokens} токенов; повтор с лимитом {bigger.max_output_tokens}")
                try:
                    served = await scheduler.call(bigger, parse)
                except OutputRejected as second:
                    raise StageError(stage, StageFailure.invalid_output, second.detail) from None
                return StructuredResult(served.value, served.model, served.cached, notes=notes)
            repair = (
                prompt
                + "\n\nПредыдущий ответ не прошёл проверку схемы. Ошибки:\n"
                + first.detail
                + "\n\nПредыдущий ответ:\n"
                + (first.text or "")[:6000]
                + "\n\nВерни исправленный ответ целиком."
            )
            try:
                served = await scheduler.call(request(repair, native), parse)
            except OutputRejected as second:
                failure = StageFailure.refused if second.reason == "refusal" else StageFailure.invalid_output
                raise StageError(stage, failure, second.detail) from None
            return StructuredResult(served.value, served.model, served.cached, repaired=True, notes=notes)
    except BudgetExhausted as exc:
        raise StageError(stage, StageFailure.budget, str(exc), exc) from None
    except TimeLimitReached as exc:
        raise StageError(stage, StageFailure.time_limit, str(exc), exc) from None
    except FATAL as exc:
        raise FatalModelError(stage, StageFailure.backend, f"{type(exc).__name__}: {exc.detail}", exc) from None
    except BackendError as exc:
        raise StageError(stage, StageFailure.backend, f"{type(exc).__name__}: {exc.detail}", exc) from None
