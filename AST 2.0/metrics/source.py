"""
source.py - the table that metrics are computed from: the current version of a dataset, as the questions about it see it.

    read(space, dataset)     the table. Raises NotReadable, with a sentence for the user, and versions.Damaged for a changed file

A version is checked against its SHA-256 when it is read. Files over 50 MB are not used: they are not loaded as a whole, so there would
be no second computation (question 3 of docs/design/phase-2.md).
"""
from __future__ import annotations

import pandas as pd

from analysis.analysis_service import table_or_sample
from ingestion import workbook
from storage import datasets, local_store, versions

MOST_BYTES = 50 * 1024 * 1024
TOO_LARGE = "This file is larger than 50 MB. Regular tables and metrics can use files up to 50 MB."


class NotReadable(RuntimeError):
    """str(e) is written for the user."""


def read(space, dataset: datasets.Dataset) -> pd.DataFrame:
    if dataset.bytes > MOST_BYTES:
        raise NotReadable(TOO_LARGE)
    if dataset.version is not None and not dataset.version.is_original:
        return versions.load(space, dataset.version)
    data = local_store.load(dataset.url, space)
    if data is None:
        raise NotReadable("The stored file of this dataset is missing or was changed outside the app. Upload it again.")
    try:
        table, sample = table_or_sample(data, dataset.name)
    except Exception as e:  # noqa: BLE001 - whatever the reader cannot do with this file
        print(f"[metrics] a file could not be read: {type(e).__name__}", flush=True)
        raise NotReadable(workbook.reason(e, "This file could not be read as a table.")) from None
    if sample:
        raise NotReadable(TOO_LARGE)
    return table
