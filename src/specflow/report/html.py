"""The visual report: one self-contained HTML page beside the Markdown report.

Deterministic. It lays out the same data the Markdown report is built from,
in code, with no model call: the same run always gives the same page. It
shows the main points only — the verdict, what to fix first, the critical
places, the set, the requirements at a glance and the key questions — each
with the quoted source and its place in the document. The full detail stays
in the Markdown report.

No script, no external resource: the page opens offline, prints to PDF, and
follows the reader's light or dark preference. Every piece of document or
model text is escaped.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from html import escape

from specflow.criteria import criteria
from specflow.models import (
    Block,
    CriterionStatus,
    Finding,
    FindingOrigin,
    FindingStatus,
    QuestionPriority,
    QuestionsResult,
    ReviewResult,
    RunPassport,
    SetReviewResult,
    Severity,
    SliceResult,
    SourceDocument,
    Span,
    Verdict,
    VerdictDecision,
    VerifyResult,
)
from specflow.report.render import FORMAT_NAMES, _when
from specflow.report.review import (
    CRIT_STATUS_RU,
    CRITICAL_GROUPS,
    KIND_RU,
    SEVERITY_ORDER,
    SEVERITY_RU,
    STAGE_RU,
    _klass,
    clip,
    place,
    status_short,
)
from specflow.stages.verdict import OPEN, fix_first_findings, in_places, n_findings, place_groups, places

MAX_QUESTIONS = 8
VERDICT_TONE = {
    VerdictDecision.blocked: "blocked",
    VerdictDecision.insufficient: "insufficient",
    VerdictDecision.with_reservations: "reservations",
    VerdictDecision.ready: "ready",
}
SEVERITY_TONE = {Severity.critical: "critical", Severity.major: "major", Severity.minor: "minor"}
CRIT_TONE = {
    CriterionStatus.violated: "bad",
    CriterionStatus.no_violation_found: "good",
    CriterionStatus.not_assessable: "muted",
    CriterionStatus.not_applicable: "muted",
    CriterionStatus.unchecked: "warn",
}


def e(text: object) -> str:
    return escape(str(text), quote=True)


# --- pieces --------------------------------------------------------------------------------

def _source(span: Span, by_id: dict[str, Block], label: str | None = None) -> str:
    head = f'<span class="src-label">{e(label)}</span>' if label else ""
    return (f'<figure class="src">{head}<blockquote>{e(clip(span.text, 260))}</blockquote>'
            f'<figcaption>{e(place(by_id[span.block_id]))}</figcaption></figure>')


def _sources(f: Finding, by_id: dict[str, Block], limit: int = 2) -> str:
    if f.origin == FindingOrigin.set_trace:
        return ""
    two = f.claims_contradiction and len(f.evidence) >= 2
    out = []
    for n, span in enumerate(f.evidence[:limit]):
        label = ("Сторона А", "Сторона Б")[n] if two and n < 2 else None
        out.append(_source(span, by_id, label))
    return "".join(out)


def _pill(text: str, tone: str) -> str:
    return f'<span class="pill pill-{tone}">{e(text)}</span>'


def _refs(f: Finding) -> str:
    ids = f.requirement_ids
    if not ids:
        return "набор целиком"
    return ", ".join(ids[:4]) + (f" и ещё {len(ids) - 4}" if len(ids) > 4 else "")


def _finding_card(f: Finding, by_id: dict[str, Block], *, also: list[Finding] | None = None) -> str:
    meta = f'{e(f.id)} · {e(criteria().name(f.criterion_id))} · {e(_refs(f))}'
    extra = f'<p class="also">Также об этом месте: {e(", ".join(o.id for o in also))}</p>' if also else ""
    return (
        f'<article class="card">'
        f'<div class="card-head">{_pill(SEVERITY_RU[f.severity], SEVERITY_TONE[f.severity])}'
        f'<span class="meta">{meta}</span><span class="state">{e(status_short(f))}</span></div>'
        f'<p class="claim">{e(clip(f.explanation, 240))}</p>'
        f'{_sources(f, by_id)}{extra}'
        f'</article>'
    )


def _stat(value: object, label: str, sub: str = "") -> str:
    sub_html = f'<span class="stat-sub">{e(sub)}</span>' if sub else ""
    return f'<div class="stat"><span class="stat-value">{e(value)}</span><span class="stat-label">{e(label)}</span>{sub_html}</div>'


# --- sections ---------------------------------------------------------------------------------

def _hero(verdict: Verdict, sl: SliceResult | None, live: list[Finding], qr: QuestionsResult | None) -> str:
    critical = [f for f in live if f.severity == Severity.critical]
    sev = Counter(f.severity for f in live)
    high = sum(1 for q in qr.questions if q.priority == QuestionPriority.high) if qr else 0
    reasons = "".join(f"<li>{e(r)}</li>" for r in verdict.reasons[:3])
    stats = "".join([
        _stat(len(sl.requirements) if sl else "—", "требований"),
        _stat(len(live), "нарушений", f"существенных {sev[Severity.major]}, незначительных {sev[Severity.minor]}"),
        _stat(len(critical), "критичных", in_places(places(critical)) if critical else ""),
        _stat(len(qr.questions) if qr else 0, "вопросов", f"высокого приоритета {high}" if qr else ""),
    ])
    return (
        f'<section class="hero tone-{VERDICT_TONE[verdict.decision]}" aria-labelledby="verdict">'
        f'<p class="eyebrow">Итог проверки</p>'
        f'<h1 id="verdict">{e(verdict.decision.value)}</h1>'
        f'<ul class="reasons">{reasons}</ul>'
        f'<div class="stats">{stats}</div>'
        f'</section>'
    )


def _fix_first(live: list[Finding], by_id: dict[str, Block]) -> str:
    chosen = fix_first_findings(live)
    if not chosen:
        return ""
    items = "".join(f'<li>{_finding_card(f, by_id)}</li>' for f in chosen)
    return (f'<section id="fix" aria-labelledby="fix-h"><h2 id="fix-h">Что исправить в первую очередь</h2>'
            f'<p class="lead">По одному месту документа на пункт, сначала самое серьёзное и подтверждённое.</p>'
            f'<ol class="cards">{items}</ol></section>')


def _critical(live: list[Finding], by_id: dict[str, Block]) -> str:
    critical = sorted((f for f in live if f.severity == Severity.critical),
                      key=lambda f: (f.status != FindingStatus.confirmed, f.scope != "set", f.id))
    if not critical:
        return ('<section id="critical" aria-labelledby="crit-h"><h2 id="crit-h">Критичные дефекты</h2>'
                '<p class="lead">Критичных дефектов не найдено.</p></section>')
    groups = []
    for klass, title in CRITICAL_GROUPS:
        group = [f for f in critical if _klass(f) == klass]
        if not group:
            continue
        cards = "".join(_finding_card(g[0], by_id, also=g[1:]) for g in place_groups(group))
        groups.append(f'<div class="group"><h3>{e(title)} <span class="count">{e(n_findings(len(group)))} '
                      f'{e(in_places(places(group)))}</span></h3>{cards}</div>')
    return (f'<section id="critical" aria-labelledby="crit-h"><h2 id="crit-h">Критичные дефекты</h2>'
            f'<p class="lead">Непроверяемые, противоречивые и неполные формулировки: {e(n_findings(len(critical)))} '
            f'{e(in_places(places(critical)))} документа. Одна карточка — одно место.</p>{"".join(groups)}</section>')


def _set(sr: SetReviewResult | None, by_id: dict[str, Block]) -> str:
    if sr is None:
        return ""
    tiles = []
    for r in sr.criterion_results:
        tone = CRIT_TONE[r.status]
        ids = f'<span class="tile-ids">{e(", ".join(r.finding_ids))}</span>' if r.finding_ids else ""
        tiles.append(f'<div class="tile tile-{tone}"><span class="tile-name">{e(criteria().name(r.criterion_id))}</span>'
                     f'<span class="tile-status">{e(CRIT_STATUS_RU[r.status].strip("*"))}</span>{ids}</div>')
    # critical ones are already on the page, under "Критичные дефекты"
    live = [f for f in sr.findings if f.status in OPEN and f.severity != Severity.critical]
    conflicts = [f for f in live if f.origin == FindingOrigin.set_conflict]
    gaps = [f for f in live if f.origin == FindingOrigin.set_gap]
    body = []
    if conflicts:
        body.append('<h3>Противоречия</h3>' + "".join(_conflict(f, by_id) for f in conflicts))
    if gaps:
        body.append('<h3>Невыполненные обязательства</h3>' + "".join(_gap(f, by_id) for f in gaps))
    unchecked = (f'<p class="warn-note">Не проверено: {e("; ".join(sr.scopes_unchecked))}</p>'
                 if sr.scopes_unchecked else "")
    return (f'<section id="set" aria-labelledby="set-h"><h2 id="set-h">Набор требований целиком</h2>'
            f'<p class="lead">ISO/IEC/IEEE 29148 §5.2.6 и IEEE 830 §4.3. Противоречие принято, только если обе стороны '
            f'подтверждены цитатами. Критичные противоречия и пропуски — в разделе выше; здесь остальные.</p>{unchecked}<div class="tiles">{"".join(tiles)}</div>{"".join(body)}</section>')


def _conflict(f: Finding, by_id: dict[str, Block]) -> str:
    topic = (f'<p class="topic"><b>{e(f.entity or "")}</b>'
             + (f' — {e(f.conditions)}' if f.conditions else "") + '</p>') if f.entity else ""
    return (f'<article class="card"><div class="card-head">{_pill(SEVERITY_RU[f.severity], SEVERITY_TONE[f.severity])}'
            f'<span class="meta">{e(f.id)} · {e(_refs(f))}</span><span class="state">{e(status_short(f))}</span></div>'
            f'{topic}<div class="pair">{_sources(f, by_id)}</div></article>')


def _gap(f: Finding, by_id: dict[str, Block]) -> str:
    missing = f'<p class="topic">Нет в документе: <b>{e(clip(f.missing or "", 160))}</b></p>' if f.missing else ""
    return (f'<article class="card"><div class="card-head">{_pill(SEVERITY_RU[f.severity], SEVERITY_TONE[f.severity])}'
            f'<span class="meta">{e(f.id)} · {e(_refs(f))}</span><span class="state">{e(status_short(f))}</span></div>'
            f'{missing}{_sources(f, by_id, limit=1)}</article>')


def _requirements(sl: SliceResult | None, rv: ReviewResult | None, live: list[Finding]) -> str:
    if sl is None or not sl.requirements:
        return ""
    per: dict[str, Counter] = {}
    for f in live:
        if f.scope != "requirement":
            continue
        for rid in f.requirement_ids:
            per.setdefault(rid, Counter())[f.severity] += 1
    checked = {r.requirement_id: r.checked for r in rv.reviews} if rv else {}
    rows = []
    for r in sl.requirements:
        c = per.get(r.id, Counter())
        dots = "".join(f'<span class="dot dot-{SEVERITY_TONE[s]}" title="{e(SEVERITY_RU[s])}: {c[s]}">{c[s]}</span>'
                       for s in sorted(c, key=SEVERITY_ORDER.get))
        if not checked.get(r.id, True):
            dots = '<span class="dot dot-warn">не проверено</span>'
        rows.append(f'<tr><th scope="row">{e(r.id)}</th><td>{e(r.source_id or "—")}</td><td>{e(KIND_RU[r.kind])}</td>'
                    f'<td>{e(r.summary)}</td><td class="dots">{dots or "—"}</td></tr>')
    with_defects = sum(1 for r in sl.requirements if per.get(r.id))
    return (f'<section id="reqs" aria-labelledby="reqs-h"><h2 id="reqs-h">Требования</h2>'
            f'<p class="lead">{e(len(sl.requirements))} требований, у {e(with_defects)} есть нарушения. '
            f'Идентификатор в отчёте присвоен агентом по порядку текста.</p>'
            f'<details class="fold"><summary>Все требования и число нарушений</summary>'
            f'<div class="table-wrap"><table><thead><tr><th scope="col">В отчёте</th><th scope="col">В документе</th>'
            f'<th scope="col">Вид</th><th scope="col">Формулировка</th><th scope="col">Нарушения</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details></section>')


PRIORITY_TONE = {QuestionPriority.high: "critical", QuestionPriority.medium: "major", QuestionPriority.low: "minor"}
PRIORITY_LABEL = {QuestionPriority.high: "Высокий", QuestionPriority.medium: "Средний", QuestionPriority.low: "Низкий"}


def _questions(qr: QuestionsResult | None, by_id: dict[str, Block]) -> str:
    if qr is None or not qr.questions:
        return ""
    shown = qr.questions[:MAX_QUESTIONS]
    cards = []
    for q in shown:
        options = "".join(f'<li><b>{e(o.answer)}</b> → {e(o.outcome)}</li>' for o in q.options)
        source = _source(q.evidence[0], by_id) if q.evidence else ""
        cards.append(
            f'<article class="card"><div class="card-head">{_pill(PRIORITY_LABEL[q.priority], PRIORITY_TONE[q.priority])}'
            f'<span class="meta">{e(q.addressee_role)}</span><span class="state">{e(q.id)}</span></div>'
            f'<p class="claim">{e(q.text)}</p>{source}'
            f'<details class="fold"><summary>Варианты ответа</summary><ul class="options">{options}</ul></details>'
            f'</article>')
    rest = len(qr.questions) - len(shown)
    more = f'<p class="lead">Ещё {e(rest)} — в разделе 7 отчёта .md.</p>' if rest > 0 else ""
    return (f'<section id="questions" aria-labelledby="q-h"><h2 id="q-h">Вопросы владельцам документа</h2>'
            f'<p class="lead">Решения, без которых нельзя написать приёмочный тест. Ответа по умолчанию агент не предлагает.</p>'
            f'<div class="cards-grid">{"".join(cards)}</div>{more}</section>')


def _passport(p: RunPassport) -> str:
    served = "; ".join(f"{STAGE_RU.get(s.stage, s.stage)}: {', '.join(s.models)}" for s in p.served_by) or "—"
    rows = [
        ("Документ", f"{p.document} ({FORMAT_NAMES[p.document_format]})"),
        ("SHA-256", p.document_sha256),
        ("Дата прогона", _when(datetime.fromisoformat(p.started_at))),
        ("Модель", f"{p.backend} · {p.configured_model}"),
        ("Ответили", served),
        ("Версия агента", "specflow " + p.agent_version),
        ("Хеш промптов", p.prompt_bundle_sha256[:16]),
        ("Обращений к модели", f"{p.attempts} (из кэша {p.cache_hits})"),
        ("Токены", f"вход {p.input_tokens}, выход {p.output_tokens}"),
    ]
    items = "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in rows)
    return f'<footer class="passport" aria-label="Паспорт прогона"><h2>Паспорт прогона</h2><dl>{items}</dl></footer>'


# --- page ---------------------------------------------------------------------------------------

def render_html(doc: SourceDocument, passport: RunPassport, verdict: Verdict, sl: SliceResult | None = None,
                rv: ReviewResult | None = None, sr: SetReviewResult | None = None, vr: VerifyResult | None = None,
                qr: QuestionsResult | None = None, md_name: str | None = None) -> str:
    by_id = {b.id: b for b in doc.blocks}
    findings = (rv.findings if rv else []) + (sr.findings if sr else [])
    live = [f for f in findings if f.status in OPEN]
    nav = [("fix", "Исправить"), ("critical", "Критичное"), ("set", "Набор"), ("reqs", "Требования"),
           ("questions", "Вопросы")]
    nav_html = "".join(f'<a href="#{k}">{e(t)}</a>' for k, t in nav)
    full = (f'<p class="full">Полный отчёт со всеми находками: <code>{e(md_name)}</code></p>' if md_name else "")
    body = "".join([
        _hero(verdict, sl, live, qr),
        _fix_first(live, by_id),
        _critical(live, by_id),
        _set(sr, by_id),
        _requirements(sl, rv, live),
        _questions(qr, by_id),
    ])
    return (
        "<!doctype html>\n"
        '<html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        f'<title>Проверка требований — {e(doc.name)}</title><style>{CSS}</style></head><body>'
        f'<header class="bar"><div class="bar-inner"><span class="brand">SpecFlow</span>'
        f'<span class="doc">{e(doc.name)}</span><nav aria-label="Разделы">{nav_html}</nav></div></header>'
        f'<main>{body}{full}</main>{_passport(passport)}</body></html>\n'
    )


CSS = """
:root{
  --violet:#8934f9;--violet-deep:#4c04a4;--violet-soft:#f2eafe;--mint:#71c8c8;
  --ink:#19171e;--muted:#66636d;--page:#f3f3f6;--surface:#ffffff;--surface-2:#f7f7f9;--line:#e5e3e9;
  --danger:#b32636;--danger-soft:#fbeaec;--warn:#9a5b00;--warn-soft:#fff4e0;--good:#236744;--good-soft:#e6f3ec;
  --shadow:0 12px 40px #20133812;--radius:16px;--radius-lg:24px;
  --bar-bg:rgba(243,243,246,.72);
  color-scheme:light dark;
}
@media (prefers-color-scheme:dark){:root{
  --violet:#a76bff;--violet-deep:#c9a6ff;--violet-soft:#2a1d40;--ink:#f1eff6;--muted:#a7a3b0;--page:#121016;
  --surface:#1b1920;--surface-2:#221f28;--line:#34303c;--danger:#ff6b7a;--danger-soft:#3a1c22;--warn:#f3b04a;
  --warn-soft:#3a2c14;--good:#5fcf95;--good-soft:#16301f;--shadow:0 12px 40px #00000066;--bar-bg:rgba(18,16,22,.72);
}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;accent-color:var(--violet)}
body{margin:0;background:var(--page);color:var(--ink);
  font:400 1rem/1.6 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
  font-optical-sizing:auto;-webkit-font-smoothing:antialiased}
.bar{position:sticky;top:0;z-index:10;background:var(--bar-bg);
  -webkit-backdrop-filter:blur(20px) saturate(180%);backdrop-filter:blur(20px) saturate(180%)}
.bar-inner{max-width:1120px;margin:0 auto;padding:.75rem 1.25rem;display:flex;gap:1rem;align-items:center;flex-wrap:wrap}
.brand{font-weight:600;letter-spacing:-.02em;color:var(--violet)}
.doc{color:var(--muted);font-size:.875rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:40ch}
.bar nav{margin-left:auto;display:flex;gap:.25rem;overflow-x:auto;scrollbar-width:none;max-width:100%}
.bar nav a{white-space:nowrap}
section{scroll-margin-top:5rem}
.bar nav a{color:var(--ink);text-decoration:none;font-size:.875rem;font-weight:500;padding:.375rem .75rem;border-radius:999px}
.bar nav a:hover{background:var(--violet-soft);color:var(--violet-deep)}
.bar nav a:focus-visible,summary:focus-visible{outline:2px solid var(--violet);outline-offset:2px}
main{max-width:1120px;margin:0 auto;padding:1.5rem 1.25rem 3rem}
section{margin-top:3rem}
h1,h2,h3{font-weight:500;color:var(--ink);margin:0}
h2{font-size:clamp(1.5rem,2.6vw,2rem);line-height:1.12;letter-spacing:-.03em;margin-bottom:.5rem}
h3{font-size:1.125rem;line-height:1.3;letter-spacing:-.01em;margin:2rem 0 .75rem}
.lead{color:var(--muted);margin:.25rem 0 1.25rem;max-width:70ch}
.hero{margin-top:1rem;border-radius:var(--radius-lg);padding:clamp(1.5rem,4vw,3rem);color:#fff;box-shadow:var(--shadow);
  background:radial-gradient(ellipse at 85% 10%,#b780ff33 0%,#b780ff00 60%),linear-gradient(115deg,#2a0b55 0%,#4c04a4 45%,#7530d7 100%)}
.hero.tone-ready{background:radial-gradient(ellipse at 85% 10%,#71c8c840 0%,#71c8c800 60%),linear-gradient(115deg,#103a33 0%,#1f7a6b 60%,#2c9a88 100%)}
.hero.tone-reservations{background:radial-gradient(ellipse at 85% 10%,#ffd08a33 0%,#ffd08a00 60%),linear-gradient(115deg,#3b2a0c 0%,#7a5a12 60%,#9a7418 100%)}
.hero.tone-insufficient{background:linear-gradient(115deg,#26232d 0%,#3d3846 60%,#55505f 100%)}
.eyebrow{margin:0 0 .5rem;font-size:.875rem;font-weight:500;letter-spacing:.02em;text-transform:uppercase;color:#ffffffb8}
.hero h1{color:#fff;font-size:clamp(2rem,4.6vw,3.25rem);line-height:1.06;letter-spacing:-.045em;max-width:22ch}
.reasons{margin:1rem 0 0;padding:0;list-style:none;color:#ffffffd6;font-size:.9375rem}
.reasons li{margin:.25rem 0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.75rem;margin-top:2rem}
.stat{background:#ffffff1a;border:1px solid #ffffff26;border-radius:var(--radius);padding:1rem;display:flex;flex-direction:column}
.stat-value{font-size:2rem;font-weight:600;line-height:1.1;letter-spacing:-.03em;color:#fff}
.stat-label{color:#ffffffd6;font-weight:500}
.stat-sub{color:#ffffffa6;font-size:.8125rem;line-height:1.35;margin-top:.25rem}
.cards{list-style:none;margin:0;padding:0;display:grid;gap:.75rem;counter-reset:fix}
.cards>li{counter-increment:fix;position:relative}
.cards>li::before{content:counter(fix);position:absolute;left:-2.25rem;top:1.1rem;width:1.5rem;height:1.5rem;border-radius:999px;
  background:var(--violet);color:#fff;font-size:.8125rem;font-weight:600;display:grid;place-items:center}
@media (max-width:1200px){.cards>li::before{display:none}}
.cards-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,460px),1fr));gap:.75rem}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:1rem 1.125rem;margin-bottom:.75rem}
.cards .card,.cards-grid .card{margin-bottom:0}
.card-head{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem .75rem}
.meta{font-size:.8125rem;color:var(--muted);font-weight:500}
.state{margin-left:auto;font-size:.8125rem;color:var(--muted)}
.claim{margin:.625rem 0 .5rem;font-weight:500;line-height:1.5}
.topic{margin:.625rem 0 .5rem}
.also{margin:.5rem 0 0;font-size:.8125rem;color:var(--muted)}
.pill{display:inline-block;font-size:.75rem;font-weight:600;letter-spacing:.01em;padding:.125rem .625rem;border-radius:999px}
.pill-critical{background:var(--danger-soft);color:var(--danger)}
.pill-major{background:var(--violet-soft);color:var(--violet-deep)}
.pill-minor{background:var(--surface-2);color:var(--muted);border:1px solid var(--line)}
.src{margin:.5rem 0 0;background:var(--surface-2);border-left:3px solid var(--violet);border-radius:0 12px 12px 0;padding:.625rem .875rem}
.src blockquote{margin:0;font-size:.9375rem;line-height:1.5}
.src blockquote::before{content:"«"}.src blockquote::after{content:"»"}
.src figcaption{margin-top:.25rem;font-size:.75rem;color:var(--muted)}
.src-label{display:block;font-size:.6875rem;font-weight:600;text-transform:uppercase;letter-spacing:.06em;color:var(--violet-deep);margin-bottom:.125rem}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:.5rem}
.group h3 .count{font-size:.875rem;color:var(--muted);font-weight:400;margin-left:.25rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,200px),1fr));gap:.5rem}
.tile{border-radius:14px;padding:.75rem .875rem;border:1px solid var(--line);background:var(--surface);display:flex;flex-direction:column;gap:.125rem}
.tile-name{font-weight:500;line-height:1.3}
.tile-status{font-size:.8125rem}
.tile-ids{font-size:.75rem;color:var(--muted)}
.tile-bad{background:var(--danger-soft);border-color:transparent}.tile-bad .tile-status{color:var(--danger)}
.tile-good{background:var(--good-soft);border-color:transparent}.tile-good .tile-status{color:var(--good)}
.tile-warn{background:var(--warn-soft);border-color:transparent}.tile-warn .tile-status{color:var(--warn)}
.tile-muted .tile-status{color:var(--muted)}
.warn-note{background:var(--warn-soft);color:var(--warn);border-radius:12px;padding:.625rem .875rem}
.fold{margin-top:.5rem}
.fold>summary{cursor:pointer;font-weight:500;color:var(--violet-deep);list-style:none;display:inline-flex;align-items:center;gap:.375rem;
  padding:.375rem .75rem;border-radius:999px;background:var(--violet-soft)}
.fold>summary::-webkit-details-marker{display:none}
.fold>summary::before{content:"›";font-size:1.125rem;line-height:1;transition:transform 120ms ease-out}
.fold[open]>summary::before{transform:rotate(90deg)}
.options{margin:.5rem 0 0;padding-left:1.25rem}
.options li{margin:.25rem 0}
.table-wrap{overflow-x:auto;margin-top:.75rem;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:.875rem}
th,td{text-align:left;vertical-align:top;padding:.5rem .75rem;border-bottom:1px solid var(--line)}
thead th{font-weight:600;color:var(--muted);font-size:.75rem;text-transform:uppercase;letter-spacing:.04em;background:var(--surface-2)}
tbody th{font-weight:600;white-space:nowrap}
tr:last-child>*{border-bottom:0}
.dots{white-space:nowrap}
.dot{display:inline-block;min-width:1.5rem;text-align:center;font-size:.75rem;font-weight:600;border-radius:999px;padding:0 .375rem;margin-right:.25rem}
.dot-critical{background:var(--danger-soft);color:var(--danger)}
.dot-major{background:var(--violet-soft);color:var(--violet-deep)}
.dot-minor{background:var(--surface-2);color:var(--muted)}
.dot-warn{background:var(--warn-soft);color:var(--warn)}
.full{margin-top:3rem;color:var(--muted);font-size:.875rem}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.875em;background:var(--surface-2);padding:.125rem .375rem;border-radius:6px}
.passport{max-width:1120px;margin:0 auto 3rem;padding:1.25rem;border-top:1px solid var(--line)}
.passport h2{font-size:1rem;letter-spacing:0;margin-bottom:.75rem;color:var(--muted)}
.passport dl{display:grid;grid-template-columns:max-content 1fr;gap:.25rem 1.25rem;margin:0;font-size:.8125rem}
.passport dt{color:var(--muted)}.passport dd{margin:0;overflow-wrap:anywhere}
@media (max-width:640px){.bar-inner{flex-wrap:nowrap}.doc{display:none}.bar nav{margin-left:0}.passport dl{grid-template-columns:1fr}.passport dd{margin-bottom:.5rem}.state{margin-left:0}}
@media (prefers-reduced-motion:reduce){.fold>summary::before{transition:none}}
@media (prefers-reduced-transparency:reduce){.bar{background:var(--page);-webkit-backdrop-filter:none;backdrop-filter:none}}
@media (prefers-contrast:more){.card,.tile,.table-wrap{border-color:var(--ink)}.meta,.state,.lead{color:var(--ink)}}
@media print{
  :root{color-scheme:light}
  body{background:#fff}
  .bar{position:static;background:none;-webkit-backdrop-filter:none;backdrop-filter:none}.bar nav{display:none}
  .hero{-webkit-print-color-adjust:exact;print-color-adjust:exact;box-shadow:none}
  .card,.tile,.src{break-inside:avoid}
  details::details-content{content-visibility:visible;display:block}
  .fold>summary{background:none;padding:0}
  .cards>li::before{display:none}
}
"""
