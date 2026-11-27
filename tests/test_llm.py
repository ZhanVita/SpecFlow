"""Scheduler, schema, selection, cache, journal and the provider boundary."""

from __future__ import annotations

import asyncio
import json
import re
from enum import StrEnum
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

from specflow.config import ConfigError, Settings
from specflow.llm.backends.fake import FakeBackend, ok
from specflow.llm.cache import CallCache
from specflow.llm.journal import Journal
from specflow.llm.port import BadRequest, Transient
from specflow.llm.redact import redact
from specflow.llm.scheduler import Scheduler, SchedulerConfig
from specflow.llm.schema import model_schema
from specflow.llm.select import choose
from specflow.llm.structured import StageError, StageFailure, structured

SRC = Path(__file__).parent.parent / "src" / "specflow"


class Kind(StrEnum):
    a = "a"
    b = "b"


class Leaf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    note: str | None = None
    count: int = Field(ge=0, le=5)


class Root(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leaves: list[Leaf] = Field(min_length=1)


def scheduler_for(backend, *, budget=12, reserved=None, cache=None, journal=None, sleeps=None):
    async def fake_sleep(s):
        if sleeps is not None:
            sleeps.append(s)

    return Scheduler(
        backend,
        SchedulerConfig(max_attempts=budget, reserved=reserved if reserved is not None else {}),
        journal or Journal(None),
        cache or CallCache(None),
        sleep=fake_sleep,
    )


def ask(sched, stage="review", output=Root):
    return asyncio.run(structured(sched, stage=stage, system="s", prompt="p", output=output))


GOOD = {"leaves": [{"kind": "a", "note": None, "count": 2}]}


# --- schema ---------------------------------------------------------------

def test_portable_schema_inlines_refs_requires_everything_and_drops_constraints():
    schema = model_schema(Root)
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text
    for keyword in ("minItems", "maximum", "default", "title"):
        assert keyword not in text
    leaf = schema["properties"]["leaves"]["items"]
    assert leaf["required"] == ["kind", "note", "count"]
    assert leaf["additionalProperties"] is False
    assert leaf["properties"]["kind"] == {"enum": ["a", "b"], "type": "string"}
    assert {"type": "null"} in leaf["properties"]["note"]["anyOf"]


def test_dropped_constraints_are_still_enforced_by_validation():
    backend = FakeBackend([ok({"leaves": [{"kind": "a", "note": None, "count": 9}]}), ok(GOOD)])
    result = ask(scheduler_for(backend))
    assert result.repaired  # count=9 broke le=5, so the repair ran


# --- selection ------------------------------------------------------------

def test_choose_single_key_and_explicit_backend():
    s = Settings(env={"GEMINI_API_KEY": "g-key"})
    assert choose(s).provider.name == "gemini" and choose(s).model is None
    s = Settings(env={"GEMINI_API_KEY": "g", "OPENAI_API_KEY": "o", "LLM_BACKEND": "openai", "OPENAI_MODEL": "m",
                      "OPENAI_MODEL_FALLBACKS": "x, y"})
    c = choose(s)
    assert (c.provider.name, c.model, c.fallbacks) == ("openai", "m", ("x", "y"))


@pytest.mark.parametrize("env, message", [
    ({}, "no API key"),
    ({"GEMINI_API_KEY": "g", "OPENAI_API_KEY": "o"}, "LLM_BACKEND"),
    ({"LLM_BACKEND": "openai"}, "OPENAI_API_KEY is empty"),
    ({"LLM_BACKEND": "llama", "OPENAI_API_KEY": "o"}, "not supported"),
])
def test_choose_errors(env, message):
    with pytest.raises(ConfigError, match=message):
        choose(Settings(env=env))


# --- scheduler ------------------------------------------------------------

def test_transient_errors_back_off_and_succeed():
    sleeps: list[float] = []
    backend = FakeBackend([Transient("502"), Transient("503"), ok(GOOD)])
    assert ask(scheduler_for(backend, sleeps=sleeps)).value.leaves
    assert len(sleeps) == 2


def test_retries_stop_at_the_per_call_limit():
    backend = FakeBackend([Transient("x")] * 10)
    with pytest.raises(StageError) as info:
        ask(scheduler_for(backend))
    assert info.value.failure == StageFailure.backend
    assert len(backend.requests) == 4  # first try plus three retries


def test_reserved_budget_protects_later_stages():
    backend = FakeBackend([Transient("x")] * 20)
    sched = scheduler_for(backend, budget=3, reserved={"verify": 1})
    with pytest.raises(StageError) as info:
        ask(sched, stage="review")
    assert info.value.failure == StageFailure.budget
    assert sched.attempts_used == 2  # one attempt held back for "verify"
    sched.backend = FakeBackend([ok(GOOD)])
    assert ask(sched, stage="verify").value.leaves


def test_schema_rejected_by_provider_falls_back_to_prompted_json():
    backend = FakeBackend([BadRequest("bad schema", schema_rejected=True, status=400), ok(GOOD)])
    result = ask(scheduler_for(backend))
    assert result.notes and "схему" in result.notes[0]
    second = backend.requests[1][0]
    assert not second.native_schema and '"leaves"' in second.prompt


def test_only_validated_results_are_cached(tmp_path):
    cache = CallCache(tmp_path / "cache")
    backend = FakeBackend([ok({"leaves": []}), ok(GOOD)])  # the first answer breaks min_length
    ask(scheduler_for(backend, cache=cache))
    assert len(list((tmp_path / "cache").rglob("*.json"))) == 1  # the valid repair only


def test_cached_answer_is_reused_without_a_call(tmp_path):
    cache = CallCache(tmp_path / "cache")
    ask(scheduler_for(FakeBackend([ok(GOOD)]), cache=cache))
    rerun = FakeBackend([])
    result = ask(scheduler_for(rerun, cache=cache))
    assert result.cached and rerun.requests == []


def test_journal_records_attempts_and_redacts_secrets(tmp_path):
    journal = Journal(tmp_path / "run", secrets=("sk-live-secret-value",))
    backend = FakeBackend([Transient("upstream said sk-live-secret-value"), ok(GOOD)])
    ask(scheduler_for(backend, journal=journal))
    lines = (tmp_path / "run" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["outcome"] for line in lines] == ["Transient", "ok"]
    assert "sk-live-secret-value" not in "".join(lines)
    assert journal.totals.attempts == 2 and journal.totals.input_tokens == 10
    assert list((tmp_path / "run" / "calls").glob("*-review.json"))


def test_redact_patterns():
    assert "AIza" not in redact("key AIzaSyA1234567890abcdefghijklmnop end")
    assert redact("Incorrect API key provided: sk-proj-abcdefghij1234").count("[ключ скрыт]") == 1


# --- boundary -------------------------------------------------------------

SDK_OWNERS = {"openai": "openai", "google": "gemini", "anthropic": "anthropic", "langgraph": None}


def test_only_the_adapter_imports_its_sdk():
    pattern = re.compile(r"^\s*(?:from|import)\s+([\w.]+)", re.M)
    offenders = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        for module in pattern.findall(path.read_text(encoding="utf-8")):
            top = module.split(".")[0]
            if top not in SDK_OWNERS:
                continue
            owner = SDK_OWNERS[top]
            if owner is None or rel != f"llm/backends/{owner}.py":
                offenders.append(f"{rel}: {module}")
    assert offenders == []


# --- hardening --------------------------------------------------------------

def test_unknown_adapter_exception_becomes_a_stage_error():
    def boom(request):
        raise RuntimeError("socket closed unexpectedly")

    with pytest.raises(StageError) as info:
        ask(scheduler_for(FakeBackend([boom])))
    assert info.value.failure == StageFailure.backend
    assert "RuntimeError" in info.value.detail


def test_schema_rejection_is_sticky_for_the_run():
    backend = FakeBackend([BadRequest("bad schema", schema_rejected=True, status=400), ok(GOOD), ok(GOOD)])
    sched = scheduler_for(backend)
    ask(sched)
    ask(sched)
    assert [r.native_schema for r, _ in backend.requests] == [True, False, False]


def test_truncated_answer_retries_once_with_a_larger_cap():
    from specflow.llm.port import Finish, ModelResult

    backend = FakeBackend([ModelResult('{"leaves": [', Finish.length, "m"), ok(GOOD)])
    result = ask(scheduler_for(backend))
    assert result.value.leaves and not result.repaired
    caps = [r.max_output_tokens for r, _ in backend.requests]
    assert caps[1] == caps[0] * 2


def test_fatal_errors_are_marked_fatal():
    from specflow.llm.port import AuthFailed, QuotaExhausted
    from specflow.llm.structured import FatalModelError

    for error in (AuthFailed("bad key", status=401), QuotaExhausted("no credit", status=429)):
        with pytest.raises(FatalModelError):
            ask(scheduler_for(FakeBackend([error])))


def test_concurrent_calls_share_one_model_switch():
    from specflow.llm.port import ModelUnavailable

    class OldModelGone(FakeBackend):
        async def complete(self, request, *, model=None):
            used = model or self.model
            self.requests.append((request, used))
            await asyncio.sleep(0)  # let the other call start on the old model too
            if used == "old":
                raise ModelUnavailable("gone", status=404)
            return ok(GOOD, model=used)

    backend = OldModelGone(model="old")

    async def both():
        sched = Scheduler(backend, SchedulerConfig(concurrency=2, reserved={}), Journal(None), CallCache(None),
                          fallbacks=("new",))
        results = await asyncio.gather(
            structured(sched, stage="review", system="s", prompt="p1", output=Root),
            structured(sched, stage="review", system="s", prompt="p2", output=Root),
        )
        return results, sched

    (first, second), sched = asyncio.run(both())
    assert first.model == second.model == "new"
    assert sched.unavailable == ["old"]  # one switch, not two
    assert [m for _, m in backend.requests].count("old") == 2


def test_unportable_schema_is_refused():
    from specflow.llm.schema import SchemaError

    class Open(BaseModel):
        tags: dict[str, str]

    with pytest.raises(SchemaError):
        model_schema(Open)


def test_time_limit_ends_the_stage_with_a_typed_error():
    import asyncio

    from pydantic import BaseModel

    from specflow.llm.backends.fake import FakeBackend, ok
    from specflow.llm.cache import CallCache
    from specflow.llm.journal import Journal
    from specflow.llm.scheduler import Scheduler, SchedulerConfig
    from specflow.llm.structured import StageError, StageFailure, structured

    class Out(BaseModel):
        x: int

    backend = FakeBackend([ok({"x": 1})])
    scheduler = Scheduler(backend, SchedulerConfig(time_limit_s=0.0), Journal(None), CallCache(None))
    try:
        asyncio.run(structured(scheduler, stage="review", system="s", prompt="p", output=Out))
    except StageError as exc:
        assert exc.failure == StageFailure.time_limit
    else:
        raise AssertionError("the time limit did not stop the call")
    assert backend.requests == []  # no call was made after the deadline
