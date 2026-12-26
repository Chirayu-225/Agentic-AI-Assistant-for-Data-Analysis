"""
total_rows.py - is a row that says "Total" the total of the table, or a record with that name?

A supplier can be called Total. So the label alone is never enough. The row is a total when
  * its numbers are the sums of the rows above it (all of them, or those since the last total), or
  * it is the last row and has only the label and numbers, in a table whose records fill at least three other columns. A total that
    does not add up is still a total then, and it is said that it does not add up.
Anything else stays in the table, and the user is told about it.

A label can also name what is summed: “East Total”, as Excel's command Subtotal writes it, “Total for East”, “Net Total”. A product can be
called Total Care, so such a row is never a total by its label. It is one when its numbers are the sums of
  * the rows above it that have that name (one such row is enough) or that follow the last total, when the name stands in the row above, or
  * all rows above or those since the last total, for a word like “Net”, or for another name when nothing else is filled and it cannot
    be chance: two sums that agree, or one of three digits or more over at least three rows.
It is asked about when it looks like a total and is not the sum. A product with other cells filled is a record, and nothing is said.

Standard library only.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional, Sequence

_NAMED = re.compile(r"(?:(?P<before>.+?)[\s:–—-]+)?(?:sub[\s-]?)?totals?\s*:?|(?:sub[\s-]?)?totals?(?:\s+(?:for|of))?[\s:–—-]+(?P<after>.+)|overall\s*:?", re.I)
SAYS_TOTAL = r"(?i)total|overall|^\s*(?:grand\s+)?sums?\s*:?\s*$"      # a quick look: every label holds one of these
LONGEST = 100
OF_ALL = {"", "grand", "net", "gross", "overall", "final", "report", "table", "sheet"}       # words that name no group
LABEL = re.compile(r"(grand\s+)?(total|subtotal|sum)s?\s*:?", re.I)
MIN_OTHER_COLUMNS = 3
FILLED = 0.95


class Verdict(NamedTuple):
    is_total: bool
    adds_up: bool
    doubt: bool = False     # it stays, and a person is asked


def is_label(text) -> bool:
    return text is not None and bool(LABEL.fullmatch(str(text).strip()))


def plain(text) -> str:
    return " ".join(str(text).split()).casefold() if text is not None else ""


def name_in(text) -> Optional[str]:
    """What a label says that it sums: "east" of “East Total”, "" of “Total”. None: this is no label."""
    text = str(text).strip() if text is not None else ""
    if len(text) > LONGEST:
        return None
    if LABEL.fullmatch(text):
        return ""
    found = _NAMED.fullmatch(text)
    return plain(found["before"] or found["after"] or "overall") if found else None


def rows_of(name: str, i: int, label: int, width: int, text, totals: dict) -> Optional[list]:
    """The rows right above row i that have this name in one column, or None. text(row, column): the cell. totals: {row: the column of its
    label}. In the column of the label itself a blank is the name above it, as in a pivot table, and totals of smaller groups in between are
    passed over. Every row is looked at a few times at most, whatever the file holds."""
    for c in [label, *(c for c in range(width) if c != label)]:
        found, waiting, k = [], [], i - 1
        while k >= 0:
            if k in totals:
                if c != label or totals[k] <= c:
                    break
            else:
                there = plain(text(k, c))
                if there == name:
                    found += [*waiting, k]
                    waiting = []
                elif not there and c == label:
                    waiting.append(k)
                else:
                    break
            k -= 1
        if found:
            return found
    return None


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

    def judge(self, numbers: dict, filled: set, label: int, last: bool, name: str = "", strict: bool = True, group: Optional[list] = None) -> Verdict:
        """`strict`: the label is only “Total”. `name`: what else it says. `group`: the numbers of each row with that name, see rows_of()."""
        said = {j: x for j, x in numbers.items() if x}      # at least half of them: a total row may also hold an average
        equal = lambda sums: sum(_same(x, sums[j]) for j, x in said.items())
        agree = lambda sums, n, least=2: n >= least and said and 2 * equal(sums) >= len(said)
        if not strict:
            only = filled <= set(numbers) | {label}
            if group is not None:
                adds = agree({j: sum(g.get(j, 0.0) for g in group) for j in said}, len(group), 1) or agree(self.part, self.part_rows, 1)
                return Verdict(bool(adds), bool(adds), only and bool(said))
            sums = [(x, n) for x, n in ((self.all, self.rows), (self.part, self.part_rows)) if agree(x, n)]
            if name in OF_ALL:
                return Verdict(bool(sums), bool(sums), only and bool(said))
            sure = only and any(equal(x) >= 2 or n >= 3 and any(_same(v, x[j]) and len(f"{abs(v):.10g}".replace(".", "").strip("0")) >= 3 for j, v in said.items()) for x, n in sums)
            return Verdict(sure, sure, only and bool(sums))
        if agree(self.all, self.rows) or agree(self.part, self.part_rows):
            return Verdict(True, True)
        others = [j for j, share in enumerate(self.filled_share) if share >= FILLED and j != label and j not in numbers]
        alone = last and self.rows >= 2 and filled <= set(numbers) | {label} and len(others) >= MIN_OTHER_COLUMNS
        return Verdict(alone, False, True)

    def after_total(self) -> None:
        self.part, self.part_rows = [0.0] * len(self.part), 0


def label_column(values: Sequence[Optional[str]], above: Sequence[Optional[str]] = ()) -> Optional[int]:
    """The place of the label: the first cell that is filled. Before “North Total” the names of larger groups may stand, if the row above
    has them too."""
    for j, v in enumerate(values):
        if v is not None and (said := str(v).strip()):
            if name_in(said) is not None:
                return j
            if j >= len(above) or plain(above[j]) != plain(said):
                return None
    return None
