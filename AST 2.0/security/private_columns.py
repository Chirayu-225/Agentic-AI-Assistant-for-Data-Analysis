"""
private_columns.py - which columns of a table are about people.

    private_columns(table)      marked by somebody, named like personal data, or with personal data in the cells
    names_hash(name)            how such a column is remembered for newer data of a regular table (migration 0041)

Inside `with sending.rules(...)`, which knows what was marked.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from security import clean_text, sending
from security.pii_redaction import withheld_columns

_NUMBER_SAMPLE, _NUMBER_SHARE = 1000, 0.2


def _holds_personal_data(s: pd.Series) -> bool:
    if isinstance(s.dtype, pd.CategoricalDtype):
        s = pd.Series(s.cat.categories)
    s = s.dropna()
    if pd.api.types.is_bool_dtype(s.dtype) or pd.api.types.is_datetime64_any_dtype(s.dtype):
        return False
    if pd.api.types.is_numeric_dtype(s.dtype):              # a figure can look like a phone number by chance, so more of them are needed
        some = s.sample(_NUMBER_SAMPLE, random_state=42) if len(s) > _NUMBER_SAMPLE else s
        hits = sum(bool(clean_text.personal(str(int(v)) if float(v).is_integer() else str(v))) for v in some)
        return bool(hits) and hits >= len(some) * _NUMBER_SHARE
    return bool(clean_text.personal(" | ".join(str(v) for v in s.unique())))


def private_columns(table: pd.DataFrame) -> list:
    """Marked by somebody, named like personal data, or with personal data in the cells, unless an owner said that it is not private.
    Inside `with sending.rules(...)`, which knows what was marked."""
    held = set(withheld_columns(table.columns))
    held |= {c for c in table.columns if c not in held and not sending.is_public(c) and _holds_personal_data(table[c])}
    keys = {sending.key(c) for c in held}               # a text beside a private column is a cell of it
    return [c for c in table.columns if c in held or (not sending.is_public(c) and any(sending.key(n) in keys for n in sending.of_column(c)[1:]))]


def names_hash(name) -> str:
    """As ast_name_hash() in the database."""
    return hashlib.sha256(sending.key(name).encode("utf-8")).hexdigest()
