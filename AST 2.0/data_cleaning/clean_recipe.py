"""
clean_recipe.py - a newer file of a regular table is cleaned as the one before (section 12 of docs/design/cleaning-engine.md).

    make(cleaned, answers, private) -> (answers, expected)    what holds for the next files, from one that was decided
    learn(space, dataset, private)                            the same, saved with each regular table whose current file this is
    run(space, dataset, recipe) -> Ran                        the recipe on a new file: a version, checked as always, without a person and without AI
    compare(expected, cleaned, used) -> [reason]              why the file is held: it is not what was decided about

A recipe holds rules, never numbers of rows. Its answers count for the same question only: for a value, when it is among those the answer was given for.
It holds no values of private columns. What it did for a file is written into the decisions of that file, so the file never needs the recipe again.
"""
from __future__ import annotations

import hashlib
from typing import Iterable, NamedTuple, Optional

import numpy as np

from data_cleaning import clean_engine, clean_large, clean_plan, clean_versions, notice, number_text, text_table
from data_cleaning.clean_plan import OFF, Known
from security import sending
from security.private_columns import names_hash
from storage import cleaning_decisions, cleaning_help, cleaning_states, datasets, given_outside, local_store, recipes, versions

MOST_VALUES = 200               # different ones, in a column that is remembered by its values
SIZE = 50                       # times larger or smaller than before
ENOUGH = 3                      # numbers, before anything is said about their size
UNREAD = 0.05                   # more than before
NEW = 0.5                       # of the values that differ
OF_VALUES = ("spelling", "placeholder_number", "placeholder_text")             # the answer holds values of the column
# Which question settles, for this file, that something is written in another way than before.
SETTLES = {"date_order": "order", "date_reading": "order", "decimal_sign": "decimal", "number_reading": "decimal", "currencies": "currency", "unread_text": "unread"}
HOW_READ = {*SETTLES, "percent_or_number", "no_currency", "mixed_dates", "units"}          # “keep it” leaves the column text


# ── what holds for the next file ─────────────────────────────────────────────

def make(cleaned, answers: dict, private: Iterable[str] = ()) -> tuple:
    private = set(private)
    columns, out = [_profile(cleaned, name, sending.key(name) in private) for name in cleaned.result.columns if not _beside(cleaned, name)], []
    for q in cleaned.plan.answered:
        detail, choice = clean_plan.general(q), answers.get(q.id)
        if detail is None or choice is None or (q.rule in OF_VALUES and sending.key(q.column) in private):
            continue
        out.append({"rule": q.rule, "column": q.column, "detail": detail, "choice": choice, **({} if q.rule in clean_plan.ANY_NUMBER else {"share": round(q.count / max(len(cleaned.table), 1), 4)})})
    asked = {(a["rule"], a["column"]) for a in out}
    for c in columns:                                   # proven by this file. The next one may leave it open
        if c.get("order") and ("date_order", c["name"]) not in asked:
            out.append({"rule": "date_order", "column": c["name"], "detail": [], "choice": c["order"]})
        if c.get("decimal") and ("decimal_sign", c["name"]) not in asked:
            out.append({"rule": "decimal_sign", "column": c["name"], "detail": ["decimal"], "choice": "comma" if c["decimal"] == "," else "point"})
    out += [{"rule": "step", "column": "", "detail": [q], "choice": OFF} for q, c in sorted(clean_plan.here(answers, cleaned.table).items()) if q.startswith("step:") and c == OFF]
    return out, {"columns": columns, **({"sheets": sheets} if (sheets := _sheets(cleaned)) else {})}


def _sheets(cleaned) -> list:
    """The sheets with a table, when there are several."""
    return sorted(c.key.removeprefix("sheet:") for q in (*cleaned.plan.answered, *cleaned.plan.questions) if q.rule == "sheet" for c in q.choices if c.key.startswith("sheet:"))


def _beside(cleaned, name: str) -> bool:
    return name not in cleaned.plan_names


def _profile(cleaned, name: str, private: bool) -> dict:
    c = cleaned.result.columns[name]
    params = next((o.params for o in cleaned.ops if o.columns == (name,) and o.name in ("parse_number", "parse_date", "split_currency")), {})
    texts = [t for t in cleaned.table.cells[cleaned.plan_names.index(name)].tolist() if t.strip()]
    filled = np.array([v == v and v not in (None, "") and not (isinstance(v, np.datetime64) and np.isnat(v)) for v in c.values], dtype=bool)
    out = {"name": name, "kind": c.kind, "blank": round(1 - filled.mean(), 4) if len(filled) else 0.0, "unread": round(_unread(cleaned, name) / max(len(texts), 1), 4)}
    if c.kind == "number":
        values = np.abs(c.values[filled & (c.values != 0)])
        whole = bool(len(values)) and bool((values == np.floor(values)).all())
        sign = params.get("decimal", ".")
        out |= {"median": float(np.median(values)) if len(values) >= ENOUGH else None, "number_of_something": whole and len(np.unique(values)) == len(values),
                "decimal": sign if any(sign in t and (cell := number_text.read_cell(t)) and cell.value(sign) is not None and cell.value("," if sign == "." else ".") is None for t in texts) else None, "currency": params.get("currency") or ""}
    elif c.kind == "date":
        numeric = any(t.count("/") == 2 or t.count("-") == 2 or t.count(".") == 2 for t in texts[:200])
        out |= {"order": params["order"] if params.get("order") in ("day", "month") and numeric else None}
    elif c.kind == "text":
        different = sorted({v for v in c.values.tolist() if v})
        if not private and 0 < len(different) <= MOST_VALUES and len(different) <= 0.5 * filled.sum():
            out["values"] = different
    return out


def _unread(cleaned, name: str) -> int:
    return sum(e.unread for o in cleaned.ops if o.columns == (name,) and (e := cleaned.result.effects.get(o.id)))


def learn(space, dataset, private: Iterable[str] = (), made: Optional[tuple] = None) -> bool:
    """`made`: what make() gave where a large file was just cleaned, so that it need not be cleaned once more. False: it is the current file of a regular table, and this person may not change its recipe. It then holds for this file only."""
    current = [f for f, state, _ in recipes.feeds_of(space, dataset.id) if state == "current"]
    if not current or dataset.version is None:
        return True
    if dataset.version.kind != clean_versions.KIND:     # somebody went back to the file as it came: what was answered about it does not count for the next one
        was = {f: recipes.newest(space, f) for f in current} if dataset.version.is_original else {}
        return all([recipes.add(space, f, clean_engine.ENGINE, [], r.expected) for f, r in was.items() if r is not None])
    known = given_outside.about(space, dataset.id).known                        # also marked in another file of this regular table
    if made is not None:
        return all([recipes.add(space, f, clean_engine.ENGINE, *without(*made, private, known)) for f in current])
    answers = cleaning_decisions.decided(space, dataset.id)
    cleaned = clean_engine.clean(local_store.load(dataset.url, space), dataset.name, answers, context(space, dataset) or Known(), dataset.created_at)
    if not cleaned.verdict.ok:
        return False
    return all([recipes.add(space, f, clean_engine.ENGINE, *without(*make(cleaned, answers, private), private, known)) for f in current])


def without(answers: list, expected: dict, private: Iterable[str], known: Iterable[str] = ()) -> tuple:
    """No values of private columns. `private`: their keys, `known`: as names_hash() writes them."""
    private, known = set(private), set(known)
    held = lambda name: sending.key(name) in private or names_hash(name) in known
    return ([a for a in answers if not (a["rule"] in OF_VALUES and held(a["column"]))],
            {**expected, "columns": [{k: v for k, v in c.items() if k != "values"} if held(c["name"]) else c for c in expected.get("columns", [])]})


def context(space, dataset) -> Optional[Known]:
    """How the columns of its regular table usually look, and what the AI thinks is the same in this file: for the questions of the page. No answers:
    those of this file are its own."""
    pairs = cleaning_help.pairs(space, dataset.id)
    for feed, _, _ in recipes.feeds_of(space, dataset.id):
        if recipe := recipes.newest(space, feed):
            return Known(columns=recipe.expected.get("columns", []), pairs=pairs)
    return Known(pairs=pairs) if pairs else None


# ── a new file ───────────────────────────────────────────────────────────────

class Ran(NamedTuple):
    dataset: object             # on its new version
    reasons: list               # of {"code", "column", ...}
    said: list                  # of sentences
    orders: tuple = ()          # columns of dates whose order nothing in this file proves


def _read(data: bytes, filename: str, answers: dict, known: Known, day):
    """With the sheet and the line of the names that were chosen for a file before, when that gives more of the expected columns."""
    of = {clean_plan.SHEET: "sheet", clean_plan.HEADER: "structure"}
    told = {q: a["choice"] for q, rule in of.items() for a in known.answers if a["rule"] == rule and q not in answers and (rule == "sheet" or a["detail"] == ["header"])}
    if clean_plan.HEADER in told and clean_plan.SHEET in told:         # the line was said about that sheet
        told[clean_plan.at(clean_plan.HEADER, text_table.of_sheet(told[clean_plan.SHEET].removeprefix("sheet:")))] = told[clean_plan.HEADER]
    plain = clean_engine.read(data, filename, answers, day)
    if not told:
        return plain, known
    as_before = clean_engine.read(data, filename, {**told, **answers}, day)
    names = {c["name"] for c in known.columns}
    if len(names & set(clean_plan.names_of(as_before))) >= len(names & set(clean_plan.names_of(plain))):
        return as_before, known
    return plain, known._replace(answers=[a for a in known.answers if a["rule"] not in ("sheet", "structure")])


def run(space, dataset, recipe: recipes.Recipe, used: Iterable[str] = ()) -> Optional[Ran]:
    """None: this person may not decide about the file, or something else cleaned it already. It then arrives as it is."""
    right = cleaning_decisions.right(None, space, dataset.id)
    now = dataset.version
    if not right or (now is not None and not now.is_original and now.kind != clean_versions.KIND):
        return None
    data = local_store.load(dataset.url, space)
    if data is None:
        return None
    from ingestion.file_reader import should_use_large_csv_path
    if should_use_large_csv_path(data, dataset.name):
        return None
    own = cleaning_decisions.decided(space, dataset.id, by_people=True)          # what a recipe answered before is worked out again
    known = Known([a for a in recipe.answers if a["rule"] != "step"], recipe.expected.get("columns", []))
    try:
        table, known = _read(data, dataset.name, own, known, dataset.created_at)
    except text_table.Unreadable:
        return None
    steps = {q: OFF for a in recipe.answers if a["rule"] == "step" and (q := clean_plan.at(a["detail"][0], table.place)) not in own}
    found = clean_plan.plan(table, {**own, **steps}, known=known)
    cleaned = clean_engine.with_plan(data, hashlib.sha256(data).hexdigest(), table, found)
    before = now.id if now is not None and not now.is_original else None
    if not cleaned.verdict.ok:
        cleaning_decisions.stop(space, dataset.id, before, clean_engine.ENGINE)
        return Ran(dataset, [{"code": "check"}], [])
    carried = {**{q.id: c for q, c in found.carried}, **{q: OFF for q in steps if any(clean_plan.step_of(o, table.place) == q for o in clean_plan.plan(table, own, known=known).ops)}}
    rules = {q.id: (q.rule, q.column, q.count) for q, _ in found.carried}
    # every decision names a card: here it is the recipe that was looked at, and by whom it was made is kept with the recipe
    seen = {q: hashlib.sha256(f"recipe {recipe.version} {q} {c}".encode()).hexdigest() for q, c in carried.items()}
    cleaning_decisions.shown(space, dataset.id, [cleaning_decisions.Shown(q, *rules.get(q, ("step", "", 0)), seen[q]) for q in carried], clean_engine.ENGINE)
    try:
        clean_versions.save(space, dataset, cleaned, decided=True, answers={**own, **carried}, instead_of=before,
                            also=lambda conn: cleaning_decisions.decide(conn, space, dataset.id, [(q, c, seen[q]) for q, c in carried.items()], right, recipe.version))
    except versions.Refused:
        return None
    if clean_large.is_large(len(data)):                 # small ones are looked at when somebody asks
        cleaning_states.keep(space, dataset.id, versions.current(space, dataset.id).id, notice.ENGINE, {**notice.packed_new(cleaned), "recipe": recipe.version})
    return Ran(datasets.get(space, str(dataset.id)), compare(recipe.expected, cleaned, used, {(q.rule, q.column) for q in found.answered if q.id in own}), _said(recipe.expected, cleaned, found.carried),
               tuple(q.column for q, _ in found.carried if q.rule == "date_order"))


# ── is it what was decided about? ────────────────────────────────────────────

def compare(expected: dict, cleaned, used: Iterable[str] = (), settled: Iterable[tuple] = ()) -> list:
    """`settled`: (rule, column) of what a person answered for this file. Only what the question was about is no reason any more."""
    out, used, settled = [], set(used), set(settled)
    done = {(SETTLES[rule], column) for rule, column in settled if rule in SETTLES}
    left = {column for rule, column in settled if rule in HOW_READ}
    if ("sheet", "") not in settled and expected.get("sheets") and (new := set(_sheets(cleaned)) - set(expected["sheets"])):
        out.append({"code": "sheets", "names": sorted(new)[:5]})
    waits = {(q.rule, q.column): q for q in cleaned.plan.questions}
    here = {name: _profile(cleaned, name, False) for name in cleaned.result.columns if not _beside(cleaned, name)}
    gone = {c["name"] for c in expected.get("columns", []) if c["name"] not in here}
    for (rule, column), q in waits.items():
        old = {c.key for c in q.choices} & gone & used if rule == "renamed" else set()
        if old:
            out.append({"code": "renamed", "column": sorted(old)[0], "new": column})
    for was in expected.get("columns", []):
        name, now = was["name"], here.get(was["name"])
        if now is None:
            continue
        if was["kind"] in ("number", "date") and now["kind"] == "text" and now["blank"] < 1 and not (name in left and name not in {c for _, c in waits}):
            out.append({"code": "format", "column": name, "what": "a question about how to read it" if any(c == name for _, c in waits) else was["kind"]})
        elif other := _written(was, now, {what for what, c in done if c == name}):
            out.append({"code": "format", "column": name, "what": other})
        elif ("unread", name) not in done and now["unread"] > was["unread"] + UNREAD:
            out.append({"code": "format", "column": name, "what": "texts that cannot be read"})
        elif was.get("median") and now.get("median") and not (was["number_of_something"] and now["number_of_something"]) and not 1 / SIZE < now["median"] / was["median"] < SIZE:
            out.append({"code": "size", "column": name, "times": round(max(now["median"] / was["median"], was["median"] / now["median"]))})
        elif was.get("values") and now["kind"] == "text":
            known, new = {v.casefold() for v in was["values"]}, {v.casefold() for v in cleaned.result.columns[name].values.tolist() if v}
            if new and len(new - known) > NEW * len(new) and len(new) >= 3:
                out.append({"code": "categories", "column": name, "count": len(new - known)})
    return out


def _written(was: dict, now: dict, done: set) -> str:
    """What is written in another way than before. A currency that appears or goes counts: euros must not be added to rupees."""
    if was["kind"] != now["kind"]:
        return ""
    for key, words in (("order", "the order of day and month"), ("decimal", "the decimal sign")):
        if key not in done and was.get(key) and now.get(key) and was[key] != now[key]:
            return words
    return "the currency" if "currency" not in done and was["kind"] == "number" and now["blank"] < 1 and was.get("currency") != now.get("currency") else ""


def _said(expected: dict, cleaned, carried: list) -> list:
    usual, out = {c["name"]: c for c in expected.get("columns", [])}, []
    out += [f"New column: `{n}`." for n in cleaned.plan_names if n not in usual][:20]
    for name, was in usual.items():
        if was["kind"] == "text" and name in cleaned.result.columns and (kind := cleaned.result.columns[name].kind) in ("number", "date"):
            out.append(f"`{name}` was text in the file before and holds {kind}s now.")
        if was.get("values") and name in cleaned.result.columns and cleaned.result.columns[name].kind == "text":
            new = {v for v in cleaned.result.columns[name].values.tolist() if v} - set(was["values"])
            if new:
                out.append(f"`{name}` has {len(new)} new value{'s' if len(new) > 1 else ''}.")
    if carried:
        out.append(f"{len(carried)} question{'s were' if len(carried) > 1 else ' was'} answered as for the file before.")
    return out
