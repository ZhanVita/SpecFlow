"""The review report: the six sections the task statement requires, always.

A section whose stage did not run says so in place; it is never silently
omitted, and the verdict cannot be positive while one is missing.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from specflow.criteria import criteria
from specflow.models import (
    Block,
    BlockKind,
    CriterionStatus,
    DefectType,
    DispositionStatus,
    Finding,
    FindingOrigin,
    QuestionPriority,
    QuestionsResult,
    FindingStatus,
    ReviewResult,
    Severity,
    RequirementKind,
    RequirementOrigin,
    RunPassport,
    SetReviewResult,
    SliceResult,
    SourceDocument,
    TraceLinkKind,
    TraceLinkStatus,
    Verdict,
    VerifyOutcome,
    VerifyResult,
)
from specflow.stages.severity import DefectClass, defect_class
from specflow.stages.verdict import OPEN, in_places, n_findings, place_groups, places, same_place


def _by_place(findings: list[Finding]) -> list[Finding]:
    """Keep the order, but move each finding next to the first one about the same place."""
    out: list[Finding] = []
    for f in findings:
        at = next((i for i in range(len(out) - 1, -1, -1) if same_place(f, out[i])), None)
        if at is None:
            out.append(f)
        else:
            out.insert(at + 1, f)
    return out
from specflow.report.render import FORMAT_NAMES, ISSUE_NAMES, KIND_NAMES, _when, cell, esc

HEADINGS = (
    "Паспорт прогона",
    "Как агент нарезал требования",
    "Проверка каждого требования",
    "Проверка всего набора требований",
    "Сводка",
    "Итог",
)

NOT_RUN = "_Этап не выполнялся._"

KIND_RU = {
    RequirementKind.functional: "функциональное",
    RequirementKind.non_functional: "нефункциональное",
    RequirementKind.data: "данные",
    RequirementKind.interface: "интерфейс",
    RequirementKind.business_rule: "бизнес-правило",
    RequirementKind.acceptance: "критерий приёмки",
    RequirementKind.constraint: "ограничение",
    RequirementKind.other: "прочее",
}
STATUS_RU = {
    DispositionStatus.normative: "нормативный",
    DispositionStatus.supporting: "поясняющий",
    DispositionStatus.non_requirement: "не требование",
    DispositionStatus.uncertain: "неясно",
}


def place(block: Block) -> str:
    parts = []
    if block.section_path:
        parts.append(" › ".join(block.section_path[-2:]))
    lines = f"строки {block.line_start}–{block.line_end}" if block.line_end != block.line_start else f"строка {block.line_start}"
    if block.page:
        if block.page_end and block.page_end != block.page:
            parts.append(f"стр. {block.page}–{block.page_end}, {lines}")
        else:
            parts.append(f"стр. {block.page}, {lines}")
    else:
        parts.append(lines)
    return ", ".join(parts)


def clip(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _slicing(doc: SourceDocument, sl: SliceResult) -> list[str]:
    by_id = {b.id: b for b in doc.blocks}
    counts = {s: 0 for s in DispositionStatus}
    for d in sl.dispositions:
        counts[d.status] += 1
    covered = sum(1 for r in sl.requirements if r.origin == RequirementOrigin.coverage)
    out = [
        f"Выделено требований: **{len(sl.requirements)}**"
        + (f" (из них {covered} — целым блоком по правилу покрытия, отмечены †)" if covered else "")
        + f". Блоков текста: {len(sl.dispositions)} — нормативных {counts[DispositionStatus.normative]}, "
        f"поясняющих {counts[DispositionStatus.supporting]}, не требований {counts[DispositionStatus.non_requirement]}, "
        f"неясных {counts[DispositionStatus.uncertain]}. Окон нарезки: {sl.windows}.",
        "",
        "Идентификатор в отчёте присваивает агент по порядку текста; идентификатор в документе указан, только если он "
        "дословно есть в тексте требования или в заголовке его раздела. Цитата — точный фрагмент документа.",
        "",
    ]
    if sl.requirements:
        out += [
            "| В отчёте | В документе | Вид | Краткая формулировка | Цитата | Место |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for r in sl.requirements:
            span = r.spans[0]
            mark = " †" if r.origin == RequirementOrigin.coverage else ""
            out.append(
                f"| {r.id}{mark} | {cell(r.source_id or '—')} | {KIND_RU[r.kind]} | {cell(r.summary)} | "
                f"{cell('«' + clip(span.text) + '»')} | {cell(place(by_id[span.block_id]))} |"
            )
        out.append("")
    else:
        out += ["Требований не выделено.", ""]

    uncertain = [d for d in sl.dispositions if d.status == DispositionStatus.uncertain]
    if uncertain:
        out += [
            "**Блоки, по которым нужно решение человека.** Модель не признала их требованиями или не дала решения, "
            "но в них есть признаки обязательности; в проверку они не вошли.",
            "",
            "| Блок | Место | Текст | Причина |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for d in uncertain:
            b = by_id[d.block_id]
            out.append(f"| {d.block_id} | {cell(place(b))} | {cell(clip(b.text, 160))} | {cell(d.reason)} |")
        out.append("")
    if sl.rejected_quotes:
        out += [f"**Отклонённые цитаты: {len(sl.rejected_quotes)}.** Модель привела текст, которого нет в указанном "
                "блоке; такие требования взяты целым блоком.", ""]
        for q in sl.rejected_quotes[:20]:
            out.append(f"- {q.block_id}: «{cell(clip(q.quote, 120))}» — {q.reason}")
        out.append("")
    if sl.dropped_source_ids:
        out += [f"Отброшено идентификаторов, которых нет в тексте документа: {sl.dropped_source_ids}.", ""]

    dismissed = [d for d in sl.dispositions
                 if d.status in (DispositionStatus.supporting, DispositionStatus.non_requirement)
                 and by_id[d.block_id].kind != BlockKind.heading]
    if dismissed:
        out += [
            f"<details><summary>Блоки, которые агент не считает требованиями ({len(dismissed)})</summary>",
            "",
            "| Блок | Статус | Место | Текст | Причина |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for d in dismissed:
            b = by_id[d.block_id]
            out.append(f"| {d.block_id} | {STATUS_RU[d.status]} | {cell(place(b))} | {cell(clip(b.text, 160) or '(пусто)')} | {cell(d.reason)} |")
        out += ["", "</details>", ""]
    return out


STAGE_RU = {
    "slice": "нарезка",
    "review": "проверка требований",
    "setreview": "проверка набора",
    "verify": "проверка контрпримером",
    "questions": "вопросы",
}


def _passport(p: RunPassport) -> list[str]:
    started = datetime.fromisoformat(p.started_at)
    if p.served_by:
        served = "; ".join(f"{STAGE_RU.get(s.stage, s.stage)}: {', '.join(s.models)}" for s in p.served_by)
    else:
        served = "обращений к модели не было"
    rows = [
        ("Документ", p.document),
        ("Формат", FORMAT_NAMES[p.document_format]),
        ("SHA-256 документа", p.document_sha256),
        ("Дата прогона", _when(started)),
        ("Провайдер", p.backend),
        ("Модель (настроена)", p.configured_model),
        ("Модель (ответила)", served),
        ("Версия агента", "specflow " + p.agent_version),
        ("Профиль", p.profile),
        ("Проверено поиском контрпримера", f"{p.verified_findings} (опровергнуто {p.refuted_findings}, "
                                           f"не подтверждено {p.unverified_findings})"),
        ("Хеш набора промптов", p.prompt_bundle_sha256[:16]),
        ("Версия критериев", p.criteria_version or "критерии ещё не подключены"),
        ("Обращений к модели", f"{p.attempts} (из кэша: {p.cache_hits})"),
        ("Токены", f"вход {p.input_tokens}, выход {p.output_tokens}"),
        ("Идентификатор прогона", p.run_id),
        ("Код завершения", str(p.exit_code)),
    ]
    if p.fallback_models:
        rows.insert(6, ("Резервные модели", ", ".join(p.fallback_models)))
    if p.unavailable_models:
        rows.insert(7, ("Недоступные модели", ", ".join(p.unavailable_models)))
    if p.limit_notes:
        rows.append(("Лимиты расширены под объём", "; ".join(p.limit_notes)))
    if p.degraded_stages:
        rows.append(("Этапы с деградацией", "; ".join(p.degraded_stages)))
    out = ["| Поле | Значение |", "| :--- | :--- |"]
    out += [f"| {k} | {cell(v)} |" for k, v in rows]
    return out


SEVERITY_RU = {Severity.critical: "Критичный", Severity.major: "Существенный", Severity.minor: "Незначительный"}
DEFECT_RU = {
    DefectType.vague_term: "размытая формулировка",
    DefectType.undefined_term: "неопределённый термин",
    DefectType.missing_condition: "не задано условие",
    DefectType.missing_actor: "не указан исполнитель",
    DefectType.missing_value_or_unit: "нет значения или единицы",
    DefectType.missing_boundary: "не задана граница",
    DefectType.missing_error_case: "не описана ошибка или исключение",
    DefectType.missing_reference: "ссылка на отсутствующее",
    DefectType.placeholder: "заглушка вместо содержания",
    DefectType.compound: "несколько требований в одном",
    DefectType.design_detail: "лишнее проектное решение",
    DefectType.untestable: "непроверяемо",
    DefectType.unmeasurable: "неизмеримо",
    DefectType.inconsistent_naming: "разные названия одного",
    DefectType.contradiction: "противоречие",
    DefectType.embedded_instruction: "инструкция внутри документа",
    DefectType.other: "прочее",
}
SEVERITY_ORDER = {Severity.critical: 0, Severity.major: 1, Severity.minor: 2}


def _pending(f: Finding) -> bool:
    return bool(f.verify_reasons) and f.status == FindingStatus.grounded


def status_short(f: Finding) -> str:
    """The verification state in a few words, for lists."""
    if f.status == FindingStatus.confirmed:
        return "подтверждён проверкой"
    if f.status == FindingStatus.refuted:
        return "опровергнут проверкой"
    if f.status == FindingStatus.unverified:
        if f.verification and f.verification.outcome == VerifyOutcome.inconclusive:
            return "проверка не дала ответа"
        return "не подтверждён проверкой"
    if _pending(f):
        return "ещё не проверен поиском контрпримера"
    return "цитата сверена"


OUTCOME_RU = {
    VerifyOutcome.confirmed: "подтверждено",
    VerifyOutcome.refuted: "опровергнуто",
    VerifyOutcome.inconclusive: "документ не даёт ответа",
    VerifyOutcome.refutation_rejected: "опровержение не принято",
    VerifyOutcome.missing: "ответа нет",
    VerifyOutcome.failed: "проверка не выполнена",
}


def _verification_lines(f: Finding, by_id: dict[str, Block]) -> list[str]:
    v = f.verification
    if v is None:
        if _pending(f):
            return ["  - Проверка контрпримером: ещё не выполнялась (" + "; ".join(f.verify_reasons) + ")."]
        return []
    line = f"  - Проверка контрпримером ({'; '.join(f.verify_reasons)}): **{OUTCOME_RU[v.outcome]}**"
    if v.reason:
        line += f" — {esc(v.reason)}"
    lines = [line.rstrip(".") + "."]
    if v.passage is not None and v.outcome in (VerifyOutcome.refuted, VerifyOutcome.inconclusive):
        lines.append(f"  - Контрпример: «{cell(clip(v.passage.text, 400))}» — {place(by_id[v.passage.block_id])}.")
    if v.outcome == VerifyOutcome.inconclusive and f.origin != FindingOrigin.set_trace:
        lines.append("  - Нужен ответ владельца требований; до ответа находка остаётся открытой.")
    elif v.outcome == VerifyOutcome.inconclusive:
        lines.append("  - Находка о структуре документа: вопрос по ней не задаётся, она остаётся открытой.")
    return lines


def _evidence_lines(f: Finding, by_id: dict[str, Block]) -> list[str]:
    if len(f.evidence) == 1:
        ev = f.evidence[0]
        return [f"  - Цитата: «{cell(clip(ev.text, 400))}» — {place(by_id[ev.block_id])}."]
    names = ("Сторона А", "Сторона Б") if f.claims_contradiction and len(f.evidence) == 2 else None
    out = []
    for n, ev in enumerate(f.evidence, 1):
        label = names[n - 1] if names else f"Цитата {n}"
        out.append(f"  - {label}: «{cell(clip(ev.text, 400))}» — {place(by_id[ev.block_id])}.")
    return out


def _finding_lines(f: Finding, by_id: dict[str, Block]) -> list[str]:
    lines = [
        f"- **{f.id} · {SEVERITY_RU[f.severity]} · {criteria().name(f.criterion_id)}** ({DEFECT_RU[f.defect_type]}) — "
        f"{status_short(f)}.",
        *_evidence_lines(f, by_id),
        f"  - Что не так: {esc(f.explanation)}",
        f"  - Последствие: {esc(f.consequence)}",
    ]
    if f.suggested_rewrite:
        lines.append(f"  - Как исправить: {esc(f.suggested_rewrite)}")
    lines += _verification_lines(f, by_id)
    return lines


def _refuted_line(f: Finding) -> str:
    why = f" — {esc(f.status_reason)}" if f.status_reason else ""
    return f"- ~~{f.id}~~ · {criteria().name(f.criterion_id)}: {esc(clip(f.explanation, 200))}{why}"


def _per_requirement(doc: SourceDocument, sl: SliceResult, rv: ReviewResult) -> list[str]:
    by_id = {b.id: b for b in doc.blocks}
    findings = {f.id: f for f in rv.findings}
    reviews = {r.requirement_id: r for r in rv.reviews}
    rejected: dict[str, list] = {}
    for r in rv.rejected:
        rejected.setdefault(r.requirement_id, []).append(r)
    out = [
        "Каждое требование проверено по критериям ISO/IEC/IEEE 29148:2018 §5.2.5, которые можно оценить по тексту: "
        + ", ".join(c.name for c in criteria().assessable) + ". "
        "Критерии " + ", ".join(f"«{c.name}»" for c in criteria().needs_context)
        + " по одному документу не оцениваются: для них нужны цели бизнеса, ограничения проекта и шаблон организации; "
        "конкретные недостающие факты указаны у требований в строке «Не удалось оценить».",
        "",
        "Серьёзность определяет код по фактам о последствиях дефекта, а не модель. Каждая цитата сверена с текстом "
        "документа дословно.",
        "",
    ]
    for req in sl.requirements:
        review = reviews.get(req.id)
        head = f"### {req.id}"
        if req.source_id:
            head += f" · {req.source_id}"
        head += f" · {KIND_RU[req.kind]}"
        out += [esc(head), "", f"«{esc(clip(req.spans[0].text, 600))}» — {esc(place(by_id[req.spans[0].block_id]))}.", ""]
        if review is None or not review.checked:
            out += ["**Не проверено**: модель не вернула результат по этому требованию.", ""]
            continue
        all_mine = [findings[i] for i in review.finding_ids]
        mine = sorted((f for f in all_mine if f.status in OPEN), key=lambda f: (SEVERITY_ORDER[f.severity], f.id))
        refuted = [f for f in all_mine if f.status == FindingStatus.refuted]
        if mine:
            counts = Counter(f.severity for f in mine)
            parts = [f"{SEVERITY_RU[s].lower()}: {counts[s]}" for s in Severity if counts.get(s)]
            out += [f"Нарушений: {len(mine)} ({', '.join(parts)}).", ""]
            for f in mine:
                out += _finding_lines(f, by_id)
            out.append("")
        else:
            out += ["Нарушений не найдено по оцениваемым критериям.", ""]
        if refuted:
            out += [f"Опровергнуто проверкой контрпримером: {len(refuted)}.", ""] + [_refuted_line(f) for f in refuted] + [""]
        dropped = rejected.get(req.id, [])
        if dropped:
            out += [f"Отклонено находок без подтверждения в тексте: {len(dropped)} — "
                    + "; ".join(f"{criteria().name(r.criterion_id)}: «{esc(clip(r.quote, 120))}» ({r.reason})" for r in dropped), ""]
        judged_not = [r for r in review.criterion_results if r.status == CriterionStatus.not_assessable and r.missing_fact]
        if judged_not:
            out += ["Не удалось оценить: " + "; ".join(
                f"{criteria().name(r.criterion_id)} — {esc(r.missing_fact)}" for r in judged_not), ""]
        if review.test_sketch:
            out += [f"Как проверить: {esc(review.test_sketch)}", ""]
        elif review.no_test_reason:
            out += [f"Тест написать нельзя: {esc(review.no_test_reason)}", ""]
    return out


LINK_SHORT = {
    TraceLinkStatus.linked: "есть",
    TraceLinkStatus.unconfirmed: "не подтверждена цитатой",
    TraceLinkStatus.missing: "**нет**",
    TraceLinkStatus.not_applicable: "не нужна",
    TraceLinkStatus.unchecked: "не проверено",
}
CRIT_STATUS_RU = {
    CriterionStatus.violated: "нарушен",
    CriterionStatus.no_violation_found: "нарушений не найдено",
    CriterionStatus.not_assessable: "не оценивается по документу",
    CriterionStatus.not_applicable: "не применим",
    CriterionStatus.unchecked: "**не проверен**",
}


def _sentence(text: str | None) -> str:
    return esc((text or "").strip().rstrip("."))


def _req_refs(f: Finding) -> str:
    ids = f.requirement_ids
    if not ids:
        return "вне выделенных требований"
    return ", ".join(ids[:6]) + (f" и ещё {len(ids) - 6}" if len(ids) > 6 else "")


def _set_finding_lines(f: Finding, by_id: dict[str, Block]) -> list[str]:
    lines = [f"- **{f.id} · {SEVERITY_RU[f.severity]} · {criteria().name(f.criterion_id)}** — {status_short(f)}. "
             f"Требования: {_req_refs(f)}."]
    if f.entity:
        lines.append(f"  - Общая сущность: {_sentence(f.entity)}; общие условия: {_sentence(f.conditions)}.")
    if f.origin == FindingOrigin.set_trace:
        lines.append(f"  - {esc(f.explanation)}")
    else:
        lines += _evidence_lines(f, by_id)
        lines.append(f"  - Что не так: {esc(f.explanation)}")
    if f.missing and f.origin != FindingOrigin.set_trace:
        lines.append(f"  - Чего нет в документе: {_sentence(f.missing)}. Где искали: {_sentence(f.searched_scope)}.")
    lines.append(f"  - Последствие: {esc(f.consequence)}")
    if f.suggested_rewrite:
        lines.append(f"  - Как исправить: {esc(f.suggested_rewrite)}")
    lines += _verification_lines(f, by_id)
    return lines


def _set_review(doc: SourceDocument, sl: SliceResult, sr: SetReviewResult) -> list[str]:
    by_id = {b.id: b for b in doc.blocks}
    names = ", ".join(c.name for c in criteria().set_assessable)
    out = [
        f"Набор проверен целиком по ISO/IEC/IEEE 29148:2018 §5.2.6 и IEEE 830-1998 §4.3: {names}. "
        "Противоречие принимается, только если обе его стороны подтверждены точными цитатами и названы общая "
        "сущность и условия. Невыполненное обязательство — только с цитатой, которая его создаёт, и с указанием, "
        "где искали недостающее.",
        "",
    ]
    if sr.scopes_unchecked:
        out += ["**Не проверено:** " + "; ".join(esc(s) for s in sr.scopes_unchecked) + ".", ""]

    out += ["| Критерий | Результат | Находки |", "| :--- | :--- | :--- |"]
    for r in sr.criterion_results:
        res = CRIT_STATUS_RU[r.status] + (f" — {r.missing_fact}" if r.missing_fact else "")
        out.append(f"| {criteria().name(r.criterion_id)} | {cell(res)} | {', '.join(r.finding_ids) or '—'} |")
    out.append("")

    groups = [
        ("Противоречия", FindingOrigin.set_conflict),
        ("Невыполненные обязательства", FindingOrigin.set_gap),
        ("Прочие замечания к набору", FindingOrigin.set_issue),
        ("Разрывы трассировки", FindingOrigin.set_trace),
    ]
    for title, origin in groups:
        mine = [f for f in sr.findings if f.origin == origin]
        live = [f for f in mine if f.status in OPEN]
        refuted = [f for f in mine if f.status == FindingStatus.refuted]
        out += [f"### {title}", ""]
        if not live:
            out += ["Не найдено." if origin != FindingOrigin.set_trace else "Разрывов не найдено.", ""]
        for f in live:
            out += _set_finding_lines(f, by_id)
        if live:
            out.append("")
        if refuted:
            out += [f"Опровергнуто проверкой контрпримером: {len(refuted)}.", ""] + [_refuted_line(f) for f in refuted] + [""]

    if sr.trace:
        out += [
            "<details><summary>Трассировка по требованиям: цель → требование → данные или интерфейс → "
            "критерий приёмки</summary>",
            "",
            "| Требование | Цель | Данные или интерфейс | Критерий приёмки |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for row in sr.trace:
            cells = []
            for kind in TraceLinkKind:
                link = next((l for l in row.links if l.kind == kind), None)
                if link is None:
                    cells.append("не проверено")
                    continue
                text = LINK_SHORT[link.status]
                if link.evidence is not None:
                    text += f" ({place(by_id[link.evidence.block_id])})"
                cells.append(cell(text))
            out.append(f"| {row.requirement_id} | " + " | ".join(cells) + " |")
        out += ["", "</details>", ""]

    if sr.comparisons_attempted:
        out += [f"<details><summary>Что сравнивалось ({len(sr.comparisons_attempted)})</summary>", ""]
        for c in sr.comparisons_attempted:
            ids = ", ".join(c.requirement_ids) or "—"
            out.append(f"- {esc(c.topic)} ({ids})")
        out += ["", "</details>", ""]
    if sr.rejected:
        out += [f"**Отклонено находок уровня набора без подтверждения в тексте: {len(sr.rejected)}.**", ""]
        for r in sr.rejected[:20]:
            quotes = " / ".join(f"«{esc(clip(q, 120))}»" for q in r.quotes)
            out.append(f"- {criteria().name(r.criterion_id)}: {quotes} — {esc(r.reason)}")
        out.append("")
    return out


def _counts_text(c) -> str:
    return f"критичных {c.critical}, существенных {c.major}, незначительных {c.minor}"


CRITICAL_GROUPS = (
    (DefectClass.contradictory, "Противоречивые формулировки"),
    (DefectClass.unverifiable, "Непроверяемые формулировки"),
    (DefectClass.incomplete, "Неполные формулировки"),
)


def _klass(f: Finding) -> DefectClass:
    return defect_class(f.criterion_id, f.defect_type, f.origin, f.impact)


def _summary(doc: SourceDocument, sl: SliceResult | None, rv: ReviewResult | None,
             sr: SetReviewResult | None = None, vr: VerifyResult | None = None) -> list[str]:
    kinds = Counter(b.kind for b in doc.blocks)
    tables = len({b.table_id for b in doc.blocks if b.table_id})
    findings = (rv.findings if rv else []) + (sr.findings if sr else [])
    live = [f for f in findings if f.status in OPEN]
    out = ["| Показатель | Значение |", "| :--- | :--- |"]
    out.append(f"| Требований выделено | {len(sl.requirements) if sl is not None else 'этап не выполнялся'} |")
    if rv is not None:
        checked = sum(1 for r in rv.reviews if r.checked)
        sev = Counter(f.severity for f in live)
        with_defects = len({i for f in live if f.scope == "requirement" for i in f.requirement_ids})
        out += [
            f"| Требований проверено | {checked} из {len(rv.reviews)} |",
            f"| Требований с нарушениями | {with_defects} |",
            f"| Нарушений (открытых) | {len(live)} (критичных {sev[Severity.critical]}, "
            f"существенных {sev[Severity.major]}, незначительных {sev[Severity.minor]}) |",
            f"| — по отдельным требованиям | {sum(1 for f in live if f.scope == 'requirement')} |",
            f"| — по набору целиком | {sum(1 for f in live if f.scope == 'set')} |",
            f"| Отклонено находок без подтверждения в тексте | {rv.rejected_findings + (len(sr.rejected) if sr else 0)} |",
        ]
    else:
        out.append("| Нарушений найдено | этап не выполнялся |")
    if vr is not None and vr.selected:
        oc = vr.outcomes
        out += [
            f"| Проверено поиском контрпримера | {len(vr.selected)}: подтверждено {oc.get('confirmed', 0)}, "
            f"опровергнуто {oc.get('refuted', 0)}, без ответа в документе {oc.get('inconclusive', 0)}, "
            f"опровержение не принято {oc.get('refutation_rejected', 0)}, не проверено "
            f"{oc.get('missing', 0) + oc.get('failed', 0)} |",
            f"| Серьёзность до проверки | {_counts_text(vr.before)} |",
            f"| Серьёзность после проверки | {_counts_text(vr.after)} |",
        ]
    out.append(f"| Блоков текста прочитано | {len(doc.blocks)} |")
    for kind in BlockKind:
        if kinds.get(kind):
            out.append(f"| — {KIND_NAMES[kind]} | {kinds[kind]} |")
    out.append(f"| Таблиц | {tables} |")
    if doc.pages:
        out.append(f"| Страниц | {len(doc.pages)} |")
    out.append("")
    if rv is None:
        out += ["**Критичные дефекты.** Не определялись: проверка требований не выполнялась.", ""]
    else:
        critical = sorted((f for f in live if f.severity == Severity.critical),
                          key=lambda f: (f.status != FindingStatus.confirmed, f.scope != "set", f.id))
        if critical:
            out += [f"**Критичные дефекты** (непроверяемые, противоречивые, неполные формулировки): "
                    f"{n_findings(len(critical))} {in_places(places(critical))} документа. Критичным код считает противоречие, "
                    "подтверждённое цитатами с обеих сторон, и непроверяемую или неполную формулировку, по которой "
                    "до исправления нельзя написать тест «прошёл / не прошёл». Одна строка — одно место документа; одно место "
                    "может относиться к двум классам.", ""]
            for klass, title in CRITICAL_GROUPS:
                group = [f for f in critical if _klass(f) == klass]
                if not group:
                    continue
                out += [f"*{title}* — {n_findings(len(group))} {in_places(places(group))}:", ""]
                for same in place_groups(group):
                    f = same[0]
                    where = _req_refs(f) if f.requirement_ids else "набор"
                    also = f" Также об этом месте: {', '.join(o.id for o in same[1:])}." if len(same) > 1 else ""
                    out.append(f"- {f.id} ({where}, {criteria().name(f.criterion_id)}): {esc(f.explanation)} — "
                               f"_{status_short(f)}_.{also}")
                out.append("")
        else:
            out += ["**Критичных дефектов не найдено.**", ""]
    if doc.unreadable_pages:
        out += [f"**Нечитаемые страницы:** {', '.join(map(str, doc.unreadable_pages))}.", ""]
    if doc.extraction_issues:
        out += ["**Замечания при извлечении текста.**", ""]
        for issue in doc.extraction_issues:
            where = f"стр. {issue.page}: " if issue.page else ""
            out.append(f"- {ISSUE_NAMES[issue.kind]} — {where}{issue.message}")
        out.append("")
    return out


QUESTIONS_HEADING = "Вопросы для уточнения"
PRIORITY_RU = {QuestionPriority.high: "высокий приоритет", QuestionPriority.medium: "средний приоритет",
               QuestionPriority.low: "низкий приоритет"}
NO_ROLE = "Адресат не из списка ролей"


def _questions(doc: SourceDocument, qr: QuestionsResult) -> list[str]:
    by_id = {b.id: b for b in doc.blocks}
    qs = qr.questions
    counts = Counter(q.priority for q in qs)
    if not qs:
        out = ["Вопросов нет: проверка не нашла фактов, которые нужно уточнять у владельцев документа."
               if not (qr.candidates or qr.seeds) else "Вопросов нет: ни один кандидат не прошёл проверку.", ""]
    elif qr.merge_call:
        out = [
            f"Вопросов: **{len(qs)}** (высокий приоритет {counts[QuestionPriority.high]}, средний "
            f"{counts[QuestionPriority.medium]}, низкий {counts[QuestionPriority.low]}). Источники: {qr.candidates} "
            f"вопросов из проверки требований и {qr.seeds} находок, по которым нужно решение владельцев документа; "
            "повторяющиеся вопросы объединены отдельным обращением к модели.",
            "",
        ]
    else:
        out = [
            f"Вопросов: **{len(qs)}** (высокий приоритет {counts[QuestionPriority.high]}, средний "
            f"{counts[QuestionPriority.medium]}, низкий {counts[QuestionPriority.low]}). Вопросы даны так, как их "
            f"предложила проверка требований ({qr.candidates}), без объединения, поэтому возможны близкие повторы. "
            f"Находки, по которым нужно решение ({qr.seeds}), в вопросы не превращались: они остаются в разделах 3 и 4.",
            "",
        ]
    if qs:
        out += [
            "Каждый вопрос опирается на точный фрагмент документа, адресован конкретной роли и даёт не меньше двух "
            "вариантов ответа, ведущих к разным результатам приёмочного теста. Ответа по умолчанию агент не "
            "предлагает: пока вопрос открыт, связанные требования и находки остаются открытыми. Приоритет определяет "
            "код: высокий — вопрос связан с критичным дефектом или без ответа нельзя написать приёмочный тест на "
            "деньги или доступ.",
            "",
        ]
    roles: dict[str, list] = {}
    for q in qs:
        roles.setdefault(q.addressee_role or NO_ROLE, []).append(q)
    for role, items in roles.items():
        out += [f"### {esc(role)}", ""]
        for q in items:
            refs = ", ".join(q.requirement_ids[:6]) + ("…" if len(q.requirement_ids) > 6 else "")
            if q.set_scope and not refs:
                refs = "набор целиком"
            links = f"; находки {', '.join(q.finding_ids)}" if q.finding_ids else ""
            out.append(f"- **{q.id} · {PRIORITY_RU[q.priority]}.** {esc(q.text)}")
            for sp in q.evidence[:3]:
                out.append(f"  - Фрагмент: «{cell(clip(sp.text, 300))}» — {place(by_id[sp.block_id])}.")
            out.append(f"  - К чему относится: {refs or '—'}{links}.")
            out.append("  - Варианты ответа:")
            for n, o in enumerate(q.options, 1):
                out.append(f"    {n}. {esc(o.answer)} → {esc(o.outcome)}")
            if q.why_it_matters:
                out.append(f"  - Почему важно: {esc(q.why_it_matters)}")
            if q.unblocks:
                out.append(f"  - Что разблокирует ответ: {esc(q.unblocks)}")
        out.append("")
    if qr.not_formed:
        out += [f"**Не сформулированы вопросы** по источникам, которые требуют решения: {', '.join(qr.not_formed)}. "
                "Они остаются открытыми в разделах 3 и 4.", ""]
    if qr.dropped or qr.candidates_without_evidence:
        total = len(qr.dropped) + qr.candidates_without_evidence
        out += [f"<details><summary>Отброшено вопросов: {total}</summary>", ""]
        if qr.candidates_without_evidence:
            out.append(f"- Без подтверждённого фрагмента документа: {qr.candidates_without_evidence}.")
        for d in qr.dropped:
            out.append(f"- {esc(clip(d.text, 200))} ({', '.join(d.sources) or 'без источника'}) — {esc(d.reason)}")
        out += ["", "</details>", ""]
    return out


def render_review(doc: SourceDocument, passport: RunPassport, verdict: Verdict, sl: SliceResult | None = None,
                  rv: ReviewResult | None = None, sr: SetReviewResult | None = None,
                  vr: VerifyResult | None = None, qr: QuestionsResult | None = None) -> str:
    out = ["# Отчёт о проверке требований", ""]
    out += [f"## 1. {HEADINGS[0]}", "", *_passport(passport), ""]
    out += [f"## 2. {HEADINGS[1]}", ""]
    out += _slicing(doc, sl) if sl is not None else [NOT_RUN, ""]
    out += [f"## 3. {HEADINGS[2]}", ""]
    out += _per_requirement(doc, sl, rv) if sl is not None and rv is not None else [NOT_RUN, ""]
    out += [f"## 4. {HEADINGS[3]}", ""]
    out += _set_review(doc, sl, sr) if sl is not None and sr is not None else [NOT_RUN, ""]
    out += [f"## 5. {HEADINGS[4]}", ""]
    out += _summary(doc, sl, rv, sr, vr)
    out += [f"## 6. {HEADINGS[5]}", "", f"**{verdict.decision.value}.**", ""]
    out += [f"- {esc(r)}" for r in verdict.reasons]
    out.append("")
    if verdict.fix_first:
        out += ["**Что исправить в первую очередь.**", ""] + [f"{i}. {esc(x)}" for i, x in enumerate(verdict.fix_first, 1)]
        out.append("")
    if qr is not None and qr.questions:
        high = sum(1 for q in qr.questions if q.priority == QuestionPriority.high)
        out += [f"**Что уточнить у владельцев документа:** {len(qr.questions)} вопросов, из них высокого приоритета "
                f"{high} — раздел 7.", ""]
    out += [f"## 7. {QUESTIONS_HEADING}", ""]
    out += _questions(doc, qr) if qr is not None else [NOT_RUN, ""]
    return "\n".join(out)
