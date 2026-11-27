"""A scripted backend for tests: replays results and failures without a key.

Each script entry is a ModelResult, a BackendError to raise, or a callable that
takes the ModelRequest and returns either. Entries can be keyed by stage; the
"*" queue serves any stage. Every request is recorded.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any, Union

from specflow.llm.port import BackendError, Capabilities, Finish, ModelRequest, ModelResult, Usage

Entry = Union[ModelResult, BackendError, Callable[[ModelRequest], Any]]


def ok(payload: Any, model: str = "fake-model") -> ModelResult:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return ModelResult(text=text, finish=Finish.stop, model=model, usage=Usage(10, 5))


class FakeBackend:
    name = "fake"

    def __init__(self, script: dict[str, list[Entry]] | list[Entry] | None = None, *, model: str = "fake-model",
                 native_schema: bool = True):
        self.model = model
        self.capabilities = Capabilities(native_schema=native_schema, reports_usage=True, reports_model_version=True,
                                         default_concurrency=4)
        self.requests: list[tuple[ModelRequest, str]] = []
        self._queues: dict[str, deque[Entry]] = defaultdict(deque)
        if isinstance(script, list):
            self._queues["*"].extend(script)
        elif script:
            for stage, entries in script.items():
                self._queues[stage].extend(entries)

    def add(self, entry: Entry, stage: str = "*") -> None:
        self._queues[stage].append(entry)

    async def aclose(self) -> None:
        return None

    async def complete(self, request: ModelRequest, *, model: str | None = None) -> ModelResult:
        used = model or self.model
        self.requests.append((request, used))
        queue = self._queues.get(request.stage) or self._queues.get("*")
        if not queue:
            raise AssertionError(f"fake backend has no scripted answer for stage {request.stage!r}")
        entry = queue.popleft()
        if callable(entry) and not isinstance(entry, (ModelResult, BackendError)):
            entry = entry(request)
        if isinstance(entry, BackendError):
            raise entry
        if entry.model is None or entry.model == "fake-model":
            entry = ModelResult(entry.text, entry.finish, used, entry.usage, entry.refusal, entry.rate_limits)
        return entry
