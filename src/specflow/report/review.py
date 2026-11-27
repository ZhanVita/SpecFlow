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
    FindingStatus,
    ReviewResult,
    Severity,
    RequirementKind,
    RequirementOrigin,
    RunPassport,
    SliceResult,
    SourceDocument,
    Verdict,
)
from specflow.report.render import FORMAT_NAMES, ISSUE_NAMES, KIND_NAMES, _when, cell, esc

HEADINGS = (
    "Паспорт прогона",
    "Как агент нарезал требования",
    "Проверка каждого требования",
    "Проверка всего набора требований",
    "Сводка",
    "Итог",
)

NOT_RUN = "_Этап не выполнялся: в этой версии агента он ещё не подключён._"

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


def _passport(p: RunPassport) -> list[str]:
    started = datetime.fromisoformat(p.started_at)
    if p.served_by:
        served = "; ".join(f"{s.stage}: {', '.join(s.models)}" for s in p.served_by)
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


def _finding_lines(f: Finding, by_id: dict[str, Block]) -> list[str]:
    ev = f.evidence[0]
    status = ""
    if _pending(f):
        status = " _Ещё не проверен поиском контрпримера: " + "; ".join(f.verify_reasons) + "._"
    lines = [
        f"- **{f.id} · {SEVERITY_RU[f.severity]} · {criteria().name(f.criterion_id)}** ({DEFECT_RU[f.defect_type]}).{status}",
        f"  - Цитата: «{cell(clip(ev.text, 400))}» — {place(by_id[ev.block_id])}.",
        f"  - Что не так: {esc(f.explanation)}",
        f"  - Последствие: {esc(f.consequence)}",
    ]
    if f.suggested_rewrite:
        lines.append(f"  - Как исправить: {esc(f.suggested_rewrite)}")
    return lines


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
        mine = sorted((findings[i] for i in review.finding_ids), key=lambda f: (SEVERITY_ORDER[f.severity], f.id))
        if mine:
            counts = Counter(f.severity for f in mine)
            parts = [f"{SEVERITY_RU[s].lower()}: {counts[s]}" for s in Severity if counts.get(s)]
            out += [f"Нарушений: {len(mine)} ({', '.join(parts)}).", ""]
            for f in mine:
                out += _finding_lines(f, by_id)
            out.append("")
        else:
            out += ["Нарушений не найдено по оцениваемым критериям.", ""]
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


def _summary(doc: SourceDocument, sl: SliceResult | None, rv: ReviewResult | None) -> list[str]:
    kinds = Counter(b.kind for b in doc.blocks)
    tables = len({b.table_id for b in doc.blocks if b.table_id})
    out = ["| Показатель | Значение |", "| :--- | :--- |"]
    out.append(f"| Требований выделено | {len(sl.requirements) if sl is not None else 'этап не выполнялся'} |")
    if rv is not None:
        checked = sum(1 for r in rv.reviews if r.checked)
        sev = Counter(f.severity for f in rv.findings)
        with_defects = len({f.requirement_ids[0] for f in rv.findings})
        out += [
            f"| Требований проверено | {checked} из {len(rv.reviews)} |",
            f"| Требований с нарушениями | {with_defects} |",
            f"| Нарушений найдено | {len(rv.findings)} (критичных {sev[Severity.critical]}, "
            f"существенных {sev[Severity.major]}, незначительных {sev[Severity.minor]}) |",
            f"| Отклонено находок без подтверждения в тексте | {rv.rejected_findings} |",
        ]
    else:
        out.append("| Нарушений найдено | этап не выполнялся |")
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
        critical = [f for f in rv.findings if f.severity == Severity.critical]
        if critical:
            out += ["**Критичные дефекты** (непроверяемые, противоречивые, неполные формулировки):", ""]
            for f in critical:
                pending = " — ещё не проверен поиском контрпримера" if _pending(f) else ""
                out.append(
                    f"- {f.id} ({', '.join(f.requirement_ids)}, {criteria().name(f.criterion_id)}): {esc(f.explanation)}{pending}"
                )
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


def render_review(doc: SourceDocument, passport: RunPassport, verdict: Verdict, sl: SliceResult | None = None,
                  rv: ReviewResult | None = None) -> str:
    out = ["# Отчёт о проверке требований", ""]
    out += [f"## 1. {HEADINGS[0]}", "", *_passport(passport), ""]
    out += [f"## 2. {HEADINGS[1]}", ""]
    out += _slicing(doc, sl) if sl is not None else [NOT_RUN, ""]
    out += [f"## 3. {HEADINGS[2]}", ""]
    out += _per_requirement(doc, sl, rv) if sl is not None and rv is not None else [NOT_RUN, ""]
    out += [f"## 4. {HEADINGS[3]}", "", NOT_RUN, ""]
    out += [f"## 5. {HEADINGS[4]}", ""]
    out += _summary(doc, sl, rv)
    out += [f"## 6. {HEADINGS[5]}", "", f"**{verdict.decision.value}.**", ""]
    out += [f"- {esc(r)}" for r in verdict.reasons]
    out.append("")
    if verdict.fix_first:
        out += ["**Что исправить в первую очередь.**", ""] + [f"{i}. {esc(x)}" for i, x in enumerate(verdict.fix_first, 1)]
        out.append("")
    return "\n".join(out)
