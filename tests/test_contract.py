"""One contract every backend passes, at the HTTP layer of the real SDKs.

Cases: a schema-constrained call, a schema violation that triggers the repair,
a throttling error, an unavailable model (with and without fallback), a
refusal, and an exhausted quota that must not be retried.

Success bodies come from a recorded real OpenAI response and from the Gemini
and Anthropic SDKs' own response types, so the shapes are the providers'.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import httpx2
import pytest
from pydantic import BaseModel, ConfigDict

from specflow.llm.backends.fake import FakeBackend, ok
from specflow.llm.cache import CallCache
from specflow.llm.journal import Journal
from specflow.llm.port import Finish, ModelResult, ModelUnavailable, QuotaExhausted, RateLimited
from specflow.llm.scheduler import Scheduler, SchedulerConfig
from specflow.llm.structured import StageError, StageFailure, structured

FIXTURES = Path(__file__).parent / "fixtures" / "wire"


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote: str
    severity: str | None
    steps: list[str]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Item]


GOOD = {"items": [{"quote": "Отчёт хранится 30 дней.", "severity": None, "steps": ["Проверить срок"]}]}
BAD = {"items": [{"quote": "x", "steps": "not a list"}]}


# --- wire builders, one per provider ---------------------------------------

def openai_success(payload) -> httpx2.Response:
    record = json.loads((FIXTURES / "openai" / "success.json").read_text(encoding="utf-8"))
    body = copy.deepcopy(record["body"])
    for item in body["output"]:
        if item["type"] == "message":
            item["content"][0]["text"] = json.dumps(payload, ensure_ascii=False)
    return httpx2.Response(200, json=body, headers=record["headers"])


def openai_refusal() -> httpx2.Response:
    resp = openai_success(GOOD)
    body = json.loads(resp.content)
    for item in body["output"]:
        if item["type"] == "message":
            item["content"] = [{"type": "refusal", "refusal": "I can't help with that."}]
    return httpx2.Response(200, json=body)


def gemini_success(payload, model="gemini-test") -> httpx2.Response:
    from google.genai import types

    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(payload, ensure_ascii=False))]),
                finish_reason=types.FinishReason.STOP,
                index=0,
            )
        ],
        model_version=model,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=12, candidates_token_count=7, total_token_count=19
        ),
    )
    return httpx2.Response(200, json=response.model_dump(mode="json", by_alias=True, exclude_none=True))


def gemini_refusal() -> httpx2.Response:
    from google.genai import types

    response = types.GenerateContentResponse(
        candidates=[types.Candidate(finish_reason=types.FinishReason.SAFETY, index=0)],
        model_version="gemini-test",
    )
    return httpx2.Response(200, json=response.model_dump(mode="json", by_alias=True, exclude_none=True))


def anthropic_success(payload, model="claude-test") -> httpx2.Response:
    from anthropic.types import Message, TextBlock, Usage

    message = Message(
        id="msg_fixture",
        type="message",
        role="assistant",
        model=model,
        content=[TextBlock(type="text", text=json.dumps(payload, ensure_ascii=False))],
        stop_reason="end_turn",
        stop_sequence=None,
        usage=Usage(input_tokens=12, output_tokens=7),
    )
    return httpx2.Response(200, json=message.model_dump(mode="json"))


def anthropic_refusal() -> httpx2.Response:
    body = json.loads(anthropic_success(GOOD).content)
    body["content"] = []
    body["stop_reason"] = "refusal"
    return httpx2.Response(200, json=body)


WIRES = {
    "openai": {
        "success": openai_success,
        "refusal": openai_refusal,
        "throttle": lambda: httpx2.Response(
            429,
            json={"error": {"message": "Rate limit reached", "type": "requests", "param": None, "code": "rate_limit_exceeded"}},
            headers={"retry-after": "3"},
        ),
        "quota": lambda: httpx2.Response(
            429,
            json={"error": {"message": "You exceeded your current quota", "type": "insufficient_quota", "param": None, "code": "insufficient_quota"}},
        ),
        "missing_model": lambda: httpx2.Response(
            404,
            json={"error": {"message": "The model `nope` does not exist or you do not have access to it.", "type": "invalid_request_error", "param": None, "code": "model_not_found"}},
        ),
        "schema_of": lambda body: body["text"]["format"]["schema"],
        "model_of": lambda request, body: body["model"],
    },
    "gemini": {
        "success": gemini_success,
        "refusal": gemini_refusal,
        "throttle": lambda: httpx2.Response(
            429,
            json={"error": {"code": 429, "message": "Resource has been exhausted", "status": "RESOURCE_EXHAUSTED", "details": [
                {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "3s"},
            ]}},
        ),
        "quota": lambda: httpx2.Response(
            429,
            json={"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED", "details": [
                {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
            ]}},
        ),
        "missing_model": lambda: httpx2.Response(
            404, json={"error": {"code": 404, "message": "models/nope is not found for API version v1beta", "status": "NOT_FOUND"}}
        ),
        "schema_of": lambda body: body["generationConfig"]["responseJsonSchema"],
        "model_of": lambda request, body: request.url.path.split("/models/")[1].split(":")[0],
    },
    "anthropic": {
        "success": anthropic_success,
        "refusal": anthropic_refusal,
        "throttle": lambda: httpx2.Response(
            429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "Rate limited"}}, headers={"retry-after": "3"}
        ),
        "quota": lambda: httpx2.Response(
            429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "Spend limit reached", "details": {"error_code": "enforced_spend_limit_reached"}}}
        ),
        "missing_model": lambda: httpx2.Response(
            404, json={"type": "error", "error": {"type": "not_found_error", "message": "model: nope"}}
        ),
        "schema_of": lambda body: body["output_config"]["format"]["schema"],
        "model_of": lambda request, body: body["model"],
    },
}


class Harness:
    """A backend plus a scripted server, and a scheduler that never really sleeps."""

    def __init__(self, provider: str, responses: list, fallbacks: tuple[str, ...] = ()):
        self.provider = provider
        self.sent: list[tuple[str, dict]] = []
        self.sleeps: list[float] = []
        if provider == "fake":
            self.backend = FakeBackend(list(responses), model="first-model")
        else:
            queue = list(responses)
            wire = WIRES[provider]

            def handler(request: httpx2.Request) -> httpx2.Response:
                body = json.loads(request.content or b"{}")
                self.sent.append((wire["model_of"](request, body), body))
                return queue.pop(0)()

            client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
            from specflow.llm.select import PROVIDERS, BackendChoice, build

            self.backend = build(BackendChoice(PROVIDERS[provider], "test-key-123456", "first-model", ()), http_client=client)

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.scheduler = Scheduler(
            self.backend, SchedulerConfig(max_attempts=10, reserved={}), Journal(None), CallCache(None),
            fallbacks=fallbacks, sleep=fake_sleep,
        )

    def models_used(self) -> list[str]:
        if self.provider == "fake":
            return [m for _, m in self.backend.requests]
        return [m for m, _ in self.sent]

    async def ask(self):
        try:
            return await structured(self.scheduler, stage="review", system="sys", prompt="текст", output=Answer)
        finally:
            await self.backend.aclose()


def responses(provider: str, *kinds: str):
    """Script entries for a provider: wire responses, or fake results/errors."""
    out = []
    for kind in kinds:
        if provider == "fake":
            out.append({
                "good": ok(GOOD), "bad": ok(BAD),
                "refusal": ModelResult("", Finish.refusal, "first-model", refusal="no"),
                "throttle": RateLimited("429", retry_after_s=3.0, status=429),
                "quota": QuotaExhausted("quota", status=429),
                "missing_model": ModelUnavailable("404", status=404),
            }[kind])
        else:
            wire = WIRES[provider]
            out.append({
                "good": lambda w=wire: w["success"](GOOD),
                "bad": lambda w=wire: w["success"](BAD),
                "refusal": wire["refusal"], "throttle": wire["throttle"],
                "quota": wire["quota"], "missing_model": wire["missing_model"],
            }[kind])
    return out


PROVIDER_IDS = ["openai", "gemini", "anthropic", "fake"]


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_schema_constrained_call(provider):
    h = Harness(provider, responses(provider, "good"))
    result = run(h.ask())
    assert result.value == Answer.model_validate(GOOD)
    assert not result.repaired
    if provider != "fake":
        schema = WIRES[provider]["schema_of"](h.sent[0][1])
        assert schema["required"] == ["items"] and schema["additionalProperties"] is False
        item = schema["properties"]["items"]["items"]
        assert set(item["required"]) == {"quote", "severity", "steps"}


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_schema_violation_triggers_one_repair(provider):
    h = Harness(provider, responses(provider, "bad", "good"))
    result = run(h.ask())
    assert result.repaired and result.value.items[0].steps == ["Проверить срок"]
    assert len(h.models_used()) == 2


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_second_violation_is_a_stage_error(provider):
    h = Harness(provider, responses(provider, "bad", "bad"))
    with pytest.raises(StageError) as info:
        run(h.ask())
    assert info.value.failure == StageFailure.invalid_output


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_throttling_waits_for_the_hint_and_keeps_the_model(provider):
    h = Harness(provider, responses(provider, "throttle", "good"), fallbacks=("other-model",))
    result = run(h.ask())
    assert result.value.items
    assert h.sleeps == [3.0]
    assert h.models_used() == ["first-model", "first-model"]  # never switch on 429


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_exhausted_quota_is_not_retried(provider):
    h = Harness(provider, responses(provider, "quota"))
    with pytest.raises(StageError) as info:
        run(h.ask())
    assert isinstance(info.value.cause, QuotaExhausted)
    assert h.sleeps == []


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_unavailable_model_falls_back(provider):
    h = Harness(provider, responses(provider, "missing_model", "good"), fallbacks=("other-model",))
    result = run(h.ask())
    assert result.value.items
    assert h.models_used() == ["first-model", "other-model"]
    assert h.scheduler.unavailable == ["first-model"]


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_unavailable_model_without_fallback_is_a_stage_error(provider):
    h = Harness(provider, responses(provider, "missing_model"))
    with pytest.raises(StageError) as info:
        run(h.ask())
    assert isinstance(info.value.cause, ModelUnavailable)


@pytest.mark.parametrize("provider", PROVIDER_IDS)
def test_refusal_is_a_stage_error_without_repair(provider):
    h = Harness(provider, responses(provider, "refusal"))
    with pytest.raises(StageError) as info:
        run(h.ask())
    assert info.value.failure == StageFailure.refused
    assert len(h.models_used()) == 1


def test_anthropic_models_with_refusal_fallback_use_the_beta_route():
    sent = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append((request.headers.get("anthropic-beta"), json.loads(request.content)))
        return anthropic_success(GOOD, model="claude-opus-5-5")

    from specflow.llm.select import PROVIDERS, BackendChoice, build

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    backend = build(BackendChoice(PROVIDERS["anthropic"], "test-key-123456", None, ()), http_client=client)
    assert backend.model == "claude-opus-5-5"
    scheduler = Scheduler(backend, SchedulerConfig(reserved={}), Journal(None), CallCache(None))

    async def go():
        try:
            return await structured(scheduler, stage="review", system="s", prompt="p", output=Answer)
        finally:
            await backend.aclose()

    result = run(go())
    assert result.model == "claude-opus-5-5"
    beta, body = sent[0]
    assert "server-side-fallback-2026-07-01" in beta
    assert body["fallbacks"] == "default"
    assert "temperature" not in body


def test_openai_commentary_messages_are_not_parsed():
    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(openai_success(GOOD).content)
        commentary = copy.deepcopy(next(i for i in body["output"] if i["type"] == "message"))
        commentary["phase"] = "commentary"
        commentary["content"][0]["text"] = "Сейчас проверю документ."
        body["output"].insert(0, commentary)
        return httpx2.Response(200, json=body)

    from specflow.llm.select import PROVIDERS, BackendChoice, build

    backend = build(BackendChoice(PROVIDERS["openai"], "test-key-123456", "m", ()),
                    http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    scheduler = Scheduler(backend, SchedulerConfig(reserved={}), Journal(None), CallCache(None))

    async def go():
        try:
            return await structured(scheduler, stage="review", system="s", prompt="p", output=Answer)
        finally:
            await backend.aclose()

    assert run(go()).value == Answer.model_validate(GOOD)
