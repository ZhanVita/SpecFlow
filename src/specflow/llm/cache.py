"""Content-addressed call cache on disk.

Keyed by backend, model, prompt, schema and settings. Only results that passed
validation are stored, so a bad answer is never replayed. Re-running the same
command skips finished calls; this is how the sequential engine resumes.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from specflow.llm.port import Finish, ModelRequest, ModelResult, Usage


def cache_key(backend: str, model: str, request: ModelRequest) -> str:
    material = {
        "backend": backend,
        "model": model,
        "system": request.system,
        "prompt": request.prompt,
        "schema_name": request.schema_name,
        "schema": request.json_schema,
        "native_schema": request.native_schema,
        "max_output_tokens": request.max_output_tokens,
    }
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class CallCache:
    def __init__(self, directory: Path | None):
        self.directory = directory

    @property
    def enabled(self) -> bool:
        return self.directory is not None

    def _path(self, key: str) -> Path:
        assert self.directory is not None
        return self.directory / key[:2] / f"{key}.json"

    def get(self, key: str) -> ModelResult | None:
        if not self.enabled:
            return None
        path = self._path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return ModelResult(
                text=data["text"],
                finish=Finish(data["finish"]),
                model=data.get("model"),
                usage=Usage(**data.get("usage", {})),
                refusal=data.get("refusal"),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: str, result: ModelResult) -> None:
        if not self.enabled:
            return
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "text": result.text,
            "finish": result.finish.value,
            "model": result.model,
            "usage": asdict(result.usage),
            "refusal": result.refusal,
        }
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def drop(self, key: str) -> None:
        if self.enabled:
            self._path(key).unlink(missing_ok=True)
