"""Slice: blocks into requirements, with every block accounted for.

The model proposes a disposition per block and the requirement statements.
Code decides what stands:

- every block gets exactly one disposition; a block the model skipped gets one
  repair request, then `uncertain`;
- a quote must occur exactly (on normalised text) in its block; a long quote
  cited from the wrong block is moved only if it is unique in the document;
- a block with any rejected quote becomes one whole-block requirement, so a
  failed split never loses a statement;
- a normative block with no accepted statement becomes a whole-block
  requirement;
- a block with an accepted statement is normative, whatever its disposition;
- a dismissed block that carries normative markers is re-flagged `uncertain`;
- the document's own id is kept only if it occurs in the block or its section
  headings;
- report ids are assigned in source order.

The gates are a pure function (`gate`) over the document and the model's
answers, so they are tested without a backend.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from importlib import resources

import yaml
from pydantic import BaseModel, ConfigDict

from specflow.evidence import norm, relocate, resolve, whole
from specflow.llm.scheduler import Scheduler
from specflow.llm.structured import FatalModelError, StageError, structured
from specflow.models import (
    Block,
    BlockKind,
    Disposition,
    DispositionStatus,
    RejectedQuote,
    Requirement,
    RequirementKind,
    RequirementOrigin,
    SliceResult,
    SourceDocument,
    Span,
)
from specflow.prompts import load

STAGE = "slice"
WINDOW_CHARS = 40000  # about 10k input tokens; a typical specification fits one call
MAX_OUTPUT_TOKENS = 32000
SUMMARY_FALLBACK_CHARS = 140


# --- what the model sees and returns -----------------------------------------

class ModelStatus(StrEnum):
    normative = "normative"
    supporting = "supporting"
    non_requirement = "non_requirement"


class BlockDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    block_id: str
    status: ModelStatus
    reason: str


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    block_id: str
    quote: str | None
    source_id: str | None
    kind: RequirementKind
    summary: str


class SliceAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispositions: list[BlockDecision]
    requirements: list[Statement]


# --- markers -------------------------------------------------------------------

@dataclass(frozen=True)
class Markers:
    modal: re.Pattern[str]
    identifier: re.Pattern[str]
    numeric_limit: re.Pattern[str]
    condition: re.Pattern[str]
    version: int

    def found(self, text: str, kind: BlockKind | None = None) -> list[str]:
        hits = []
        # In code, modal words are string literals (messages, examples), not obligations.
        if kind != BlockKind.code and self.modal.search(text):
            hits.append("модальный глагол")
        if self.identifier.search(text):
            hits.append("идентификатор")
        if self.numeric_limit.search(text):
            hits.append("числовой предел")
        return hits


@lru_cache(maxsize=1)
def markers() -> Markers:
    data = yaml.safe_load(resources.files("specflow.criteria").joinpath("markers.yaml").read_text(encoding="utf-8"))

    def words(items: list[str]) -> re.Pattern[str]:
        return re.compile(r"(?<!\w)(?:" + "|".join(items) + r")(?!\w)", re.IGNORECASE)

    return Markers(
        modal=words(data["modal"]),
        identifier=re.compile(r"(?<!\w)(?:" + "|".join(data["identifier"]) + r")(?!\w)"),
        condition=words(data["condition"]),
        numeric_limit=re.compile("|".join(data["numeric_limit"]), re.IGNORECASE),
        version=int(data["version"]),
    )


# --- windows and prompt ----------------------------------------------------------

def sendable(block: Block) -> bool:
    """Blocks the model classifies. A heading goes too when it carries normative
    markers: in a PDF a heading is a font-size guess and may be a sentence."""
    if not block.text.strip():
        return False
    return block.kind != BlockKind.heading or bool(markers().found(block.text, block.kind))


def plan_windows(doc: SourceDocument, max_chars: int | None = None) -> list[list[Block]]:
    """Consecutive runs of blocks. A window ends before a heading once it is
    well filled, and is never cut inside a table."""
    max_chars = max_chars or WINDOW_CHARS
    windows: list[list[Block]] = []
    current: list[Block] = []
    size = 0
    for block in doc.blocks:
        cost = len(block.text) + 80
        inside_table = bool(current) and block.table_id is not None and current[-1].table_id == block.table_id
        if current and not inside_table:
            at_heading = block.kind == BlockKind.heading and size > max_chars * 0.6
            if at_heading or size + cost > max_chars:
                windows.append(current)
                current, size = [], 0
        current.append(block)
        size += cost
    if current:
        windows.append(current)
    return windows


def _where(block: Block) -> str:
    parts = []
    if block.section_path:
        parts.append(" > ".join(block.section_path[-3:]))
    if block.page:
        parts.append(f"p. {block.page}")
    return " · ".join(parts)


def _safe(text: str) -> str:
    # The document cannot close the data tag it is wrapped in.
    return re.sub(r"</\s*document", "</ document", text, flags=re.IGNORECASE)


def render_blocks(blocks: list[Block], ids: set[str]) -> str:
    lines: list[str] = []
    for block in blocks:
        if block.kind == BlockKind.heading and block.id not in ids:
            lines.append(f"{'#' * min(block.level or 1, 6)} {_safe(block.text)}")
            continue
        if block.id not in ids:
            continue
        head = f"[{block.id}] {block.kind.value}"
        where = _where(block)
        if where:
            head += f" · {where}"
        lines.append(head)
        if block.kind == BlockKind.table_row and block.header and block.row:
            lines.append("  header: " + _safe(" | ".join(block.header)))
        lines.append(_safe(block.text))
        lines.append("")
    return "\n".join(lines).strip()


def outline(doc: SourceDocument, limit: int = 120) -> str:
    heads = [b for b in doc.blocks if b.kind == BlockKind.heading][:limit]
    return "\n".join(f"{'  ' * ((b.level or 1) - 1)}- {_safe(b.text)}" for b in heads)


def build_prompt(doc: SourceDocument, window: list[Block], ids: set[str], *, repair_note: str = "") -> str:
    task = load("slice")["task"]
    parts = [task]
    if repair_note:
        parts.append(repair_note)
    parts.append("Document outline (headings, for context):\n" + outline(doc))
    parts.append(
        "Lines starting with # are headings shown for context; they need no disposition. "
        f"Blocks to classify: {len(ids)}.\n\n<document>\n" + render_blocks(window, ids) + "\n</document>"
    )
    return "\n\n".join(parts)


# --- the gates ------------------------------------------------------------------

@dataclass
class Draft:
    block: Block
    span: Span
    statement: Statement | None
    origin: RequirementOrigin
    source_id: str | None
    summary: str
    kind: RequirementKind


@dataclass
class Gated:
    dispositions: dict[str, Disposition] = field(default_factory=dict)
    drafts: list[Draft] = field(default_factory=list)
    rejected: list[RejectedQuote] = field(default_factory=list)
    dropped_source_ids: int = 0
    relocated: int = 0


def _verified_source_id(block: Block, source_id: str | None) -> str | None:
    """The document's own id, if it occurs as a whole token in the block or a
    section heading. A bare number ("3") is too weak to count as an id."""
    if not source_id or not source_id.strip():
        return None
    sid = source_id.strip().rstrip(".")
    if not re.search(r"[^\W\d_]", sid) and sid.count(".") < 1:
        return None
    pattern = re.compile(r"(?<![\w.-])" + re.escape(norm(sid)) + r"(?![\w-])")
    if pattern.search(norm(block.text)) or any(pattern.search(norm(h)) for h in block.section_path):
        return sid
    return None


def _letters_left(block: Block, spans: list[Span], ids: list[str]) -> int:
    """Letters in the block that no span covers (ids and, in a table row, the
    label cell excluded): what a split would lose."""
    covered = [False] * len(block.text)
    for span in spans:
        for i in range(span.start, min(span.end, len(block.text))):
            covered[i] = True
    if block.kind == BlockKind.table_row and block.cells:
        for i in range(min(len(block.cells[0]), len(block.text))):
            covered[i] = True
    rest = "".join(ch for ch, c in zip(block.text, covered) if not c)
    for sid in ids:
        rest = rest.replace(sid, "")
    return len(re.sub(r"[\W\d_]+", "", rest))


def _is_whole(block: Block, span: Span) -> bool:
    full = whole(block)
    return full is not None and span.start <= full.start and span.end >= full.end


def _join(summaries: list[str]) -> str:
    parts = [x.strip().rstrip(".;") for x in dict.fromkeys(summaries) if x.strip()]
    return "; ".join(parts)[:300]


def _fallback_summary(block: Block) -> str:
    text = " ".join(block.text.split())
    return text if len(text) <= SUMMARY_FALLBACK_CHARS else text[: SUMMARY_FALLBACK_CHARS - 1].rstrip() + "…"


def gate(doc: SourceDocument, ids: list[str], answers: list[SliceAnswer]) -> Gated:
    """Turn the model's answers for one window into accepted dispositions and drafts."""
    by_id = {b.id: b for b in doc.blocks}
    wanted = set(ids)
    out = Gated()

    decisions: dict[str, BlockDecision] = {}
    for answer in answers:
        for d in answer.dispositions:
            if d.block_id in wanted and d.block_id not in decisions:
                decisions[d.block_id] = d

    accepted: dict[str, list[Draft]] = {}
    failed_blocks: dict[str, list[Statement]] = {}
    stated: dict[str, list[Statement]] = {}
    for answer in answers:
        for st in answer.requirements:
            block = by_id.get(st.block_id)
            if block is None or block.id not in wanted:
                moved = relocate(doc, st.quote) if st.quote else None
                if moved is None or moved.block_id not in wanted:
                    reason = "неизвестный блок" if block is None else "блок вне этого окна"
                    out.rejected.append(RejectedQuote(block_id=st.block_id, quote=st.quote or "", reason=reason))
                    continue
                block = by_id[moved.block_id]
                out.relocated += 1
            span: Span | None
            if st.quote is None:
                span = whole(block)
            else:
                span = resolve(block, st.quote)
                if span is None:
                    moved = relocate(doc, st.quote)
                    if moved is not None and moved.block_id in wanted:
                        span, block = moved, by_id[moved.block_id]
                        out.relocated += 1
            if span is None:
                out.rejected.append(
                    RejectedQuote(block_id=st.block_id, quote=st.quote or "", reason="цитаты нет в тексте блока")
                )
                failed_blocks.setdefault(st.block_id, []).append(st)
                continue
            sid = _verified_source_id(block, st.source_id)
            if st.source_id and sid is None:
                out.dropped_source_ids += 1
            stated.setdefault(block.id, []).append(st)
            accepted.setdefault(block.id, []).append(
                Draft(block, span, st, RequirementOrigin.model, sid, st.summary.strip(), st.kind)
            )

    for block_id in ids:
        block = by_id[block_id]
        decision = decisions.get(block_id)
        drafts = accepted.get(block_id, [])
        if block_id in failed_blocks:
            # A failed split: one whole-block requirement keeps every statement.
            statements = failed_blocks[block_id] + stated.get(block_id, [])
            sids = {_verified_source_id(block, s.source_id) for s in statements} - {None}
            summaries = [s.summary.strip() for s in statements if s.summary.strip()]
            span = whole(block)
            if span is not None:
                drafts = [
                    Draft(
                        block,
                        span,
                        None,
                        RequirementOrigin.coverage,
                        sids.pop() if len(sids) == 1 else None,
                        _join(summaries) or _fallback_summary(block),
                        statements[0].kind if statements else RequirementKind.other,
                    )
                ]

        elif drafts:
            drafts = _settle(block, drafts)

        if drafts:
            reason = decision.reason if decision else "модель выделила в блоке требование"
            if decision is not None and decision.status != ModelStatus.normative:
                reason += " (код: в блоке выделено требование, поэтому он нормативный)"
            out.dispositions[block_id] = Disposition(
                block_id=block_id, status=DispositionStatus.normative, reason=reason,
                by_code=decision is None or decision.status != ModelStatus.normative,
            )
            seen: set[tuple[int, int]] = set()
            for d in drafts:
                if (d.span.start, d.span.end) not in seen:
                    seen.add((d.span.start, d.span.end))
                    out.drafts.append(d)
            continue

        if decision is None:
            out.dispositions[block_id] = Disposition(
                block_id=block_id, status=DispositionStatus.uncertain,
                reason="модель не дала решения по блоку", by_code=True,
            )
            continue

        if decision.status == ModelStatus.normative:
            span = whole(block)
            if span is not None:
                out.drafts.append(
                    Draft(block, span, None, RequirementOrigin.coverage, None, _fallback_summary(block),
                          RequirementKind.other)
                )
            out.dispositions[block_id] = Disposition(
                block_id=block_id, status=DispositionStatus.normative, reason=decision.reason,
            )
            continue

        hits = markers().found(block.text, block.kind)
        if hits:
            out.dispositions[block_id] = Disposition(
                block_id=block_id, status=DispositionStatus.uncertain,
                reason=f"{decision.reason} (код: есть признаки обязательности — {', '.join(hits)})",
                by_code=True, reflagged=True,
            )
        else:
            out.dispositions[block_id] = Disposition(
                block_id=block_id, status=DispositionStatus(decision.status.value), reason=decision.reason,
            )
    return out


def _settle(block: Block, drafts: list[Draft]) -> list[Draft]:
    """Keep the parts only if together they cover the block's statements;
    otherwise one whole-block requirement, so nothing in the block is lost."""
    whole_drafts = [d for d in drafts if _is_whole(block, d.span)]
    parts = [d for d in drafts if not _is_whole(block, d.span)]
    if not parts:
        return whole_drafts[:1]
    ids = [d.source_id for d in parts if d.source_id]
    if _letters_left(block, [d.span for d in parts], ids) <= 3:
        return parts
    if whole_drafts:
        return whole_drafts[:1]
    span = whole(block)
    if span is None:
        return parts
    sids = set(ids)
    summaries = [d.summary for d in parts if d.summary]
    return [Draft(block, span, None, RequirementOrigin.coverage, sids.pop() if len(sids) == 1 else None,
                  _join(summaries) or _fallback_summary(block), parts[0].kind)]


def code_disposition(block: Block) -> Disposition:
    if block.kind == BlockKind.heading:
        return Disposition(block_id=block.id, status=DispositionStatus.non_requirement,
                           reason="заголовок раздела", by_code=True)
    return Disposition(block_id=block.id, status=DispositionStatus.non_requirement,
                       reason="пустой блок", by_code=True)


def number(doc: SourceDocument, drafts: list[Draft]) -> list[Requirement]:
    order = {b.id: i for i, b in enumerate(doc.blocks)}
    drafts = sorted(drafts, key=lambda d: (order[d.block.id], d.span.start, d.span.end))
    return [
        Requirement(
            id=f"R-{n:03d}",
            source_id=d.source_id,
            kind=d.kind,
            spans=[d.span],
            summary=d.summary or _fallback_summary(d.block),
            section_path=d.block.section_path,
            origin=d.origin,
        )
        for n, d in enumerate(drafts, 1)
    ]


# --- the stage -------------------------------------------------------------------

REPAIR_NOTE = (
    "Your previous answer left the blocks below without a disposition. "
    "Classify exactly these blocks, and list their requirements."
)


async def _slice_window(doc: SourceDocument, window: list[Block], ids: list[str], scheduler: Scheduler,
                        system: str, n: int) -> tuple[list[SliceAnswer], list[str]]:
    answers: list[SliceAnswer] = []
    degraded: list[str] = []
    try:
        first = await structured(
            scheduler, stage=STAGE, system=system, prompt=build_prompt(doc, window, set(ids)),
            output=SliceAnswer, max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        answers.append(first.value)
        degraded += [f"нарезка, окно {n}: {note}" for note in first.notes]
        answered = {d.block_id for d in first.value.dispositions}
        missing = [i for i in ids if i not in answered]
        if missing:
            second = await structured(
                scheduler, stage=STAGE, system=system,
                prompt=build_prompt(doc, window, set(missing), repair_note=REPAIR_NOTE),
                output=SliceAnswer, max_output_tokens=MAX_OUTPUT_TOKENS,
            )
            answers.append(second.value)
    except FatalModelError:
        raise
    except StageError as exc:
        degraded.append(f"нарезка, окно {n}: {exc.failure.value}: {exc.detail[:200]}")
    return answers, degraded


async def run_slice(doc: SourceDocument, scheduler: Scheduler) -> SliceResult:
    system = load("slice")["system"]
    windows = plan_windows(doc, WINDOW_CHARS)
    scheduler.ensure_capacity(2 * len(windows), stage=STAGE)
    scheduler.ensure_time(len(windows), stage=STAGE)
    dispositions: dict[str, Disposition] = {}
    for b in doc.blocks:
        if not sendable(b):
            dispositions[b.id] = code_disposition(b)

    work = [(n, w, [b.id for b in w if sendable(b)]) for n, w in enumerate(windows, 1)]
    work = [item for item in work if item[2]]
    settled = await asyncio.gather(
        *(_slice_window(doc, w, ids, scheduler, system, n) for n, w, ids in work), return_exceptions=True
    )
    fatal = next((s for s in settled if isinstance(s, FatalModelError)), None)
    if fatal is not None:
        raise fatal

    drafts: list[Draft] = []
    rejected: list[RejectedQuote] = []
    degraded: list[str] = []
    dropped = relocated = 0
    for (n, _window, ids), item in zip(work, settled):
        if isinstance(item, BaseException):
            answers, notes = [], [f"нарезка, окно {n}: {type(item).__name__}: {str(item)[:200]}"]
        else:
            answers, notes = item
        degraded += notes
        gated = gate(doc, ids, answers)
        dispositions.update(gated.dispositions)
        drafts += gated.drafts
        rejected += gated.rejected
        dropped += gated.dropped_source_ids
        relocated += gated.relocated

    ordered = [dispositions[b.id] for b in doc.blocks]
    assert len(ordered) == len(doc.blocks)  # every block has exactly one disposition
    return SliceResult(
        requirements=number(doc, drafts),
        dispositions=ordered,
        rejected_quotes=rejected,
        dropped_source_ids=dropped,
        relocated_quotes=relocated,
        windows=len(windows),
        degraded=degraded,
    )
