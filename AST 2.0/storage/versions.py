"""
versions.py - every state of a dataset that cleaning has produced, kept for good.

Version 1 is the file exactly as it came. Each change (the Data Quality Agent, a fill, a divide by 1000, removed repeats)
writes a new table to data/users/<user id>/versions/<version id>.parquet and makes it the current one. Nothing is ever
written over: the database refuses to change a recorded version, and rows leave only through the functions that erase a whole
dataset for its owner (storage/migrations/0004).

  written   under a temporary name, flushed to disk, renamed, and only then recorded. datasets.sweep() removes what a stop in
            between left behind, so a version is either complete or not there
  read      only after the file's SHA-256 was compared with the recorded one. A file that was altered is refused, in words
            the user can act on, and never silently replaced by another state of the data

The table comes back as it was: its values, types, column names and row numbers, which the audit trail needs.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import hashlib
import io
import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd

from storage import checks, database, in_use, local_store

ORIGINAL = "upload"
ENDING = ".parquet"
ANY = object()
WORDS = {ORIGINAL: "Original file", "agent": "Data Quality Agent", "fill": "Blanks filled", "scale": "Values divided by 1000",
         "duplicates": "Repeated rows removed", "cleaning": "Cleaned"}


class Damaged(RuntimeError):
    """The stored table is not what was recorded. str(e) is written for the user."""

    def __init__(self, number: int):
        super().__init__(f"Version {number} of this dataset was changed or damaged outside the app, so it is not used. "
                         "Go back to an earlier version, or to the file as it was uploaded: open the file and choose “Look at the cleaning”.")


class Gone(LookupError):
    """The dataset is not there (any more), or is not this user's. str(e) is written for the user."""


class Refused(Exception):
    """What was to be saved together with the version is not wanted any more (add(also=...))."""


@dataclass(frozen=True)
class Version:
    id: uuid.UUID
    dataset_id: uuid.UUID
    number: int
    parent_id: Optional[uuid.UUID]
    kind: str
    sha256: str
    rows: Optional[int]
    columns: Optional[int]
    path: str
    created_at: dt.datetime

    @property
    def is_original(self) -> bool:
        return self.kind == ORIGINAL

    @property
    def words(self) -> str:
        return WORDS.get(self.kind, "Changed")


COLUMNS = "v.id, v.dataset_id, v.version_no, v.parent_version_id, v.kind, v.content_sha256, v.row_count, v.col_count, v.file_path, v.created_at"


def folder(owner) -> str:
    return os.path.join(local_store.user_dir(owner), "versions")


# ── the file ─────────────────────────────────────────────────────────────────

_KINDS = {bool: "b", int: "i", float: "f", str: "s"}
_AS_TEXT = {"t": dt.datetime, "d": dt.date, "c": dt.time, "n": decimal.Decimal}
_READ = {"b": bool, "i": int, "f": float, "s": str, "t": pd.Timestamp, "d": dt.date.fromisoformat, "c": dt.time.fromisoformat, "n": decimal.Decimal}


def _pack(value) -> Optional[str]:
    """One cell of a column that mixes kinds (numbers and text, say), which Parquet cannot hold as it is."""
    if hasattr(value, "item"):
        value = value.item()
    if type(value) in _KINDS:
        return json.dumps([_KINDS[type(value)], value])
    if value is None or value is pd.NaT or value is pd.NA:
        return None
    for tag, cls in _AS_TEXT.items():
        if isinstance(value, cls):
            return json.dumps([tag, value.isoformat() if hasattr(value, "isoformat") else str(value)])
    return json.dumps(["s", str(value)])


def _unpack(text):
    if text is None or text != text:
        return None
    tag, value = json.loads(text)
    return _READ[tag](value)


def _write(df: pd.DataFrame, out) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    plain = df.copy(deep=False)
    plain.attrs = {}
    ours = df.attrs.get("cleaning")                               # JSON text: the digest of the list of operations, and which rows of the file are not there
    names = [c if isinstance(c, (str, int)) else str(c) for c in df.columns]
    plain.columns = [f"c{i}" for i in range(len(names))]          # names may repeat or be numbers: they travel beside the table
    packed, mixed = [], []
    for i, c in enumerate(plain.columns):
        if plain[c].dtype == object:
            mixed.append(i)
            try:
                pa.array(plain[c], from_pandas=True)
                whole = {type(v) for v in plain[c] if v is not None and v == v}
                if len(whole) <= 1 and whole <= {str, bool}:
                    continue
            except (pa.ArrowException, TypeError, ValueError, OverflowError):
                pass
            plain[c] = pd.Series([_pack(v) for v in plain[c]], index=plain.index, dtype=object)
            packed.append(i)
    table = pa.Table.from_pandas(plain)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}), b"ast": json.dumps({"names": names, "packed": packed, "objects": mixed, **({"cleaning": ours} if ours else {})}).encode()})
    pq.write_table(table, out, compression="zstd")


def _read(data: bytes) -> pd.DataFrame:
    import pyarrow.parquet as pq
    table = pq.read_table(io.BytesIO(data))
    ours = json.loads(table.schema.metadata[b"ast"])
    df = table.to_pandas()
    for i in ours["packed"]:
        df[f"c{i}"] = pd.Series([_unpack(v) for v in df[f"c{i}"]], index=df.index, dtype=object)
    for i in ours["objects"]:
        df[f"c{i}"] = df[f"c{i}"].astype(object)
    df.columns = ours["names"]
    df.attrs = {"cleaning": ours["cleaning"]} if ours.get("cleaning") else {}
    return df


write_table = _write            # for the process that cleans a large file


@dataclass(frozen=True)
class Written:
    """A table that another process wrote with write_table(). add() takes the file."""
    path: str
    rows: int
    columns: int

    def move_to(self, where: str, name: uuid.UUID) -> str:
        with open(self.path, "rb") as fh:
            sha = hashlib.file_digest(fh, "sha256").hexdigest()
        os.rename(self.path, os.path.join(where, f"{name}{ENDING}"))
        return sha


def store_table(where: str, name: uuid.UUID, df: pd.DataFrame) -> str:
    """Writes the table for good, as <where>/<name>.parquet, and returns the file's SHA-256. Also for join results (saved.py)."""
    os.makedirs(where, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="v_", suffix=local_store.PART, dir=where)
    try:
        with os.fdopen(fd, "w+b") as fh:
            _write(df, fh)
            fh.flush()
            os.fsync(fh.fileno())
            fh.seek(0)
            sha = hashlib.file_digest(fh, "sha256").hexdigest()
        os.rename(temporary, os.path.join(where, f"{name}{ENDING}"))       # never over a file that is there
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise
    return sha


def read_table(path: str, sha256: str) -> Optional[pd.DataFrame]:
    """The table as it was stored, or None when the file is missing or is not the one that was recorded."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        data = b""
    if hashlib.sha256(data).hexdigest() != sha256:
        print("[files] a stored table does not match its recorded SHA-256, so it is not used", flush=True)
        return None
    return _read(data)


def load(owner, version: Version) -> pd.DataFrame:
    """The table as it was saved, or Damaged."""
    table = read_table(os.path.join(folder(owner), os.path.basename(version.path)), version.sha256)
    if table is None:
        raise Damaged(version.number)
    return table


# ── the record ───────────────────────────────────────────────────────────────

def record_original(owner, dataset_id, rows: Optional[int] = None, columns: Optional[int] = None) -> None:
    """Version 1, once the file was read and its size is known. Does nothing when it is there."""
    with database.transaction(owner) as conn:
        _first_and_current(conn, owner, dataset_id, rows, columns)


def _first_and_current(conn, owner, dataset_id, rows=None, columns=None) -> tuple[uuid.UUID, uuid.UUID]:
    """The ids of version 1, made now if need be, and of the current one. Holds the dataset for this transaction, so two
    changes at once take turns."""
    row = conn.execute("SELECT current_version_id, file_sha256 FROM datasets WHERE id = %s AND workspace_id = %s FOR UPDATE", (dataset_id, str(owner))).fetchone()
    if row is None:
        raise Gone("This dataset is not there any more, so nothing was changed.")
    now, file_sha = row
    if now is None:
        now = uuid.uuid4()
        path = f"{owner.folder}/uploads/{local_store.content_id(file_sha)}.bin"
        _insert(conn, owner, dataset_id, now, 1, None, ORIGINAL, file_sha, rows, columns, path)
        _make_current(conn, owner, dataset_id, now)
    first = conn.execute("SELECT id FROM dataset_versions WHERE dataset_id = %s AND workspace_id = %s AND version_no = 1", (dataset_id, str(owner))).fetchone()[0]
    return first, now


def _insert(conn, owner, dataset_id, version_id, number, parent, kind, sha, rows, columns, path) -> None:
    conn.execute("INSERT INTO dataset_versions (id, dataset_id, workspace_id, version_no, parent_version_id, kind, content_sha256, row_count, col_count, file_path) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                 (version_id, dataset_id, str(owner), number, parent, kind, sha, rows, columns, path))


def _make_current(conn, owner, dataset_id, version_id) -> None:
    conn.execute("UPDATE datasets SET current_version_id = %s WHERE id = %s AND workspace_id = %s", (version_id, dataset_id, str(owner)))


def add(owner, dataset_id, df: pd.DataFrame | Written, kind: str, from_original: bool = False, also: Callable = lambda conn: None,
        record: Callable = lambda conn, version_id: None, instead_of: object = ANY) -> uuid.UUID:
    """Saves `df` as a new version, makes it the current one and returns its id. It comes from the version before it, or from the original
    when the step started there. The same step with the same result again goes back to the version it made.
    `also(conn)` runs in the same transaction, after that: when it raises, there is no new version. So does `record(conn, version id)`, for
    what belongs to the version. `instead_of`: the id of the version this was made to replace, None for the original file. Refused when it is not the
    current one any more."""
    in_use.refuse_if_stopped(owner)
    version_id = uuid.uuid4()
    made = isinstance(df, Written)
    size = (df.rows, df.columns) if made else (len(df), len(df.columns))
    sha, path = df.move_to(folder(owner), version_id) if made else store_table(folder(owner), version_id, df), f"{owner.folder}/versions/{version_id}{ENDING}"
    try:
        with database.transaction(owner) as conn:
            first, now = _first_and_current(conn, owner, dataset_id)
            if instead_of is not ANY and now != (first if instead_of is None else instead_of):
                raise Refused("The cleaning of this data was changed meanwhile.")
            parent = first if from_original else now
            known = conn.execute("SELECT id FROM dataset_versions WHERE dataset_id = %s AND workspace_id = %s AND content_sha256 = %s AND kind = %s "
                                 "AND (parent_version_id = %s OR id = %s)", (dataset_id, str(owner), sha, kind, parent, now)).fetchone()
            if known is None:
                number = conn.execute("SELECT max(version_no) + 1 FROM dataset_versions WHERE dataset_id = %s AND workspace_id = %s", (dataset_id, str(owner))).fetchone()[0]
                _insert(conn, owner, dataset_id, version_id, number, parent, kind, sha, *size, path)
            else:
                _repair(owner, known[0], version_id, sha)
            now = known[0] if known else version_id
            record(conn, now)                                       # first: the database looks at it before the version becomes the current one
            _make_current(conn, owner, dataset_id, now)
            checks.soon(conn, owner, dataset_id=dataset_id)         # metrics of a regular table are computed from this
            also(conn)
    except (Gone, Refused):
        with contextlib.suppress(FileNotFoundError):        # it took the place of a lost file of the same content
            os.remove(os.path.join(folder(owner), f"{version_id}{ENDING}"))
        raise
    return known[0] if known else version_id
    # after any other error it is not certain whether the record was made: the file stays, and the next start decides


def use(owner, dataset_id, version_id, instead_of, also: Callable = lambda conn: None) -> None:
    """A version that is there becomes the current one, and `also(conn)` runs with it. Refused when `instead_of` is not the current one any more, Gone for another dataset's."""
    in_use.refuse_if_stopped(owner)
    with database.transaction(owner) as conn:
        _, now = _first_and_current(conn, owner, dataset_id)
        if now != instead_of:
            raise Refused("The cleaning of this data was changed meanwhile.")
        if conn.execute("SELECT 1 FROM dataset_versions WHERE id = %s AND dataset_id = %s AND workspace_id = %s", (version_id, dataset_id, str(owner))).fetchone() is None:
            raise Gone("That version is not there.")
        _make_current(conn, owner, dataset_id, version_id)
        checks.soon(conn, owner, dataset_id=dataset_id)
        also(conn)


def _repair(owner, known: uuid.UUID, same: uuid.UUID, sha: str) -> None:
    """The step gave exactly the content of a version that is recorded. Its file is kept, unless it was lost or damaged:
    then the new one, whose SHA-256 is the recorded one, takes its place."""
    there, new = (os.path.join(folder(owner), f"{i}{ENDING}") for i in (known, same))
    try:
        with open(there, "rb") as fh:
            whole = hashlib.file_digest(fh, "sha256").hexdigest() == sha
    except OSError:
        whole = False
    if whole:
        os.remove(new)
    else:
        os.replace(new, there)


def current(owner, dataset_id) -> Optional[Version]:
    with database.transaction(owner) as conn:
        row = conn.execute(f"SELECT {COLUMNS} FROM dataset_versions v JOIN datasets d ON d.current_version_id = v.id "
                           "WHERE d.id = %s AND d.workspace_id = %s AND v.workspace_id = %s", (dataset_id, str(owner), str(owner))).fetchone()
    return Version(*row) if row else None


def history(owner, dataset_id) -> list[Version]:
    """Every version, the first one first."""
    with database.transaction(owner) as conn:
        rows = conn.execute(f"SELECT {COLUMNS} FROM dataset_versions v WHERE v.dataset_id = %s AND v.workspace_id = %s ORDER BY v.version_no",
                            (dataset_id, str(owner))).fetchall()
    return [Version(*r) for r in rows]
