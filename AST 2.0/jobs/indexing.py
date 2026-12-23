"""
indexing.py - the job of indexing one document: read the upload, build its index under the 170 s limit, keep the tables found in
it, and record how it ended. The worker does it (jobs/worker.py); POST /rag/index does the same in the backend.

The document's record is switched to the new index last, in the same transaction that ends the job, and only if the job is still
this attempt's. Until then the document has its earlier index, or none.
"""
from __future__ import annotations

import base64
import uuid
from typing import Optional

from audit import audit_log
from jobs.lease import Lease, Lost
from rag import index_files
from rag.index_deadline import IndexingAbandoned, run_with_index_deadline
from rag.rag_service import index_document
from security.error_scrub import scrub_result
from storage import datasets, documents, in_use, local_store, owner as acting
from storage.job_queue import Job

FILE_GONE = "The uploaded file of this document is not there any more. Please upload it again."
_TABLE_FIELDS = ("title", "page", "row_count", "col_count", "preview")


def run(job: Job, lease: Lease, content: Optional[bytes] = None) -> Optional[documents.Document]:
    """The document with its new index, or None when it failed: why is recorded with the document. Raises BeingDeleted when the
    document or its user is being deleted, and Lost when the job was cancelled or given to another worker."""
    with in_use.working(job.owner, job.document_id), acting.acting_for(job.owner):
        doc = documents.get(job.owner, job.document_id)
        if doc is None:                 # deleted just before
            raise in_use.BeingDeleted()
        audit_log.bind(filename=doc.name[:80], document_id=str(doc.id))
        content = local_store.load(doc.url, job.owner) if content is None else content
        if content is None:
            _fail(job, FILE_GONE)
            return None
        return _index(job, lease, doc, content)


def _index(job: Job, lease: Lease, doc: documents.Document, content: bytes) -> Optional[documents.Document]:
    stopped = lambda: in_use.is_stopped(job.owner) or in_use.is_stopped(doc.id)

    def stage(*where) -> None:
        if stopped():
            raise IndexingAbandoned()
        lease.stage(*where)
    name = index_files.new_name(doc.id.hex)
    out = run_with_index_deadline(lambda: index_document(content, file_name(doc), job.owner, doc_id=name), on_stage=stage)
    try:
        if stopped():
            raise in_use.BeingDeleted()
        lease.confirm()
        if not out.get("success"):
            _fail(job, scrub_result(out).get("error"))
            return None
        record_scan(out)
        out = scrub_result(out)
        finished, before = documents.finish(job, out, keep_tables(job.owner, out, doc.name), uuid.UUID(name.split("/")[1]))
        if finished is None:
            raise Lost()
    except (in_use.BeingDeleted, Lost):
        index_files.remove(name, job.owner)
        raise
    # Removed only now. After any other error it is not certain which one is recorded: both stay, and a later start decides.
    if before:
        index_files.remove(before, job.owner)
    return finished


def _fail(job: Job, why: Optional[str]) -> None:
    if not documents.fail(job, why or documents.FAILED):
        raise Lost()


def file_name(doc: documents.Document) -> str:
    """The ending decides how a file is read. A very long name was cut before its ending."""
    return doc.name if documents.file_type(doc.name) == doc.file_type else f"{doc.name}.{doc.file_type}"


def record_scan(out: dict) -> None:
    """The level and the count of the personal-data report, never a value. The name of the file comes from bind()."""
    report = out.get("piiReport")
    if report:
        audit_log.record("pii_scan", source="document", risk=report.get("risk"), found=int(report.get("totalFound") or 0))


def table_name(document: str, number: int, page) -> str:
    """"<document name> - Table 2, page 3.csv": the name of a table taken from a document. The document's name is cut to fit
    the 200 letters a dataset name may have, never the ending."""
    tail = f" - Table {number}, page {page}.csv"
    return documents.clean_name(document)[:200 - len(tail)].rstrip() + tail


def keep_tables(user_id, out: dict, document: str) -> list:
    """Each table found in a PDF becomes a dataset of its own, named after its document, as an upload would; the document
    keeps their names and addresses. A second attempt finds those of the first and adds none twice."""
    kept = []
    for n, t in enumerate(out.get("tables") or [], start=1):
        name = table_name(document, n, t.get("page", n))
        try:
            url = datasets.save(user_id, base64.b64decode(t["csv_base64"]), name, "document_table")
        except Exception as e:      # one table that cannot be stored must not cost the user the others, or the document
            print(f"[rag] a table found in a document could not be stored: {type(e).__name__}", flush=True)
            continue
        kept.append({**{k: t[k] for k in _TABLE_FIELDS if k in t}, "name": name, "url": url})
    return kept
