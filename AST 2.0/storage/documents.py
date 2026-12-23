"""
documents.py - each user's indexed documents in the accounts database. The index itself is in files in the user's own folder
(rag/index_files.py), the uploaded file stays in the user's uploads folder (local_store.py).

One row per user, file SHA-256 and file type: indexing the same file again finds the row and uses its index. While it is
'indexing' there is a job for it that waits or runs (job_queue.py); both are changed in one transaction, the document's row
first. A document that was indexed before can be asked about meanwhile, and is 'ready' again when the job fails: index_id still names
its earlier index, because it is only changed by finish().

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
from typing import Optional

from storage import database, datasets, job_queue, local_store

LIST_LIMIT = 500
INTERRUPTED = "Indexing was interrupted because the app was restarted. Index the document again to use it."
CANCELLED = "Indexing was cancelled. Index the document again to use it."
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


def claim(owner, sha256: str, name: str, again: bool, here: bool = False) -> tuple[Document, Optional[job_queue.Job]]:
    """(the document, the job that was made to index it now). No job when one is waiting or running already, nor when the
    document is ready and the user did not ask to index it again. `here`: the caller does the job, not a worker. Raises
    job_queue.TooMany, and then nothing was recorded."""
    with database.transaction(owner) as conn:
        conn.execute("INSERT INTO documents (workspace_id, name, file_sha256, file_type, status, started_at) VALUES (%s, %s, %s, %s, 'indexing', now()) "
                     "ON CONFLICT (workspace_id, file_sha256, file_type) DO NOTHING", (str(owner), clean_name(name), sha256, file_type(name)))
        doc = _document(conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE workspace_id = %s AND file_sha256 = %s AND file_type = %s FOR UPDATE",
                                     (str(owner), sha256, file_type(name))).fetchone())
        if job_queue.is_open(conn, owner, doc.id):
            return doc, None
        if doc.status == "ready" and not again:
            if doc.name != clean_name(name):
                # The name of a colleague's document stays, whatever name the same file is sent under
                conn.execute("UPDATE documents SET name = %s WHERE id = %s AND workspace_id = %s AND created_by = ast_current_user()", (clean_name(name), doc.id, str(owner)))
            return doc, None
        conn.execute("UPDATE documents SET status = 'indexing', started_at = now(), error = NULL, name = CASE WHEN created_by = ast_current_user() THEN %s ELSE name END "
                     "WHERE id = %s AND workspace_id = %s",
                     (clean_name(name), doc.id, str(owner)))
        job = job_queue.add(conn, owner, job_queue.INDEX, doc.id, here=here)
    if not here:
        job_queue.wake_workers()
    return doc, job


def finish(job: job_queue.Job, result: dict, tables: list, index_id: uuid.UUID) -> tuple[Optional[Document], Optional[str]]:
    """Ends the job, records its index and switches the document to it: (the document, the name of the index it had before).
    (None, None) when the job is not this attempt's any more: cancelled, deleted, or another worker has it."""
    with database.transaction(job.owner) as conn:
        before = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE id = %s AND workspace_id = %s FOR UPDATE", (job.document_id, job.owner)).fetchone()
        if before is None or not job_queue.end(conn, job, "done"):
            return None, None
        row = conn.execute(f"UPDATE documents SET status = 'ready', chunk_count = %s, word_count = %s, char_count = %s, pii_report = %s, tables = %s, "
                           f"indexed_at = clock_timestamp(), error = NULL, index_id = %s WHERE id = %s AND workspace_id = %s RETURNING {_COLUMNS}",
                           (result.get("chunk_count"), result.get("word_count"), result.get("char_count"),
                            json.dumps(result.get("piiReport")) if result.get("piiReport") is not None else None, json.dumps(tables),
                            index_id, job.document_id, job.owner)).fetchone()
    before = _document(before)
    return _document(row), before.index if before.index_id else None


def take_index(owner, doc_id: uuid.UUID, index_id: uuid.UUID, instead_of: Optional[uuid.UUID]) -> bool:
    """Switches a ready document to a copy of the index it has. False when it was deleted or indexed again meanwhile."""
    with database.transaction(owner) as conn:
        return conn.execute("UPDATE documents SET index_id = %s WHERE id = %s AND workspace_id = %s AND status = 'ready' AND index_id IS NOT DISTINCT FROM %s",
                            (index_id, doc_id, str(owner), instead_of)).rowcount == 1


_ENDED = "UPDATE documents SET status = CASE WHEN index_id IS NULL THEN %s ELSE 'ready' END, error = %s WHERE id = %s AND workspace_id = %s"


def fail(job: job_queue.Job, error: str) -> bool:
    """A document that had an index before goes on with it; why it could not be indexed again is kept too. False when the job is
    not this attempt's any more."""
    with database.transaction(job.owner) as conn:
        conn.execute("SELECT 1 FROM documents WHERE id = %s AND workspace_id = %s FOR UPDATE", (job.document_id, job.owner))
        if not job_queue.end(conn, job, "failed"):
            return False
        conn.execute(_ENDED, ("failed", str(error or FAILED)[:500], job.document_id, job.owner))
    return True


def cancel(owner, doc_id: uuid.UUID) -> bool:
    """Its user does not want it indexed now. False when there is no waiting or running job: it has just ended, say."""
    with database.transaction(owner) as conn:
        conn.execute("SELECT 1 FROM documents WHERE id = %s AND workspace_id = %s FOR UPDATE", (doc_id, str(owner)))
        if not job_queue.cancel(conn, owner, doc_id):
            return False
        conn.execute(_ENDED, ("interrupted", CANCELLED, doc_id, str(owner)))
    return True


def get(owner, document_id) -> Optional[Document]:
    """None for an id that never existed, for somebody else's and for something that is no id at all."""
    wanted = _uuid(document_id)
    if wanted is None:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE id = %s AND workspace_id = %s", (wanted, str(owner))).fetchone()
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
            conn.execute("UPDATE documents SET tables = %s WHERE id = %s AND workspace_id = %s", (json.dumps(kept), doc.id, str(owner)))


def list_all(owner, search: str = "", limit: Optional[int] = LIST_LIMIT) -> tuple[list[Document], int]:
    """(this user's documents with the newest first, how many match)."""
    where = " FROM documents WHERE workspace_id = %s AND position(lower(%s) IN lower(name)) > 0"
    values = (str(owner), "".join(c for c in search if c.isprintable()).strip()[:200])
    with database.transaction(owner) as conn:
        total = conn.execute("SELECT count(*)" + where, values).fetchone()[0]
        rows = conn.execute(f"SELECT {_COLUMNS}" + where + " ORDER BY created_at DESC, id LIMIT %s", (*values, limit)).fetchall()
    return [_document(r) for r in rows], total
