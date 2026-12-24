"""
investigation.py - answers "why did it change" with specialists that each do one fixed step (docs/design/phase-2.md, section 7.2).

    understand(space, question)            which metric, which period and what is asked. By rules, and else with 1 AI call that picks from lists
    run(space, asked, budget)              does the steps and returns what they found. Nothing is saved here

A specialist is a name, a function of STEPS and the sentences it gives back. They do not talk to each other: what one found goes on as
checked facts. No function here can approve, delete, invite, remember, or change a metric, a policy or a limit: STEPS is the whole list,
and it reads. The AI chooses no step: it picks a metric, a period and a kind from lists, and puts given phrases together.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional

from agents import writer
from analysis import query_plan
from llm import gate, llm_provider
from llm.resilience import UserFacingError
from metrics import catalogue, periods, remembered
from monitoring import why, words
from security.prompt_injection_guard import wrap_untrusted
from security.question_mask import QuestionMask
from storage import feeds, kpi_rows, memory_rows, metric_rows

MOST_STEPS, MOST_SECONDS, MOST_CALLS = 8, 120.0, 3
MOST_TEXT = 500
WHY, NEXT, STATE = "why", "next", "state"
KINDS = {WHY: "why it changed, or where a change is", NEXT: "what may come next", STATE: "how it stands now"}


class Refused(ValueError):
    """str(e) is written for the user."""


class Over(UserFacingError):
    """A limit of the investigation is used up."""


@dataclass
class Budget:
    """For one investigation. `still` raises when the person may not work here any more, or the job was cancelled."""
    still: Callable[[str], None] = lambda stage: None
    calls: int = 0
    steps: int = 0
    began: float = field(default_factory=time.monotonic)

    def left(self) -> float:
        return MOST_SECONDS - (time.monotonic() - self.began)

    def step(self, name: str) -> None:
        if self.steps >= MOST_STEPS or self.left() <= 0:
            raise Over("The investigation reached its limit, so this step was left out.")
        self.steps += 1
        self.still(name)

    def call(self) -> None:
        """Before each AI call."""
        if self.calls >= MOST_CALLS or self.left() <= 0:
            raise Over("The investigation used all of its AI calls, so the text is made by the app.")
        self.calls += 1


@dataclass(frozen=True)
class Asked:
    kind: str
    metric: metric_rows.Metric
    period: str
    start: Optional[date]                   # None: the last finished one
    ahead: bool = False                     # also what may come next
    by_ai: bool = False


# ── what is asked ────────────────────────────────────────────────────────────

_WHY = re.compile(r"\b(why|cause[ds]?|reason|explain|what happened|chang\w*|drop\w*|fell|fall\w*|declin\w*|decreas\w*|increas\w*|rose|ris(?:e|en|ing)|grew|grow\w*|jump\w*|driv\w+|where)\b", re.I)
_NEXT = re.compile(r"\b(forecast\w*|predict\w*|expect\w*|will|next (?:day|week|month)|tomorrow|outlook|come next)\b", re.I)
_STATE = re.compile(r"\b(how (?:is|are|was|were|much|many|did|does)|status|what (?:is|was|were)|target|doing)\b", re.I)
_PERIOD = {periods.DAY: r"\b(day|daily|yesterday|today|tomorrow)\b", periods.WEEK: r"\b(week|weekly)\b", periods.MONTH: r"\b(month|monthly)\b"}
_MONTH = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
_NAMED = "|".join(m if m == "may" else f"{m}|{m[:3]}" for m in _MONTH)
_DATE = re.compile(rf"\b(\d{{4}})-(\d\d)-(\d\d)\b|\b(\d{{1,2}})(?:st|nd|rd|th)? ({_NAMED})\b\.?(?: (\d{{4}}))?", re.I)
_IN_MONTH = re.compile(rf"\b(?:in|of|for|during) ({_NAMED})\b\.?(?: (\d{{4}}))?", re.I)
_OTHER = re.compile(r"\b(quarters?|quarterly|years?|yearly|annual\w*|q[1-4]|decades?|ago|since|between|until|(?:19|20)\d\d|(?:last|past|previous) (?:\d+|two|three|four|five|six|few|couple))\b", re.I)
_WORDS = re.compile(r"\w+")
OTHER_PERIOD = "Ask about one day, one week or one month, such as: last week, 14 December 2026, or in November."


def _month(text: str) -> int:
    return next(i for m, i in _MONTH.items() if m.startswith(text.lower()))


def _when(text: str, until: Optional[date]) -> tuple[Optional[str], Optional[date]]:
    """(period, start of it). A date without a year is the last one that the data can hold."""
    dates = [*_DATE.finditer(text)]
    rest = _IN_MONTH.sub(" ", _DATE.sub(" ", text))
    if len(dates) > 1 or _OTHER.search(rest):
        raise Refused(OTHER_PERIOD)                 # never answered for another period than the one that was asked about
    period = next((p for p, pattern in _PERIOD.items() if re.search(pattern, text, re.I)), None)
    try:
        if m := next(iter(dates), None):
            if m[1]:
                day = date(int(m[1]), int(m[2]), int(m[3]))
            else:
                year = int(m[6]) if m[6] else (until or date.today()).year
                day = date(year, _month(m[5]), int(m[4]))
                day = day if m[6] or until is None or day <= until else day.replace(year=year - 1)
            period = period or periods.DAY
            return period, periods.start_of(day, period)
        if m := _IN_MONTH.search(text):
            year = int(m[2]) if m[2] else (until or date.today()).year
            day = date(year, _month(m[1]), 1)
            return periods.MONTH, day if m[2] or until is None or day <= until else day.replace(year=year - 1)
    except ValueError:
        raise Refused("This date does not exist. Write it like 14 December 2026.") from None
    return period, None


def _kind(text: str) -> Optional[str]:
    return WHY if _WHY.search(text) else NEXT if _NEXT.search(text) else STATE if _STATE.search(text) else None


def _named(text: str, metrics: list) -> list:
    """The metrics whose name stands in the question; "Revenue" is not meant where "Net revenue" is written."""
    plain = lambda t: f" {' '.join(_WORDS.findall(t.casefold()))} "
    left, found = plain(text), []
    for m in sorted(metrics, key=lambda m: -len(m.name)):           # the longest first, and what it used is gone
        if plain(m.name) in left:
            left = left.replace(plain(m.name), " | ")
            found.append(m)
    return found


def understand(space, question: str, asks_ai: Callable) -> Asked:
    """`asks_ai(regular tables)`: a context in which the AI may be asked about them; it sets the privacy rules and counts the call."""
    question = " ".join(str(question or "").split())[:MOST_TEXT]
    if not question:
        raise Refused("Type what you want to know, such as: Why did net revenue fall last week?")
    metrics = metric_rows.list_all(space)
    if not metrics:
        raise Refused("There is no metric yet. Define one on the Metrics page first.")
    text, _ = remembered.with_words(question, [e for e in memory_rows.list_all(space) if e.kind == memory_rows.WORD and e.enabled])
    found, tables = _named(text, metrics), {f.id: f for f in feeds.list_all(space)}
    if len(found) > 1:
        raise Refused(f"This names more than one metric: {', '.join(m.name for m in found[:5])}. Ask about one at a time.")
    kind, until = _kind(text), None
    if found:
        current = tables[found[0].feed_id].current
        until = current.complete_to if current else None
    period, start = _when(text, until)
    if found and kind:
        return Asked(kind, found[0], period or periods.WEEK, start, bool(_NEXT.search(text)))
    used = [f for f in tables.values() if f.current and any(m.feed_id == f.id for m in metrics)]
    try:
        with asks_ai(used) as opened:
            picked = _pick(text, metrics, opened, space)
    except UserFacingError as e:
        raise Refused(str(e) + f" Name the metric and ask why it changed, such as: Why did {metrics[0].name} change last week?") from None
    if picked is None:
        raise Refused(f"It is not clear which metric this is about. Name one of these: {', '.join(m.name for m in metrics[:8])}.")
    metric = found[0] if found else picked[0]
    return Asked(kind or picked[1], metric, period or picked[2], start, bool(_NEXT.search(text)), by_ai=True)


def _pick(question: str, metrics: list, tables: dict, space) -> Optional[tuple]:
    """One choice from each list, or None. A reply with anything else in it counts as none."""
    mask = QuestionMask(question, tables, earlier=[m.name for m in metrics])
    listed = {f"m{i}": m for i, m in enumerate(metrics[:60], 1)}
    prompt = f"""A person asks about one saved metric. Pick what they mean. You do not answer the question.

The metrics, each with its key:
{wrap_untrusted(chr(10).join(f"{key}: {mask.hide(m.name)}" for key, m in listed.items()), source_label="names of metrics")}

Question:
{wrap_untrusted(mask.question, source_label="question")}

Reply with ONE JSON object and nothing else:
{{"metric": "<a key from the list, or null when none is meant>", "kind": "why" | "next" | "state", "period": "day" | "week" | "month"}}
{chr(10).join(f'- kind "{k}": {v}' for k, v in KINDS.items())}
- period: "week" when the question does not say."""
    raw = llm_provider.llm_code_call(gate.says(prompt, gate.QUESTION, gate.METRICS), temperature=0.0, session_id=str(space)) or ""
    try:
        found = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]) if len(raw) <= query_plan.MAX_PLAN_CHARS else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict) or set(found) != {"metric", "kind", "period"} or not all(isinstance(v, str) for v in found.values()):
        return None
    if found["metric"] not in listed or found["kind"] not in KINDS or found["period"] not in catalogue.PERIODS:
        return None
    return listed[found["metric"]], found["kind"], found["period"]


# ── the steps ────────────────────────────────────────────────────────────────

@dataclass
class Case:
    """What the steps know. Each one adds to it."""
    space: object
    asked: Asked
    feed: feeds.Feed
    series: catalogue.Series
    start: date
    facts: dict = field(default_factory=dict)           # for the writer
    why: Optional[dict] = None
    outlook: Optional[dict] = None
    lines: list = field(default_factory=list)


def _value(case: Case, start: date):
    return next((v.value for v in case.series.values if v.start == start), None)


def check_data(case: Case) -> list[str]:
    """Data checker: how far the data goes, what is held, and what is odd about the rows of this period."""
    said = [f"The data of {case.feed.name} is complete up to {periods.words(case.series.complete_to)}."]
    if case.feed.held:
        said.append("A newer file is held and is not in these figures. Look at it on the Metrics page.")
    try:
        return said + [d["text"] for d in why.where(case.space, case.feed, case.asked.metric, case.asked.period, case.start, splits=False)["data"]]
    except why.Refused:
        return said


def watch(case: Case) -> list[str]:
    """Monitor: the value, the one before, the target and the open alerts."""
    m, period = case.asked.metric, case.asked.period
    unit, before_start = m.definition.get("unit", ""), periods.step(case.start, period, -1)
    now, before = _value(case, case.start), _value(case, before_start)
    named = lambda start: periods.name(start, period) if period == periods.WEEK else f"{period} {periods.name(start, period)}"
    said = [words.changed(m.name, before, now, unit, before_start, case.start, period)] if any(v.start == before_start for v in case.series.values) else \
        [f"{m.name} is {words.figure(now, unit)} in the {named(case.start)}." if now is not None else f"There is no value for {m.name} in the {named(case.start)}."]
    fact = words.slots(m.name, unit, before, now, named(before_start), named(case.start))
    kpi = next((k for k in kpi_rows.list_all(case.space, m.feed_id) if k.metric_id == m.id and k.period == period), None)
    if kpi and (against := words.against(now, kpi.target, unit)):
        said.append(against)
        fact["target"] = words.inside(against).removeprefix("that ")
    if fact:
        case.facts["f1"] = fact
    if kpi and (count := len(kpi_rows.alerts(case.space, "open", kpi.id))):
        phrase = f"{count} open alert{'' if count == 1 else 's'}"
        said.append(f"There {'is' if count == 1 else 'are'} {phrase} about it on the Monitor page.")
        case.facts["a1"] = {"count": phrase}
    return said


def split_up(case: Case) -> list[str]:
    """Analyst: which groups the change is in."""
    try:
        case.why = why.where(case.space, case.feed, case.asked.metric, case.asked.period, case.start)
    except why.Refused as e:
        return [str(e)]
    case.facts |= {k: v for k, v in why.slots(case.why).items() if k != "c1"}
    return [s["sentence"] if "withheld" not in s else f"By {s['column']}: not shown. {s['withheld']}" for s in case.why["splits"]] or \
        ["This metric has no columns to split by. Change it and choose some, such as region or product."]


def look_ahead(case: Case) -> list[str]:
    """Forecaster: what may come after the last finished period."""
    m = case.asked.metric
    case.outlook = why.outlook(case.series, m, case.asked.period)
    if "why" in case.outlook:
        return [f"No forecast. {case.outlook['why']}"]
    step, unit = case.outlook["steps"][0], m.definition.get("unit", "")
    case.facts["n1"] = {"name": m.name, "expected": words.expected_slot(step, unit, case.asked.period)}
    return [case.outlook["sentence"], case.outlook["assumes"]]


def write(case: Case) -> list[str]:
    """Writer: a few sentences from the phrases of the others."""
    case.lines = writer.summary(case.facts, "one figure of a business")
    return ["Put the facts above into sentences."] if case.lines else ["No sentence could be used, so the text is made by the app."]


STEPS: dict[str, tuple[str, Callable[[Case], list[str]]]] = {
    "data_checker": ("Data checker", check_data), "monitor": ("Monitor", watch), "analyst": ("Analyst", split_up), "forecaster": ("Forecaster", look_ahead), "writer": ("Writer", write)}


def plan(asked: Asked) -> list[str]:
    return ["data_checker", "monitor", *(["analyst"] if asked.kind == WHY else []), *(["forecaster"] if asked.kind == NEXT or asked.ahead else []), "writer"]


def title(asked: Asked, start: date) -> str:
    name = periods.name(start, asked.period)
    return {WHY: f"Why {asked.metric.name} changed, {name}", NEXT: f"What may come next for {asked.metric.name}, after {name}", STATE: f"How {asked.metric.name} stands, {name}"}[asked.kind]


def run(space, asked: Asked, budget: Budget) -> dict:
    """The answer as it is saved. A step that cannot be done says why, and the others go on."""
    feed = feeds.get(space, asked.metric.feed_id)
    if feed is None:
        raise Refused("The regular table of this metric is not there any more.")
    series = catalogue.series(space, feed, asked.metric, asked.period)
    if series.problem or not series.values:
        raise Refused(series.problem or f"No {asked.period} is finished in this data yet.")
    start = asked.start if asked.start and asked.kind != NEXT else series.values[-1].start
    if not any(v.start == start for v in series.values):
        raise Refused(f"The {asked.period} you ask about is not finished in this data, or is not in it. The last one is {periods.name(series.values[-1].start, asked.period)}.")
    case, done = Case(space, asked, feed, series, start), []
    done.append({"by": "Metric specialist", "found": [f"Understood as: {title(asked, start)}.", f"Version {asked.metric.version_no} of its definition is used." + (" The AI picked the metric or the question from a list." if asked.by_ai else "")]})
    for name in plan(asked):
        says, work = STEPS[name]
        try:
            budget.step(name)
            found = work(case)
        except UserFacingError as e:                    # no AI here, a limit, or a provider that does not answer
            found = [str(e)]
        done.append({"by": says, "found": found})
    told = [text for d in done[1:-1] if d["by"] != "Data checker" for text in d["found"]] + ([why.NOTE] if case.why else [])
    return {"success": True, "title": title(asked, start), "kind": asked.kind, "metric": str(asked.metric.id), "steps": done, "calls": budget.calls,
            "lines": [*({"text": t, "ai": True} for t in case.lines), *({"text": t} for t in told)], **({"why": case.why} if case.why else {}), **({"outlook": case.outlook} if case.outlook else {})}
