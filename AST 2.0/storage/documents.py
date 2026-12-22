"""
documents.py - each user's indexed documents in the accounts database. The index itself is in files in the user's own folder
(rag/index_files.py), the uploaded file stays in the user's uploads folder (local_store.py).

One row per user, file SHA-256 and file type: indexing the same file again finds the row and uses its index. The row is
also the record of its indexing job: 'indexing' with the time it started. A stop of the backend leaves such a row
behind; the next start marks it 'interrupted' (mark_interrupted), and the page offers to index the file again. A document that
was indexed before stays 'ready' then: index_id still names its earlier index, because it is only changed by finish().

The personal-data report and the tables found in the document are kept with it, so opening it later scans nothing and
asks no model.

Every query names the owner, and the database's row rules stand behind that (storage/migrations/0003).
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Optional

from storage import database, datasets, local_store

LIST_LIMIT = 500
INTERRUPTED = "Indexing was interrupted because the app was restarted. Index the document again to use it."
FAILED = "This document could not be indexed. Please try again."


@dataclass(frozen=True)
class Document:
    id: uuid.UUID
    name: str
    file_sha256: str
    file_type: str
    status: str                       # indexing, ready, failed, interrupted
    chunk_count: Optional[int]
    word_count: Optional[int]
    char_count: Optional[int]
    pii_report: Optional[dict]
    tables: Optional[list]
    created_at: datetime
    started_at: Optional[datetime]
    indexed_at: Optional[datetime]    # when its current index was built; changes only when it is built again
    error: Optional[str]
    index_id: Optional[uuid.UUID]     # of its current index; None: never indexed, or its old index was not brought over yet

    @property
    def url(self) -> str:
        """The upload it was indexed from, in its owner's folder."""
        return local_store.SCHEME + local_store.content_id(self.file_sha256)

    @property
    def index(self) -> str:
        """The name of its current index in its owner's folder (rag/index_files.py). Names nothing when there is none."""
        return f"{self.id.hex}/{self.index_id.hex if self.index_id else ''}"

    @property
    def personal_data(self) -> Optional[str]:
        """none, medium or high; None when no report could be made."""
        return (self.pii_report or {}).get("risk")


def file_type(name: str) -> str:
    """The ending decides how a document is read, so the same bytes as .txt and as .md are two documents."""
    return os.path.splitext(str(name))[1].lower().lstrip(".")[:10]


def clean_name(name: str) -> str:
    text = "".join(c for c in str(name or "") if c.isprintable()).strip()[:200].strip()
    return text or "document"


_COLUMNS = ("id, name, file_sha256, file_type, status, chunk_count, word_count, char_count, pii_report, tables, created_at, "
            "started_at, indexed_at, error, index_id")


def _document(row) -> Document:
    return Document(*row)


def _uuid(text) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(text))
    except ValueError:
        return None


def claim(owner, sha256: str, name: str, again: bool, running: Callable[[str], bool]) -> tuple[Document, bool]:
    """(the document, whether this caller must index it now). Not when its job is running in this process, nor when it is
    ready and the user did not ask to index it again. A row left 'indexing' without a running job is indexed again."""
    with database.transaction(owner) as conn:
        conn.execute("INSERT INTO documents (user_id, name, file_sha256, file_type, status, started_at) VALUES (%s, %s, %s, %s, 'indexing', now()) "
                     "ON CONFLICT (user_id, file_sha256, file_type) DO NOTHING", (str(owner), clean_name(name), sha256, file_type(name)))
        doc = _document(conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE user_id = %s AND file_sha256 = %s AND file_type = %s FOR UPDATE",
                                     (str(owner), sha256, file_type(name))).fetchone())
        if doc.status == "indexing" and running(str(doc.id)):
            return doc, False
        if doc.status == "ready" and not again:
            if doc.name != clean_name(name):
                conn.execute("UPDATE documents SET name = %s WHERE id = %s AND user_id = %s", (clean_name(name), doc.id, str(owner)))
            return doc, False
        conn.execute("UPDATE documents SET status = 'indexing', started_at = now(), error = NULL, name = %s WHERE id = %s AND user_id = %s",
                     (clean_name(name), doc.id, str(owner)))
        return doc, True


def finish(owner, doc_id: uuid.UUID, result: dict, tables: list, index_id: uuid.UUID) -> tuple[Optional[Document], Optional[str]]:
    """Records a finished index and switches the document to it: (the document, the name of the index it had before).
    (None, None) when the row is no longer this job's (another run took it over)."""
    with database.transaction(owner) as conn:
        before = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE id = %s AND user_id = %s FOR UPDATE", (doc_id, str(owner))).fetchone()
        row = conn.execute(f"UPDATE documents SET status = 'ready', chunk_count = %s, word_count = %s, char_count = %s, pii_report = %s, tables = %s, "
                           f"indexed_at = clock_timestamp(), error = NULL, index_id = %s WHERE id = %s AND user_id = %s AND status = 'indexing' RETURNING {_COLUMNS}",
                           (result.get("chunk_count"), result.get("word_count"), result.get("char_count"),
                            json.dumps(result.get("piiReport")) if result.get("piiReport") is not None else None, json.dumps(tables),
                            index_id, doc_id, str(owner))).fetchone()
    if not row:
        return None, None
    before = _document(before)
    return _document(row), before.index if before.index_id else None


def take_index(owner, doc_id: uuid.UUID, index_id: uuid.UUID, instead_of: Optional[uuid.UUID]) -> bool:
    """Switches a ready document to a copy of the index it has. False when it was deleted or indexed again meanwhile."""
    with database.transaction(owner) as conn:
        return conn.execute("UPDATE documents SET index_id = %s WHERE id = %s AND user_id = %s AND status = 'ready' AND index_id IS NOT DISTINCT FROM %s",
                            (index_id, doc_id, str(owner), instead_of)).rowcount == 1


def fail(owner, doc_id: uuid.UUID, error: str) -> None:
    """A document that had an index before goes on with it."""
    with database.transaction(owner) as conn:
        conn.execute("UPDATE documents SET status = CASE WHEN index_id IS NULL THEN 'failed' ELSE 'ready' END, "
                     "error = CASE WHEN index_id IS NULL THEN %s END WHERE id = %s AND user_id = %s AND status = 'indexing'",
                     (str(error or FAILED)[:500], doc_id, str(owner)))


def mark_interrupted(owner, before: datetime) -> int:
    """Jobs that were running when the backend stopped: they will never finish. Only those started before `before`, this
    process's start, so a job started meanwhile is left alone. A document that had an index before goes on with it."""
    with database.transaction(owner) as conn:
        return conn.execute("UPDATE documents SET status = CASE WHEN index_id IS NULL THEN 'interrupted' ELSE 'ready' END WHERE user_id = %s AND status = 'indexing' AND started_at < %s",
                            (str(owner), before)).rowcount


def get(owner, document_id) -> Optional[Document]:
    """None for an id that never existed, for somebody else's and for something that is no id at all."""
    wanted = _uuid(document_id)
    if wanted is None:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE id = %s AND user_id = %s", (wanted, str(owner))).fetchone()
    return _document(row) if row else None


def match_tables(docs: list[Document], tables: list[datasets.Dataset]) -> dict[uuid.UUID, list[datasets.Dataset]]:
    """Which of the user's `tables` (datasets taken from documents) each document lists, by the document's id. A table that
    several documents list is under each of them."""
    by_name = {(local_store.content_id(d.file_sha256), d.name): d for d in tables}
    by_file: dict[str, list[datasets.Dataset]] = {}
    for d in tables:
        by_file.setdefault(local_store.content_id(d.file_sha256), []).append(d)
    out = {}
    for doc in docs:
        members = out[doc.id] = []
        for t in doc.tables or []:
            file = (t.get("url") or "")[len(local_store.SCHEME):]
            found = by_name.get((file, t.get("name") or f"{t.get('title', '')}.csv"))
            if found is None and len(by_file.get(file, [])) == 1:
                found = by_file[file][0]           # renamed since
            if found is not None and found not in members:
                members.append(found)
    return out


def forget_table(conn, owner, docs: list[Document], tables: list[datasets.Dataset], gone: datasets.Dataset) -> None:
    """A deleted table is also taken off the lists of the documents it came from, with its first rows. In the caller's transaction."""
    for doc in docs:
        kept = [t for t in doc.tables or [] if gone not in match_tables([replace(doc, tables=[t])], tables)[doc.id]]
        if len(kept) != len(doc.tables or []):
            conn.execute("UPDATE documents SET tables = %s WHERE id = %s AND user_id = %s", (json.dumps(kept), doc.id, str(owner)))


def list_all(owner, search: str = "", limit: Optional[int] = LIST_LIMIT) -> tuple[list[Document], int]:
    """(this user's documents with the newest first, how many match)."""
    where = " FROM documents WHERE user_id = %s AND position(lower(%s) IN lower(name)) > 0"
    values = (str(owner), "".join(c for c in search if c.isprintable()).strip()[:200])
    with database.transaction(owner) as conn:
        total = conn.execute("SELECT count(*)" + where, values).fetchone()[0]
        rows = conn.execute(f"SELECT {_COLUMNS}" + where + " ORDER BY created_at DESC, id LIMIT %s", (*values, limit)).fetchall()
    return [_document(r) for r in rows], total
