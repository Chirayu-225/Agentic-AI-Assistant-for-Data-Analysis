"""
findings.py - what the rules found in a table, and the one place that runs a rule.

A rule returns one of four results. "Nothing" is not a result:
    found       n findings
    nothing     it looked and found nothing
    skipped     it did not apply, with the reason
    failed      it crashed: said wherever the table is used, never taken for "nothing found"

The findings travel with the table as df.attrs["findings"], in a holder that pandas can copy without cost.
"""
from __future__ import annotations

from typing import Callable, Iterable, NamedTuple

FOUND, NOTHING, SKIPPED, FAILED = "found", "nothing", "skipped", "failed"


class Finding(NamedTuple):
    rule: str                   # with its number: "codes@1"
    result: str
    column: str = ""            # as the cleaned table names it; "" for whole rows or the file
    count: int = 0              # cells or rows
    words: str = ""             # one sentence for the user, without a value from the file
    waits: bool = False         # a person has to decide it
    rows: tuple = ()            # the rows of the raw table, from 0


class Findings(tuple):
    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self


def of(table) -> Findings:
    return table.attrs.get("findings", Findings())


def add(table, more: Iterable[Finding]) -> None:
    table.attrs["findings"] = Findings((*of(table), *more))


def run(name: str, rule: Callable[[], Iterable[Finding]]) -> list[Finding]:
    """The findings of one rule, or its one result. The only `except` around a rule."""
    try:
        found = list(rule())
    except MemoryError:                     # a check left out because the memory ran out would give another result: everything stops
        raise
    except Exception as e:  # noqa: BLE001 - whatever a rule does wrong is a result, and is said
        print(f"[cleaning] the check {name} failed: {type(e).__name__}", flush=True)
        return [Finding(name, FAILED, words=f"The check “{words(name)}” could not run.")]
    return found or [Finding(name, NOTHING)]


_WORDS = {"units": "units", "mixed_dates": "dates in several formats", "future_dates": "dates in the future", "percent_scale": "percent scale", "magnitude": "100 times too large",
          "negative": "negative values", "end_before_start": "end before start", "swapped": "swapped columns", "near_copies": "near copies", "structure": "lines that are not data",
          "value_checks": "all checks of values"}


def words(name: str) -> str:
    plain = name.partition("@")[0]
    return _WORDS.get(plain, plain.replace("_", " "))
