"""
working_table.py - the table a user's questions and cleaning steps work on: the current version of a dataset.

It is kept in memory for a while (session_cache.py) and read back from the saved version when it is not there, after half an
hour or after a restart. A cleaning step hands its result to put(), which saves it as a new version first: if that fails, the
step failed, and nothing is used that could be lost.

    key(url, dataset id)    names a dataset in memory. The services get it as their `file_url` and only pass it on.
                            A plain address without a dataset (tests, offline tools) is kept in memory only.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from storage import session_cache, versions


def key(url: str, dataset_id=None) -> str:
    return f"{url}#{dataset_id}" if dataset_id else url


def _dataset_of(name: str) -> Optional[str]:
    return name.partition("#")[2] or None


def get(owner: str, name: str) -> Optional[session_cache.CachedFile]:
    """The table cleaning left, or None when the dataset is still the original file: then read and rule-clean that.
    Raises versions.Damaged when the saved version was altered."""
    hit = session_cache.get(owner, name) if owner and name else None
    dataset_id = _dataset_of(name) if name else None
    if hit is not None or not owner or dataset_id is None:
        return hit
    version = versions.current(owner, dataset_id)
    if version is None or version.is_original:
        return None
    session_cache.put(owner, name, "", b"", versions.load(owner, version))
    return session_cache.get(owner, name)


def put(owner: str, name: str, filename: str, content: bytes, df: pd.DataFrame, kind: str, from_original: bool = False) -> None:
    """Keeps the result of a cleaning step: for good when the key names a dataset, then in memory."""
    if _dataset_of(name) is not None:
        versions.add(owner, _dataset_of(name), df, kind, from_original)
    session_cache.put(owner, name, filename, content, df)
