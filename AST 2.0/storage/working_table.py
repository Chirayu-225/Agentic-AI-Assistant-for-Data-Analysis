"""
working_table.py - the table a user's questions and cleaning steps work on: the current version of a dataset.

It is kept in memory for a while (session_cache.py) and read back from the saved version when it is not there, after half an
hour or after a restart. Another process may have made a newer version, such as a worker that ran the Data Quality Agent, so what
is in memory is used only while it is the current version. A cleaning step hands its result to put(), which saves it as a new version first: if that fails, the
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


def version_of(owner: str, name: str) -> Optional[str]:
    """The id of the version a dataset is on, or None while it is the original file, and for a plain address."""
    dataset_id = _dataset_of(name) if name else None
    version = versions.current(owner, dataset_id) if owner and dataset_id else None
    return str(version.id) if version is not None and not version.is_original else None


def get(owner: str, name: str) -> Optional[session_cache.CachedFile]:
    """The table cleaning left, or None when the dataset is still the original file: then read and rule-clean that.
    Raises versions.Damaged when the saved version was altered."""
    hit = session_cache.get(owner, name) if owner and name else None
    dataset_id = _dataset_of(name) if name else None
    if not owner or dataset_id is None:
        return hit
    version = versions.current(owner, dataset_id)
    now = str(version.id) if version is not None and not version.is_original else None
    if hit is not None and hit.version == now:
        return hit
    if now is None:
        return None
    session_cache.put(owner, name, "", b"", versions.load(owner, version), now)
    return session_cache.get(owner, name)


def put(owner: str, name: str, filename: str, content: bytes, df: pd.DataFrame, kind: str, from_original: bool = False) -> None:
    """Keeps the result of a cleaning step: for good when the key names a dataset, then in memory."""
    version = None
    if _dataset_of(name) is not None:
        version = str(versions.add(owner, _dataset_of(name), df, kind, from_original))
    session_cache.put(owner, name, filename, content, df, version)
