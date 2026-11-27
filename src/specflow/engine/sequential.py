"""The default engine: stages in a fixed order, no framework.

Order: ingest and the intake gate, then the model configuration, then the
stages. An unusable input ends with a diagnostic report and no model call;
credentials are looked at only after the input has been diagnosed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from specflow.config import ConfigError, Settings
from specflow.ingest.intake import ingest
from specflow.llm.cache import CallCache
from specflow.llm.journal import Journal
from specflow.llm.port import Backend
from specflow.llm.scheduler import Scheduler, SchedulerConfig
from specflow.llm.select import BackendChoice, build, choose, fallback_chain
from specflow.llm.structured import FatalModelError
from specflow.models import (
    Diagnostic,
    DispositionStatus,
    FindingStatus,
    QuestionPriority,
    QuestionsResult,
    ReviewResult,
    RunPassport,
    SetReviewResult,
    SliceResult,
    SourceDocument,
    StageCall,
    Verdict,
    VerdictDecision,
    VerifyOutcome,
    VerifyResult,
)
from specflow.criteria import criteria
from specflow.stages.review import plan_batches, run_review
from specflow.stages.setreview import SECONDS_PER_CALL as SET_SECONDS_PER_CALL, groups as set_groups, run_setreview
from specflow.stages.questions import run_questions
from specflow.stages.verify import run_verify
from specflow.stages.slice import markers, run_slice
from specflow.stages.verdict import Coverage, decide, unchecked
from specflow.prompts import bundle_sha256
from specflow.report.render import PassportFacts, render_diagnostic, write_atomic
from specflow.report.html import render_html
from specflow.report.review import render_review
from specflow.version import agent_version

EXIT_OK = 0
EXIT_UNUSABLE_INPUT = 2
EXIT_CONFIG = 3
EXIT_INCOMPLETE = 4

NO_MODEL = "не вызывалась"


@dataclass(frozen=True)
class RunOutcome:
    exit_code: int
    report_path: Path | None
    diagnostic: Diagnostic | None = None
    config_error: str | None = None


@dataclass
class RunContext:
    run_id: str
    run_dir: Path
    backend: Backend
    scheduler: Scheduler
    journal: Journal
    fallbacks: tuple[str, ...]


def _sha256_or_none(path: Path) -> str | None:
    try:
        if path.is_file() and path.stat().st_size > 0:
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        pass
    return None


def _context(doc: SourceDocument, settings: Settings, started: datetime, backend: Backend | None,
             choice: BackendChoice | None) -> RunContext:
    run_id = f"{started:%Y%m%d-%H%M%S}-{doc.sha256[:8]}"
    run_dir = settings.run_dir / run_id
    if backend is None:
        assert choice is not None
        backend = build(choice)
    fallbacks = fallback_chain(choice, backend) if choice else ()
    secrets = (choice.api_key,) if choice else ()
    journal = Journal(run_dir, secrets=secrets)
    cache = CallCache(settings.run_dir / "cache" if settings.cache else None)
    config = SchedulerConfig(
        max_attempts=settings.max_calls,
        time_limit_s=settings.time_limit_s,
        concurrency=settings.concurrency or backend.capabilities.default_concurrency,
        requests_per_minute=settings.requests_per_minute,
    )
    scheduler = Scheduler(backend, config, journal, cache, fallbacks)
    return RunContext(run_id, run_dir, backend, scheduler, journal, fallbacks)


def _passport(doc: SourceDocument, ctx: RunContext, started: datetime, exit_code: int,
              degraded: list[str], rejected_findings: int = 0, limits: list[str] | None = None,
              state: "RunState | None" = None, profile: str = "default") -> RunPassport:
    totals = ctx.journal.totals
    findings = state.findings if state else []
    verified = len(state.verify.selected) if state and state.verify else 0
    return RunPassport(
        run_id=ctx.run_id,
        document=doc.name,
        document_sha256=doc.sha256,
        document_format=doc.format,
        started_at=started.isoformat(timespec="seconds"),
        agent_version=agent_version(),
        backend=ctx.backend.name,
        configured_model=ctx.backend.model,
        fallback_models=list(ctx.fallbacks),
        unavailable_models=list(ctx.scheduler.unavailable),
        served_by=[StageCall(stage=s, models=sorted(m)) for s, m in sorted(totals.models.items())],
        prompt_bundle_sha256=bundle_sha256(),
        criteria_version=f"criteria v{criteria().version}, markers v{markers().version}",
        attempts=totals.attempts,
        cache_hits=totals.cache_hits,
        input_tokens=totals.input_tokens,
        output_tokens=totals.output_tokens,
        rejected_findings=rejected_findings,
        verified_findings=verified,
        refuted_findings=sum(1 for f in findings if f.status == FindingStatus.refuted),
        unverified_findings=sum(1 for f in findings if f.status == FindingStatus.unverified),
        degraded_stages=degraded,
        limit_notes=list(limits or []),
        profile=profile,
        exit_code=exit_code,
    )


@dataclass
class RunState:
    """Everything the stages produced; the sequential engine's state."""

    slice: SliceResult | None = None
    review: ReviewResult | None = None
    setreview: SetReviewResult | None = None
    verify: VerifyResult | None = None
    questions: QuestionsResult | None = None
    verdict: Verdict | None = None
    degraded: list[str] = field(default_factory=list)

    @property
    def findings(self):
        return (self.review.findings if self.review else []) + (self.setreview.findings if self.setreview else [])


async def _review(doc: SourceDocument, ctx: RunContext, settings: Settings) -> RunState:
    state = RunState()
    state.slice = await run_slice(doc, ctx.scheduler)
    state.degraded += state.slice.degraded
    # Review and set review read the same inventory and do not depend on each
    # other; a fatal error is raised only after both have settled. They share
    # the run's deadline and the scheduler's slots, so time for both is
    # reserved before either starts.
    reqs = state.slice.requirements
    if reqs:
        batches, set_calls = len(plan_batches(reqs)), len(set_groups(reqs))
        ctx.scheduler.ensure_time(batches + set_calls, stage="review+setreview",
                                  seconds_per_call=max(150.0, SET_SECONDS_PER_CALL * set_calls / (batches + set_calls)))
    # Set review goes first so its calls (the longest of the run) take slots
    # before the review batches.
    setreview, review = await asyncio.gather(
        run_setreview(doc, state.slice, ctx.scheduler),
        run_review(doc, state.slice.requirements, ctx.scheduler),
        return_exceptions=True,
    )
    fatal = next((r for r in (review, setreview) if isinstance(r, FatalModelError)), None)
    if fatal is not None:
        raise fatal
    for r in (review, setreview):
        if isinstance(r, BaseException):
            raise r
    state.review, state.setreview = review, setreview
    state.degraded += state.review.degraded + state.setreview.degraded

    settled, state.verify = await run_verify(doc, state.slice.requirements, state.findings, ctx.scheduler)
    state.degraded += state.verify.degraded
    by_id = {f.id: f for f in settled}
    state.review.findings = [by_id[f.id] for f in state.review.findings]
    state.setreview.findings = [by_id[f.id] for f in state.setreview.findings]

    state.questions = await run_questions(doc, state.slice.requirements, state.review.reviews, state.findings,
                                          ctx.scheduler, merge_call=settings.question_call)
    state.degraded += state.questions.degraded

    coverage = Coverage(
        requirements=len(state.slice.requirements),
        unchecked_requirements=unchecked(state.review.reviews),
        set_review_done=state.setreview.done,
        unchecked_set_scopes=state.setreview.scopes_unchecked,
        unreadable_pages=doc.unreadable_pages,
        undecided_blocks=[d.block_id for d in state.slice.dispositions
                          if d.status == DispositionStatus.uncertain and not d.reflagged],
        degraded_stages=state.degraded,
        high_priority_open_questions=sum(1 for q in state.questions.questions if q.priority == QuestionPriority.high),
        unverifiable_findings=[f.id for f in state.findings
                               if f.verification is not None and f.verification.outcome in (VerifyOutcome.failed, VerifyOutcome.missing)],
    )
    state.verdict = decide(state.findings, coverage)
    return state


def json_path(output_path: Path) -> Path:
    """report.md -> report.json; a report already named *.json gets *.data.json."""
    if output_path.suffix.lower() == ".json":
        return output_path.with_name(output_path.stem + ".data.json")
    return output_path.with_suffix(".json")


def html_path(output_path: Path) -> Path:
    """report.md -> report.html; a report already named *.html gets *.visual.html."""
    if output_path.suffix.lower() in (".html", ".htm"):
        return output_path.with_name(output_path.stem + ".visual.html")
    return output_path.with_suffix(".html")


def run(input_path: Path, output_path: Path, settings: Settings, backend: Backend | None = None) -> RunOutcome:
    started = datetime.now().astimezone()
    result = ingest(input_path, settings)

    if isinstance(result, Diagnostic):
        facts = PassportFacts(input_path.name, _sha256_or_none(input_path), started, NO_MODEL, EXIT_UNUSABLE_INPUT)
        write_atomic(output_path, render_diagnostic(result, facts))
        return RunOutcome(EXIT_UNUSABLE_INPUT, output_path, result)

    choice = None
    if backend is None:
        try:
            choice = choose(settings)
        except ConfigError as exc:
            return RunOutcome(EXIT_CONFIG, None, config_error=str(exc))

    ctx = _context(result, settings, started, backend, choice)

    async def go():
        try:
            return await _review(result, ctx, settings)
        finally:
            await ctx.backend.aclose()

    try:
        state = asyncio.run(go())
    except FatalModelError as exc:
        return RunOutcome(EXIT_CONFIG, None, config_error=f"{exc.stage}: {exc.detail}")
    assert state.verdict is not None
    exit_code = EXIT_INCOMPLETE if state.verdict.decision == VerdictDecision.insufficient else EXIT_OK
    rejected = (state.review.rejected_findings if state.review else 0) + (
        len(state.setreview.rejected) if state.setreview else 0)
    passport = _passport(result, ctx, started, exit_code, state.degraded, rejected, ctx.scheduler.budget_notes, state,
                         "default" if settings.question_call else "без вызова для вопросов")
    write_atomic(output_path, render_review(result, passport, state.verdict, state.slice, state.review,
                                            state.setreview, state.verify, state.questions))
    write_atomic(html_path(output_path), render_html(result, passport, state.verdict, state.slice, state.review,
                                                     state.setreview, state.verify, state.questions,
                                                     md_name=output_path.name))
    report_json = {
        "passport": passport.model_dump(mode="json"),
        "verdict": state.verdict.model_dump(mode="json"),
        "slice": state.slice.model_dump(mode="json") if state.slice else None,
        "review": state.review.model_dump(mode="json") if state.review else None,
        "set_review": state.setreview.model_dump(mode="json") if state.setreview else None,
        "verification": state.verify.model_dump(mode="json") if state.verify else None,
        "questions": state.questions.model_dump(mode="json") if state.questions else None,
        "document": {"blocks": len(result.blocks), "pages": len(result.pages)},
    }
    write_atomic(json_path(output_path), json.dumps(report_json, ensure_ascii=False, indent=2))
    return RunOutcome(exit_code, output_path)
