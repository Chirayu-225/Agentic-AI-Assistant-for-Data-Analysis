"""
notice.py - what has to be said wherever a figure of a dataset is shown: what is still open in its cleaning (section 13 of docs/design/cleaning-engine.md).

    of(space, dataset)                       the Notice of its current version. Looked up each time and never part of a cached answer
    of_version(space, dataset, version)      the same for the version an older answer was computed from (None: the file as it came)
    Notice.about(columns)                    what the page shows, for a figure made from these columns. None: there is nothing to say
    used_columns(answer, names)              which columns an answer used. None: that cannot be told, so every open point counts

The state of a version is computed once and kept (storage/cleaning_states.py): names of columns, names of rules and counts, no values.
Every place that opens a table has to ask here; tests/architecture/test_notices.py finds the ones that do not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

import pandas as pd

from data_cleaning import findings
from ingestion.file_reader import read_tabular_file, should_use_large_csv_path
from storage import cache_layer, cleaning_decisions, cleaning_lists, cleaning_states, datasets, local_store, versions

ENGINE = 2                      # another number when the rules find something else in the same file
TOO_LARGE = "This file is over 50 MB. It was not cleaned, and the figure was not computed twice."
NOT_LOOKED = "It could not be looked up what is open in the cleaning of this data."

# What a finding means for a figure, in the words of a list: "`amount`: several currencies".
OPEN = {"date_reading": "dates that can be read in two ways", "date_order": "dates that can be read in two ways", "decimal_sign": "numbers that can be read in two ways", "currencies": "several currencies", "no_currency": "amounts without a currency beside others with one",
        "percent_or_number": "percentages and plain numbers together", "placeholder_number": "numbers that may stand for “missing”", "total_label": "rows called “Total” that are not a sum",
        "exact_copies": "exact copies of rows", "same_key": "several rows for one key", "sheet": "more than one sheet with a table", "structure": "lines that could not be read safely",
        "units": "numbers with units", "off_scale": "values outside of a short scale", "lost_zeros": "codes that may have lost a zero in front", "broken_rule": "rows that break a rule between columns",
        "fill_by_rule": "blanks that can be worked out", "same_name": "codes with more than one name", "renamed": "a column that may have another name now", "mixed_dates": "dates in several formats", "future_dates": "dates in the future", "percent_scale": "a percent scale that may be mixed", "magnitude": "values that may be 100 times too large",
        "negative": "negative values where others are positive", "end_before_start": "an end before its start", "swapped": "values that may be swapped", "near_copies": "rows that are nearly the same",
        "spelling": "words written in more than one way", "placeholder_text": "words or days that may stand for “missing”", "dash": "dashes that mean zero or missing", "yes_no": "yes and no in several ways",
        "unread_text": "texts among numbers or dates", "number_reading": "numbers that can be read in two ways", "spaces": "spaces that may belong to a code"}
_TEXT_ONLY = {"date_order", "decimal_sign", "currencies", "percent_or_number"}      # open only as long as the column is text
DATE_QUESTIONS = {"date_order", "date_reading"}


@dataclass(frozen=True)
class Open:
    rule: str
    column: str                 # "" for whole rows or the file
    count: int

    @property
    def words(self) -> str:
        return OPEN.get(self.rule, findings.words(self.rule))


@dataclass(frozen=True)
class Notice:
    version: int = 1
    open: tuple = ()            # of Open
    failed: tuple = ()          # names of rules that could not run
    not_cleaned: str = ""
    limited: tuple = ()         # what was not checked, and why
    unknown: bool = False       # the state itself could not be read
    stopped: bool = False       # the last cleaning was stopped by its check
    recipe: Optional[int] = None
    who: str = ""               # who can approve

    @property
    def is_empty(self) -> bool:
        return not (self.open or self.failed or self.not_cleaned or self.unknown or self.stopped)

    def touching(self, columns: Optional[Iterable[str]]) -> list[Open]:
        """An open point about whole rows touches every figure. So does each one when it cannot be told which columns were used."""
        used = None if columns is None else {_key(c) for c in columns}
        return [o for o in self.open if used is None or not o.column or _key(o.column) in used]

    def date_waits(self, column: str) -> bool:
        return any(o.rule in DATE_QUESTIONS and _key(o.column) == _key(column) for o in self.open)

    def about(self, columns: Optional[Iterable[str]] = None) -> Optional[dict]:
        if self.is_empty:
            return None
        touching = self.touching(columns)
        lines = []
        if self.stopped:
            lines.append("The last cleaning was stopped by its check. This uses the version before.")
        if self.not_cleaned:
            lines.append(self.not_cleaned)
        if self.unknown:
            lines.append(NOT_LOOKED)
        if self.open:
            n, m = len(self.open), len(touching)
            named = list(dict.fromkeys(o.column for o in touching if o.column))
            rows = any(not o.column for o in touching)
            text = f"{n} point{'s' if n > 1 else ''} in the cleaning of this data {'are' if n > 1 else 'is'} open."
            if touching:
                what = " and ".join([*([_list(named)] if named else []), *(["whole rows"] if rows else [])])
                text += f" {m if m < n else 'It' if n == 1 else 'All'} touch{'es' if m == 1 else ''} {what}{', which ' + ('are' if len(named) + rows > 1 else 'is') + ' used here' if columns is not None and not rows else ''}."
            lines.append(text)
        if self.failed:
            n = len(self.failed)
            lines.append(f"{n} check{'s' if n > 1 else ''} could not run: {', '.join(findings.words(r) for r in self.failed)}. So this data is not fully checked.")
        return {"version": self.version, "recipe": self.recipe, "open": len(self.open), "touching": len(touching), "columns": sorted({o.column for o in touching if o.column}),
                "points": [{"rule": o.rule, "column": o.column, "count": o.count, "text": (f"{o.column}: " if o.column else "") + o.words} for o in (touching + [o for o in self.open if o not in touching])[:30]],
                "failed": [findings.words(r) for r in self.failed], "notCleaned": self.not_cleaned, "stopped": self.stopped, "who": self.who,
                "strong": bool(touching or self.failed or self.not_cleaned or self.unknown or self.stopped), "text": " ".join(lines)}


def plain(text: str, strong: bool = False) -> dict:
    """A sentence that belongs to the notices and is about no open point."""
    return {"version": 0, "recipe": None, "open": 0, "touching": 0, "columns": [], "points": [], "failed": [], "notCleaned": "", "stopped": False, "who": "", "strong": strong, "text": text}


def _list(names: list) -> str:
    shown = [f"`{n}`" for n in names[:3]]
    return ", ".join(shown) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _key(name) -> str:
    """A column keeps its open points when its text was put beside it."""
    return re.sub(r"_original(_\d+)?$", "", " ".join(str(name).split()).lower().replace(" ", "_"))


# ── the state of a version ───────────────────────────────────────────────────

def _packed(found: Iterable[findings.Finding]) -> dict:
    out: dict = {"open": [], "failed": [], "limited": []}
    for f in found:
        if f.result == findings.FAILED:
            out["failed"].append(f.rule)
        elif f.result == findings.SKIPPED and f.words:
            out["limited"].append(f.words)
        elif f.result == findings.FOUND and f.waits:
            out["open"].append([f.rule, f.column, f.count])
    return out


def _still_open(found: Iterable[findings.Finding], table: pd.DataFrame, removed: bool) -> list:
    """Of what was found in the file, what a later version did not settle."""
    out = []
    for f in found:
        there = f.column in table.columns
        if f.waits and f.result == findings.FOUND:
            if f.column and not there and f.rule != "total_label":
                continue
            if f.rule in _TEXT_ONLY and there and (pd.api.types.is_numeric_dtype(table[f.column]) or pd.api.types.is_datetime64_any_dtype(table[f.column])):
                continue
            if f.rule == "exact_copies" and removed:
                continue
        out.append(f)
    return out


def packed_new(done) -> dict:
    return {**_packed(done.plan.findings), "open": [[q.rule, q.column, q.count, q.id] for q in done.plan.questions]}


def _look_new(space, dataset: datasets.Dataset, version: versions.Version, content: bytes) -> dict:
    """A version of the new cleaning: its open questions follow from the file and the answers it was made with."""
    from data_cleaning import clean_engine, clean_large, clean_plan, clean_recipe
    if clean_large.is_large(len(content)):              # the job kept it with the version. Working it out again here would take minutes
        raise RuntimeError("the state of a large file is not there")
    record = cleaning_lists.get(space, dataset.id, version.id)
    done = clean_engine.clean(content, dataset.name, record.answers if record else {}, clean_recipe.context(space, dataset) or clean_plan.Known(), dataset.created_at)
    out = packed_new(done)
    out["recipe"] = cleaning_decisions.recipe_of(space, dataset.id)
    if not done.verdict.ok:
        raise RuntimeError("the check did not agree")
    return out


def _look(space, dataset: datasets.Dataset, version: Optional[versions.Version]) -> dict:
    from data_cleaning.cleaning import rule_based_clean
    from data_cleaning.value_validators import validate_values
    content = local_store.load(dataset.url, space)
    if content is None:
        raise FileNotFoundError("the stored file is missing")
    if version is not None and version.kind == "cleaning":
        return _look_new(space, dataset, version, content)
    if version is None and should_use_large_csv_path(content, dataset.name):
        return {"notCleaned": TOO_LARGE}
    if should_use_large_csv_path(content, dataset.name):
        found = []
    else:
        clean, _ = cache_layer.cached_rule_clean(read_tabular_file(content, dataset.name), content, rule_based_clean)
        found = findings.of(clean)
    if version is None:
        return _packed(found)
    table = versions.load(space, version)
    kinds = {v.kind for v in versions.history(space, dataset.id) if v.number <= version.number}
    _, report = validate_values(table, today=version.created_at.date())
    return _packed([*_still_open(found, table, "duplicates" in kinds), *report["findings"]])


def _state(space, dataset: datasets.Dataset, version: Optional[versions.Version]) -> dict:
    """Kept in the database by whoever may change something, and in memory for the others."""
    version = None if version is None or version.is_original else version
    which = version.id if version else None
    key = (str(space), "cleaning_state", str(dataset.id), str(which), ENGINE)
    if cache_layer.enabled() and (hit := cache_layer.result_cache.get(key)) is not None:
        return hit
    state = cleaning_states.get(space, dataset.id, which, ENGINE)
    if state is None:
        state = _look(space, dataset, version)
        if getattr(space, "may_change", False):
            cleaning_states.keep(space, dataset.id, which, ENGINE, state)
    if cache_layer.enabled():
        cache_layer.result_cache.put(key, state, 200 + 80 * len(state.get("open", ())))
    return state


def of_version(space, dataset: datasets.Dataset, version: Optional[versions.Version]) -> Notice:
    return from_state(space, dataset, version, None)


def from_state(space, dataset: datasets.Dataset, version: Optional[versions.Version], state: Optional[dict]) -> Notice:
    """`state`: what storage/cleaning_states.py keeps for this version. None: it is looked up, or worked out."""
    number = version.number if version else 1
    try:
        state = _state(space, dataset, version) if state is None else state
        opened = state.get("open", ())
        if opened and version is not None and version.kind == "cleaning":
            settled = cleaning_decisions.decided(space, dataset.id)         # “keep as it is” closes a question and changes no table. Any other answer is in another version
            opened = [o for o in opened if settled.get(o[3]) != "keep"]
        now = dataset.version.id if dataset.version is not None and not dataset.version.is_original else None
        mine = version.id if version is not None and not version.is_original else None
        stopped = now == mine and cleaning_decisions.stopped(space, dataset.id, now)
    except Exception as e:  # noqa: BLE001 - whatever keeps it from being looked up is said, never taken for "nothing is open"
        print(f"[cleaning] the state of a dataset could not be read: {type(e).__name__}", flush=True)
        return Notice(number, unknown=True)
    counted: dict = {}                                  # several words of one column are one point
    for rule, column, count, *_ in opened:
        counted[rule, column] = counted.get((rule, column), 0) + count
    return Notice(number, tuple(Open(*key, count) for key, count in counted.items()), tuple(state.get("failed", ())), state.get("notCleaned", ""), tuple(state.get("limited", ())),
                  stopped=stopped, recipe=state.get("recipe"), who="the person who added this data" if version is not None and version.kind == "cleaning" else "")


def of(space, dataset: datasets.Dataset) -> Notice:
    return of_version(space, dataset, dataset.version)


def of_id(space, dataset_id) -> Optional[Notice]:
    """None when there is no such dataset any more."""
    dataset = datasets.get(space, str(dataset_id))
    return of(space, dataset) if dataset is not None else None



# ── which columns an answer used ─────────────────────────────────────────────

def _of_plan(plan: dict) -> set:
    parts = [*plan.get("select", ()), *plan.get("filters", ())]
    names = {p.get("column") for p in parts if isinstance(p, dict)} | set(plan.get("group_by", ()))
    return {n if isinstance(n, str) else n.get("column") for n in names if n} - {None}


def used_columns(answer: dict, names: Iterable[str]) -> Optional[set]:
    """From the plan. Without one, the columns whose names stand in the code that ran; an answer without either cannot be told."""
    if isinstance(answer.get("plan"), dict) and answer.get("method") == "query_plan":
        try:
            return _of_plan(answer["plan"])
        except (TypeError, AttributeError):
            return None
    code = answer.get("code")
    if not isinstance(code, str) or not code.strip():
        return None
    found = {str(n) for n in names if re.search(rf"(?<!\w){re.escape(str(n))}(?!\w)", code)}
    return found or None


def since(then: Optional[dict], now: Notice) -> str:
    """For an older answer: what became of the open points it named."""
    before = then.get("open", 0) if isinstance(then, dict) else 0
    if now.unknown or before == len(now.open):
        return ""
    left = before - len(now.open)
    return (f"Since then {left} open point{'s were' if left > 1 else ' was'} settled." if left > 0 else f"Since then {-left} open point{'s were' if left < -1 else ' was'} found.")
