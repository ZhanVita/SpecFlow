"""The quality criteria as data (criteria.yaml) and the normative markers (markers.yaml)."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources

import yaml


@dataclass(frozen=True)
class Criterion:
    id: str
    name: str
    standard: str
    assessability: str  # "document" | "needs_context"
    meaning: str = ""
    scope: str = ""  # set criteria: conflicts, gaps, trace, issues
    checklist: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Criteria:
    version: int
    requirement: tuple[Criterion, ...]
    set: tuple[Criterion, ...]

    @property
    def assessable(self) -> tuple[Criterion, ...]:
        return tuple(c for c in self.requirement if c.assessability == "document")

    @property
    def needs_context(self) -> tuple[Criterion, ...]:
        return tuple(c for c in self.requirement if c.assessability == "needs_context")

    @property
    def set_assessable(self) -> tuple[Criterion, ...]:
        return tuple(c for c in self.set if c.assessability == "document")

    def name(self, criterion_id: str) -> str:
        for c in self.requirement + self.set:
            if c.id == criterion_id:
                return c.name
        return criterion_id


@lru_cache(maxsize=1)
def criteria() -> Criteria:
    data = yaml.safe_load(resources.files(__name__).joinpath("criteria.yaml").read_text(encoding="utf-8"))

    def build(items: list[dict]) -> tuple[Criterion, ...]:
        return tuple(
            Criterion(
                id=i["id"],
                name=i["name"],
                standard=i["standard"],
                assessability=i["assessability"],
                meaning=i.get("meaning", ""),
                scope=i.get("scope", ""),
                checklist=tuple(i.get("checklist", [])),
            )
            for i in items
        )

    return Criteria(version=int(data["version"]), requirement=build(data["requirement"]), set=build(data["set"]))
