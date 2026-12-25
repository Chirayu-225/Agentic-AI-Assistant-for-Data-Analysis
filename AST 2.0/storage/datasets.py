"""
datasets.py - the record of each user's files in the accounts database, beside the files themselves (local_store.py).

A dataset is one file under one name: uploading the same file again finds the one that is there. Its versions are in
versions.py. A file is written first and recorded second. A stop between the two leaves a file nobody has a record of;
sweep() removes it at the next start. The other way round, a record could promise a file that does not exist.

Every query names the owner, and the database's row rules stand behind that (storage/migrations/0003).
"""
from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from storage import database, in_use, local_store, saved, text_files, versions

SOURCES = ("upload", "drive", "mysql", "postgres", "document_table", "join")
GRACE_SECONDS = 3600            # an upload of another running copy of the app may still be on its way
LIST_LIMIT = 500
_DOCUMENTS = r"\.(pdf|docx|txt|md)$"      # read on the Documents tab, not as tables; they get a list of their own later


class RenameRefused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Dataset:
    id: uuid.UUID
    name: str
    file_sha256: str
    bytes: int
    source: str
    created_at: datetime
    version: Optional[versions.Version]          # the current one; None until the file was read for the first time
    version_count: int
    agent_since: Optional[datetime]              # when the Data Quality Agent first changed it, None if it never did

    @property
    def url(self) -> str:
        return local_store.SCHEME + local_store.content_id(self.file_sha256)


NOT_ANY_MORE = "Your role in this workspace was changed meanwhile, so nothing was saved."


def clean_name(name: str) -> str:
    text = "".join(c for c in str(name or "") if c.isprintable()).strip()[:200].strip()
    return text or "upload"


def record(owner, sha256: str, name: str, size: int, source: str, origin: Optional[uuid.UUID] = None, made_from: Optional[tuple] = None) -> None:
    """The same file under the same name is one dataset, however often it is uploaded. `origin` is the saved join result it was
    made from, `made_from` (the ids of the datasets behind that, whether one is about people), see migration 0041."""
    with database.transaction(owner) as conn:
        conn.execute("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source, origin_result_id) VALUES (%s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (workspace_id, file_sha256, name) DO NOTHING", (str(owner), clean_name(name), sha256, size, source, origin))
        if made_from is not None:
            conn.execute("SELECT ast_made_from(%s, %s, %s::uuid[], %s)", (sha256, clean_name(name), list(made_from[0]), made_from[1]))


def put_in_place(owner, writer: local_store.UploadWriter, name: str, source: str, origin: Optional[uuid.UUID] = None, made_from: Optional[tuple] = None) -> str:
    """The written file under its final name, and its record; returns its address."""
    import psycopg
    with local_store.lock(owner):
        if text_files.is_text_name(clean_name(name)):
            writer.make_text()
        url = writer.finish()
        try:
            record(owner, writer.sha256, name, writer.size, source, origin, made_from)
        except psycopg.errors.ForeignKeyViolation:          # the workspace was deleted meanwhile, or the join result it is made from
            local_store.remove_unrecorded(url, owner, recorded(owner))
            raise in_use.BeingDeleted() from None
        except psycopg.errors.InsufficientPrivilege:        # this person was removed meanwhile, or may only look now
            local_store.remove_unrecorded(url, owner, recorded(owner))
            raise in_use.BeingDeleted(NOT_ANY_MORE) from None
        if not local_store.exists(url, owner):          # the lock was lost, and a deletion came in between
            raise database.DatabaseUnavailable("a file was removed while it was being recorded")
    return url


def save(owner, data: bytes, name: str, source: str, shape: Optional[tuple[int, int]] = None, origin: Optional[uuid.UUID] = None, made_from: Optional[tuple] = None) -> str:
    """Stores bytes that did not come through POST /upload (an import, a join result) as a dataset; returns its address.
    `shape` is (rows, columns) when the caller knows it."""
    writer = local_store.UploadWriter(owner)
    writer.write(data)
    url = put_in_place(owner, writer, name, source, origin, made_from)
    found = find(owner, url, clean_name(name)) if shape else None
    if found is not None and found.version is None:
        versions.record_original(owner, found.id, *shape)
    return url


_COLUMNS = ("d.id, d.name, d.file_sha256, d.bytes, d.source, d.created_at, "
            "(SELECT count(*) FROM dataset_versions n WHERE n.dataset_id = d.id AND n.workspace_id = d.workspace_id), "
            "(SELECT min(created_at) FROM dataset_versions a WHERE a.dataset_id = d.id AND a.workspace_id = d.workspace_id AND a.kind = 'agent'), "
            + versions.COLUMNS)
_FROM = " FROM datasets d LEFT JOIN dataset_versions v ON v.id = d.current_version_id AND v.workspace_id = d.workspace_id WHERE d.workspace_id = %s"


def _dataset(row) -> Dataset:
    count, agent, version = row[6], row[7], row[8:]
    return Dataset(*row[:6], version=versions.Version(*version) if version[0] else None, version_count=max(count, 1), agent_since=agent)


def find(owner, url: str, name: str) -> Optional[Dataset]:
    """The dataset an open page means: this file under this name, or after a rename the newest one with this file."""
    if not local_store.is_local_url(url):
        return None
    with database.transaction(owner) as conn:
        row = conn.execute("SELECT " + _COLUMNS + _FROM + " AND left(d.file_sha256, 32) = %s ORDER BY (d.name = %s) DESC, d.created_at DESC LIMIT 1",
                           (str(owner), url[len(local_store.SCHEME):], clean_name(name))).fetchone()
    return _dataset(row) if row else None


def get(owner, dataset_id: str) -> Optional[Dataset]:
    """None for an id that never existed, for somebody else's and for something that is no id at all."""
    try:
        wanted = uuid.UUID(str(dataset_id))
    except ValueError:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute("SELECT " + _COLUMNS + _FROM + " AND d.id = %s", (str(owner), wanted)).fetchone()
    return _dataset(row) if row else None


def list_all(owner, search: str = "", tables_of_documents: str = "include", limit: Optional[int] = LIST_LIMIT) -> tuple[list[Dataset], int]:
    """(this user's tables with the last changed first, how many there are). The documents themselves are left out.
    `tables_of_documents`: "include" the tables taken from documents, "exclude" them, or list "only" those."""
    where = " AND d.name !~* %s AND position(lower(%s) IN lower(d.name)) > 0"
    values = (str(owner), _DOCUMENTS, "".join(c for c in search if c.isprintable()).strip()[:200])
    if tables_of_documents in ("exclude", "only"):
        where += " AND d.source " + ("<>" if tables_of_documents == "exclude" else "=") + " 'document_table'"
    with database.transaction(owner) as conn:
        total = conn.execute("SELECT count(*)" + _FROM + where, values).fetchone()[0]
        rows = conn.execute("SELECT " + _COLUMNS + _FROM + where + " ORDER BY greatest(v.created_at, d.created_at) DESC, d.name LIMIT %s",
                            (*values, limit)).fetchall()
    return [_dataset(r) for r in rows], total


def files(owner) -> list[tuple[uuid.UUID, str, str]]:
    """(id, name, SHA-256 of the file) of every dataset, and of every uploaded document: those have a record here too, which no
    list of tables shows."""
    with database.transaction(owner) as conn:
        return conn.execute("SELECT id, name, file_sha256 FROM datasets WHERE workspace_id = %s ORDER BY name", (str(owner),)).fetchall()


def document_files(owner) -> list[tuple[uuid.UUID, str, str]]:
    """The records of the uploaded documents only."""
    return [f for f in files(owner) if re.search(_DOCUMENTS, f[1], re.I)]


def recorded(place) -> set[str]:
    """Every file that belongs to this workspace, as a path inside its folder: uploads/..., versions/..., results/... and index/...
    For work that no person asked for, such as finishing a deletion."""
    with database.transaction() as conn:
        return {r[0] for r in conn.execute("SELECT path FROM ast_recorded_files(%s)", (str(place),)).fetchall()}


def rename(owner, dataset: Dataset, name: str) -> str:
    """The new name. The ending (.csv, .xlsx) stays, because it decides how the file is read."""
    import psycopg
    if not "".join(c for c in str(name or "") if c.isprintable()).strip():
        raise RenameRefused("Type a name for this dataset.")
    ending = re.search(r"\.[A-Za-z0-9]{1,8}$", dataset.name)
    new = clean_name(name)
    if ending and not new.lower().endswith(ending[0].lower()):
        new = new[:200 - len(ending[0])].rstrip() + ending[0]
    try:
        with database.transaction(owner) as conn:
            changed = conn.execute("UPDATE datasets SET name = %s WHERE id = %s AND workspace_id = %s", (new, dataset.id, str(owner))).rowcount
    except psycopg.errors.UniqueViolation:
        raise RenameRefused("You already have this file under that name.") from None
    if not changed:                     # deleted meanwhile, or the row rules said no
        raise RenameRefused("This dataset could not be renamed. Reload the page to see your list.")
    return new


def sweep(is_known: Callable[[str], bool]) -> int:
    """Removes files that were never recorded and unfinished ones: uploads, versions and the tables of join results. Returns how many.

    Only for workspaces this database knows: pointed at another, empty database the app must not delete anyone's files."""
    removed, before = 0, time.time() - GRACE_SECONDS
    for place in list(local_store.places_on_disk()):
        if not is_known(place):
            continue
        known = recorded(place)
        for kind, folder, ending in (("uploads", local_store.upload_dir(place), ".bin"), ("versions", versions.folder(place), versions.ENDING),
                                     ("results", saved.folder(place), versions.ENDING)):
            for name in os.listdir(folder) if os.path.isdir(folder) else []:
                path = os.path.join(folder, name)
                try:
                    if f"{kind}/{name}" not in known and name.endswith((ending, local_store.PART)) and os.path.getmtime(path) < before:
                        os.remove(path)
                        removed += 1
                except OSError as e:
                    print(f"[datasets] could not remove an unrecorded file: {type(e).__name__}", flush=True)
    return removed
