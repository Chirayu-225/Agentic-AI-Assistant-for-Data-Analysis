"""
datasets.py - the record of each user's files in the accounts database, beside the files themselves (local_store.py).

A file is written first and recorded second. A stop between the two leaves a file nobody has a record of; sweep() removes
it at the next start. The other way round, a record could promise a file that does not exist.
"""
from __future__ import annotations

import os
import time
from typing import Callable

from storage import database, local_store

SOURCES = ("upload", "drive", "mysql", "postgres", "document_table", "join")
GRACE_SECONDS = 3600            # an upload of another running copy of the app may still be on its way


def clean_name(name: str) -> str:
    text = "".join(c for c in str(name or "") if c.isprintable()).strip()[:200].strip()
    return text or "upload"


def record(owner, sha256: str, name: str, size: int, source: str) -> None:
    """The same file under the same name is one dataset, however often it is uploaded."""
    with database.transaction(owner) as conn:
        conn.execute("INSERT INTO datasets (user_id, name, file_sha256, bytes, source) VALUES (%s, %s, %s, %s, %s) "
                     "ON CONFLICT (user_id, file_sha256, name) DO NOTHING", (str(owner), clean_name(name), sha256, size, source))


def save(owner, data: bytes, name: str, source: str) -> str:
    """Stores bytes that did not come through POST /upload (an import, a join result) as a dataset; returns its address."""
    writer = local_store.UploadWriter(owner)
    writer.write(data)
    url = writer.finish()
    record(owner, writer.sha256, name, writer.size, source)
    return url


def sweep(is_user: Callable[[str], bool]) -> int:
    """Removes files that were never recorded and unfinished uploads. Returns how many.

    Only for users this database knows: pointed at another, empty database the app must not delete anyone's files."""
    removed, before = 0, time.time() - GRACE_SECONDS
    for owner in list(local_store.users_on_disk()):
        if not is_user(owner):
            continue
        with database.transaction(owner) as conn:
            known = {local_store.content_id(r[0]) + ".bin" for r in conn.execute("SELECT file_sha256 FROM datasets").fetchall()}
        folder = local_store.upload_dir(owner)
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            path = os.path.join(folder, name)
            try:
                if name not in known and name.endswith((".bin", local_store.PART)) and os.path.getmtime(path) < before:
                    os.remove(path)
                    removed += 1
            except OSError as e:
                print(f"[datasets] could not remove an unrecorded file: {type(e).__name__}", flush=True)
    return removed
