"""
sending.py - the rules for the text that is being written for the AI right now.

    with rules(Rules(private, public, values, high)): ...     set by jobs/privacy.py, around every step that may ask the AI
    current()                                                 those rules, or None outside of such a step: then nothing is sent

What a prompt is made of asks here: which columns are private (pii_redaction.py), and whether values may be listed at all. Whether
the text may go is decided later, at the gate (llm/gate.py), with the policy as it is then.
"""
from __future__ import annotations

import contextlib
import contextvars
import re
from dataclasses import dataclass
from typing import Iterable, Optional


def key(name) -> str:
    """How a column is recognised again: cleaning may change the case and the spaces of its name."""
    return " ".join(str(name).replace("_", " ").split()).lower()


@dataclass(frozen=True)
class Rules:
    private: frozenset = frozenset()            # keys of columns that somebody marked
    public: frozenset = frozenset()             # ... or said were recognised wrongly
    values: bool = True                         # False at the level Strict: no value from a cell
    high: tuple = ()                            # the ids of the items whose report says high


_rules: contextvars.ContextVar[Optional[Rules]] = contextvars.ContextVar("ast_sending", default=None)


@contextlib.contextmanager
def rules(new: Rules):
    token = _rules.set(new)
    try:
        yield new
    finally:
        _rules.reset(token)


def current() -> Optional[Rules]:
    return _rules.get()


_BESIDE = re.compile(r"(.*\S)[_ ]+(?:original|currency)(?:[_ ]+[0-9]+)?", re.IGNORECASE | re.DOTALL)


def of_column(name) -> list:
    """The column itself, and the one whose texts or currencies the cleaning put into it: `pay_original` holds cells of `pay`."""
    out = [str(name)]
    while m := _BESIDE.fullmatch(out[-1].strip()):
        out.append(m[1])
    return out


def is_private(column) -> bool:
    now = _rules.get()
    return now is not None and any(key(c) in now.private for c in of_column(column))


def is_public(column) -> bool:
    now = _rules.get()
    return now is not None and any(key(c) in now.public for c in of_column(column)) and not is_private(column)


def values_allowed() -> bool:
    now = _rules.get()
    return now is None or now.values


def table_kinds() -> tuple[str, ...]:
    """What a description of a table contains now, in the words of llm/gate.py."""
    return ("columns", "values") if values_allowed() else ("columns",)


def marked(columns: Iterable) -> list:
    return [c for c in columns if is_private(c)]
