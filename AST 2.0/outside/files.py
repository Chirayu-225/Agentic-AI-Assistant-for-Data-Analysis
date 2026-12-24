"""
files.py - the datasets and documents of a workspace, as an AI program outside of this app may see them: names, columns, types and counts.

    list_data(space, search)               names and states
    describe(space, dataset_id)            the columns of one dataset. Never a value from a cell
    opened(space, dataset_id)              the table with its private columns, for what is calculated from it

A file whose report says "high" is held back by the same rule as for the app's own AI: where a person must allow it first, it is that person's own yes.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

import pandas as pd

from analysis.analysis_service import read_table
from audit import audit_log
from ingestion.file_reader import should_use_large_csv_path
from jobs import privacy
from jobs.dataset import Open
from outside import open_points, summaries
from outside.leaving import COUNTS, NAMES, NotGiven, Own, says
from security import clean_text, sending
from security.private_columns import names_hash
from storage import datasets, documents, given_outside, local_store, policy, session_cache, versions, working_table

NO_DATASET = "There is no such dataset in this workspace."
MISSING = "The stored file of this dataset is missing, so nothing can be said about it. Upload it again in the app."
TOO_LARGE = "This file is too large to be described or calculated for an AI program. Open the app for it."
NOT_READ = "This file could not be read."
WAITS = "This file holds a lot of personal data. Open the app and press “Allow the AI for this file” first."
NEVER = "This file holds a lot of personal data, and this workspace does not give such files to an AI."
NO_HEADER = "The first line of this file looks like data and not like names of columns, so nothing is said about it. Add a line with names and upload it again."
CHANGED = "The privacy settings of this file were changed meanwhile, so nothing was given. Try again."
MOST_COLUMNS = 200
_NUMBER = re.compile(r"-?\d+(\.\d+)?")
_about_people: dict[tuple, frozenset] = {}        # the private columns of the versions of a file

READY, WAITING, HELD = Own("ready"), Own("a person must allow it in the app first"), Own("not given: a lot of personal data")
_DOCUMENT = {"ready": READY, "indexing": Own("being indexed"), "failed": Own("could not be indexed"), "interrupted": Own("indexing was interrupted")}


def link(space, path: str) -> Own:
    """The address of a page, after the app's own."""
    return Own(f"/w/{space}{path}" if space.team else path)


def held(space, item_id, risk) -> str:
    """Why an item is not given because of its report, or ""."""
    why = privacy.why_held(space, (str(item_id),) if (risk or "high") == "high" else ())
    return "" if not why else WAITS if why == privacy.ASK_FIRST else NEVER


def _state(space, item_id, risk) -> Own:
    return {"": READY, WAITS: WAITING, NEVER: HELD}[held(space, item_id, risk)]


def list_data(space, search: str = ""):
    """The search looks at the names as they are given, so nobody finds out with it what was masked in one."""
    wanted = " ".join(clean_text.clean(search)[0].lower().split())
    matches = lambda name: wanted in clean_text.clean(name)[0].lower()
    tables, _ = datasets.list_all(space)
    docs, _ = documents.list_all(space)
    tables, docs = [d for d in tables if matches(d.name)], [d for d in docs if matches(d.name)]
    reports = policy.reports(space, [d.id for d in tables])
    closed = given_outside.counts_closed(space)
    states = {d.id: _state(space, d.id, reports[str(d.id)]) if reports.get(str(d.id)) else Own("not checked for personal data yet") for d in tables}
    waiting = open_points.of_list(space, tables, closed | {str(d.id) for d in tables if states[d.id] != READY})
    return says({
        "datasets": [{"id": Own(d.id), "name": d.name, "version": d.version.number if d.version else 1, "rows": d.version.rows if d.version and str(d.id) not in closed else None,
                      "columns": d.version.columns if d.version and states[d.id] == READY else None, "state": states[d.id], "open_points": waiting[d.id]} for d in tables],
        "documents": [{"id": Own(d.id), "name": d.name, "passages": d.chunk_count, "state": _DOCUMENT.get(d.status, Own("not ready")) if d.status != "ready" else _state(space, d.id, d.personal_data)}
                      for d in docs],
        **({"cleaning": open_points.OF_THE_LIST} if tables else {}),
        "page": link(space, "/datasets")}, NAMES, COUNTS)


# ── one table ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Table:
    dataset: datasets.Dataset
    frame: pd.DataFrame
    private: list                   # columns whose values are never given
    guarded: bool                   # the table is about people: small groups are shown together
    alone: bool                     # ... and belongs to a regular table or was made from other files: its numbers of rows could be compared with theirs


def _table_of_the_upload(space, this: Open) -> pd.DataFrame:
    content = local_store.load(this.url, space)
    if content is None:
        raise NotGiven(MISSING, "missing")
    if should_use_large_csv_path(content, this.filename):
        raise NotGiven(TOO_LARGE, "too_large")
    try:
        frame = read_table(content, this.filename)
    except Exception as e:
        print(f"[outside] a file could not be read: {type(e).__name__}", flush=True)
        raise NotGiven(NOT_READ, "not_read") from None
    if this.version is None:
        session_cache.put(space, this.key, this.filename, content, frame)
    return frame


def _frame(space, this: Open) -> pd.DataFrame:
    """The table that the pages work on: what cleaning left, or the file with the usual rules applied. Always of the version that `this` names."""
    kept = working_table.get(space, this.key)
    wanted = None if this.version is None or this.version.is_original else str(this.version.id)
    if (kept.version if kept is not None else None) != wanted:              # it was cleaned just now
        raise NotGiven(CHANGED, "changed")
    return kept.cleaned_df if kept is not None else _table_of_the_upload(space, this)


def _private_before(space, this: Open, rules) -> tuple[frozenset, bool]:
    """(names_hash() of the columns that were private in an earlier version, whether all could be read). Today's rows are still about these people,
    and an answer from that time names them."""
    found, all_read = set(), True
    for v in versions.history(space, this.dataset.id):
        key = (str(space), this.dataset.file_sha256, str(v.id), frozenset(rules.private), frozenset(rules.public))
        if key not in _about_people:
            try:
                private = summaries.private_columns(_table_of_the_upload(space, this) if v.is_original else versions.load(space, v))
            except Exception as e:
                print(f"[outside] an earlier version could not be looked at: {type(e).__name__}", flush=True)
                all_read = False
                continue
            if len(_about_people) > 2000:
                _about_people.clear()
            _about_people[key] = frozenset(map(names_hash, private))
        found |= _about_people[key]
    return frozenset(found), all_read


def _look_at_the_others(space, dataset) -> bool:
    """Looks for private columns in the files that belong together with this one and have a version in which nobody looked yet. Seldom: every call for
    a file looks at that file. Returns whether all could be read."""
    all_read = True
    for other in given_outside.not_looked(space, dataset.id):
        if (d := datasets.get(space, other)) is None:
            continue
        this = Open(space, d.url, d.name, d)
        try:
            with privacy.about(space, [this]) as rules:
                before, read = _private_before(space, this, rules)
                found = before | set(map(names_hash, summaries.private_columns(_frame(space, this))))
        except Exception as e:  # noqa: BLE001 - whatever keeps it from being read
            print(f"[outside] a file could not be looked at: {type(e).__name__}", flush=True)
            found, read = frozenset(), False
        if read or found:
            given_outside.looked(space, d, found)
        all_read = all_read and read
    return all_read


def _is_no_header(columns) -> bool:
    """Whether the names are values: one is a personal value, or a number that is no year and no small count."""
    def value(name: str) -> bool:
        number = float(name) if _NUMBER.fullmatch(name) else None
        return bool(clean_text.personal(name)) or (number is not None and not (number.is_integer() and (0 <= number <= 366 or 1900 <= number <= 2100)))
    return any(value(str(c)) for c in columns)


@contextlib.contextmanager
def opened(space, dataset_id: str):
    dataset = datasets.get(space, dataset_id)
    if dataset is None:
        raise NotGiven(NO_DATASET, "not_found")
    this = Open(space, dataset.url, dataset.name, dataset)
    with privacy.about(space, [this]) as rules:
        if why := held(space, dataset.id, "high" if rules.high else "none"):
            raise NotGiven(why, "personal_data")
        marked = policy.column_rules(space, [dataset.id])
        frame = _frame(space, this)
        if _is_no_header(frame.columns):
            raise NotGiven(NO_HEADER, "no_header")
        all_read = _look_at_the_others(space, dataset)
        before, read = _private_before(space, this, rules)
        found = set(summaries.private_columns(frame))
        if read or before or found:                 # otherwise the next one has to look again
            given_outside.looked(space, dataset, before | set(map(names_hash, found)))
        about = given_outside.about(space, dataset.id)
        known = about.known - {names_hash(n) for n in rules.public}                 # what an owner said counts for this file
        private = [c for c in frame.columns if c in found or any(names_hash(n) in known for n in sending.of_column(c))]
        guarded = bool(private) or bool(rules.private) or bool(known) or bool(before) or about.from_people or not (read and all_read)
        yield Table(dataset, frame, private, guarded, guarded and (about.in_table or about.from_people))
        if policy.column_rules(space, [dataset.id]) != marked or given_outside.about(space, dataset.id) != about or held(space, dataset.id, "high" if rules.high else "none"):          # changed while this was made
            raise NotGiven(CHANGED, "changed")


def is_plain(space, dataset_id) -> bool:
    """Whether nothing about people is known in it. In doubt, no."""
    try:
        with opened(space, str(dataset_id)) as t:
            return not t.guarded
    except NotGiven:
        return False


def _type(s: pd.Series) -> Own:
    kinds = pd.api.types
    return Own("yes or no" if kinds.is_bool_dtype(s.dtype) else "number" if kinds.is_numeric_dtype(s.dtype) else "date" if kinds.is_datetime64_any_dtype(s.dtype) else "text")


def describe(space, dataset_id: str):
    with opened(space, dataset_id) as t:
        columns = [{"name": str(c), "type": _type(t.frame[c]), "blanks": None if t.alone else int(t.frame[c].isna().sum()), "private": c in t.private,
                    "different_values": None if c in t.private or t.alone else int(t.frame[c].astype(str).where(t.frame[c].notna()).nunique())} for c in list(t.frame.columns)[:MOST_COLUMNS]]
        out = {"id": Own(t.dataset.id), "name": t.dataset.name, "version": t.dataset.version.number if t.dataset.version else 1, "rows": None if t.alone else len(t.frame), "column_count": len(t.frame.columns),
               "columns": columns, "small_groups_are_shown_together": t.guarded, "cleaning": open_points.of_table(space, t.dataset, t.alone), "page": link(space, "/datasets")}
    audit_log.bind(filename=t.dataset.name[:80], dataset_id=str(t.dataset.id))
    return says(out, NAMES, COUNTS)
