"""
total_rows.py - is a row that says "Total" the total of the table, or a record with that name?

A supplier can be called Total. So the label alone is never enough. The row is a total when
  * its numbers are the sums of the rows above it (all of them, or those since the last total), or
  * it is the last row and has only the label and numbers, in a table whose records fill at least three other columns. A total that
    does not add up is still a total then, and it is said that it does not add up.
Anything else stays in the table, and the user is told about it.

Standard library only.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional, Sequence

LABEL = re.compile(r"(grand\s+)?(total|subtotal|sum)s?\s*:?", re.I)
MIN_OTHER_COLUMNS = 3
FILLED = 0.95


class Verdict(NamedTuple):
    is_total: bool
    adds_up: bool


def is_label(text) -> bool:
    return text is not None and bool(LABEL.fullmatch(str(text).strip()))


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.011, 1e-7 * abs(b))


class Rows:
    """Told every row in order. numbers: {column: number}, filled: the columns that are not blank, label: the one with the label or None."""

    def __init__(self, columns: int, filled_share: Sequence[float]):
        self.all, self.part, self.rows, self.part_rows = [0.0] * columns, [0.0] * columns, 0, 0
        self.filled_share = filled_share

    def record(self, numbers: dict) -> None:
        self.rows += 1
        self.part_rows += 1
        for j, x in numbers.items():
            self.all[j] += x
            self.part[j] += x

    def judge(self, numbers: dict, filled: set, label: int, last: bool) -> Verdict:
        said = {j: x for j, x in numbers.items() if x}      # at least half of them: a total row may also hold an average
        agree = lambda sums, n: n >= 2 and said and 2 * sum(_same(x, sums[j]) for j, x in said.items()) >= len(said)
        if agree(self.all, self.rows) or agree(self.part, self.part_rows):
            return Verdict(True, True)
        others = [j for j, share in enumerate(self.filled_share) if share >= FILLED and j != label and j not in numbers]
        alone = last and self.rows >= 2 and filled <= set(numbers) | {label} and len(others) >= MIN_OTHER_COLUMNS
        return Verdict(alone, False)

    def after_total(self) -> None:
        self.part, self.part_rows = [0.0] * len(self.part), 0


def label_column(values: Sequence[Optional[str]]) -> Optional[int]:
    """The place of the label in the first two cells: it has to be the first one that is filled."""
    for j, v in enumerate(values[:2]):
        if v is not None and str(v).strip():
            return j if is_label(v) else None
    return None
