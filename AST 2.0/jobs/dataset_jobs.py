"""
dataset_jobs.py - Auto-Analyze, a long job about a dataset that calls the AI.

    report(job, lease)      ends with a saved report, as in the history; the job points to it
    agent(job, lease)       a job of the Data Quality Agent, which is gone: it ends with a sentence
    failed(job, exc)        why it could not be done, as the sentence the user sees

Nothing is changed before the work is done. Then the job is 'finishing': from there on it cannot be cancelled, and its result and
its end are recorded in one transaction, which asks whether the job is still this attempt's. Before every AI call the database is
asked the same, so a job that was cancelled, deleted or lost makes no further call.
"""
from __future__ import annotations

import contextlib
import uuid

from analysis.auto_analyze_service import run_auto_analyze
from jobs import ai_calls, dataset, privacy
from jobs.lease import Lease, Lost
from llm import resilience
from security.error_scrub import scrub_result
from storage import database, datasets, in_use, job_queue, local_store, owner as acting, saved, session_cache, versions
from storage.job_queue import Job

FILE_GONE = "The file of this dataset is not there any more. Please upload it again."
NO_AGENT = "The Data Quality Agent is not part of the app any more. The cleaning page of this dataset shows what was found in it. Your data was not changed."
FAILED = "This could not be finished because of a problem on our side. Please try again."


@contextlib.contextmanager
def _opened(job: Job, lease: Lease):
    """(the dataset, the bytes of its file or None), while this process may work for its user."""
    with in_use.working(job.owner), acting.acting_for(job.owner), ai_calls.asking(lease.before_ai_call):
        found = datasets.get(job.owner, job.dataset_id)
        if found is None:               # deleted just before
            raise Lost()
        lease.at("reading")
        try:
            this = dataset.Open(job.owner, found.url, found.name, found)
            with privacy.about(job.owner, [this]):
                yield this, local_store.load(found.url, job.owner)
        except versions.Gone:           # deleted while the job was at it
            raise Lost() from None
        finally:
            session_cache.forget(job.owner)     # a worker is not asked about the same table again soon


def _ask(fn, kind: str) -> dict:
    """Inside its time limit. A spent limit or budget is an answer too, with a sentence of its own."""
    try:
        return scrub_result(resilience.run_with_deadline(fn, kind))
    except resilience.UserFacingError as e:
        return {"success": False, "error": str(e)}


def _pack(out: dict, version=None) -> bytes:
    """`version`: the one the dataset is on now. The page shows an answer again only while that has not changed."""
    return saved.pack({"version": str(version) if version else None}, dataset.as_text(out))


def _end(conn, job: Job, status: str, **answer) -> None:
    if not job_queue.end(conn, job, status, **answer):
        raise Lost()


def _version(conn, job: Job):
    row = conn.execute("SELECT v.id FROM datasets d JOIN dataset_versions v ON v.id = d.current_version_id AND v.version_no > 1 "
                       "WHERE d.id = %s AND d.workspace_id = %s", (job.dataset_id, job.owner)).fetchone()
    return row and row[0]


def _say(job: Job, out: dict) -> None:
    """Ends a job that changes nothing."""
    with database.transaction(job.owner) as conn:
        _end(conn, job, "done" if out.get("success") else "failed", response=_pack(out, _version(conn, job)))


def report(job: Job, lease: Lease) -> bool:
    with _opened(job, lease) as (this, content):
        out = {"success": False, "error": FILE_GONE} if content is None else _ask(
            lambda: run_auto_analyze(content, this.filename, this.owner, **this.with_table()), "auto_analyze")
        lease.finishing()
        if not out.get("success"):
            _say(job, out)
            return False
        out["cleaning"] = this.cleaning()
        import psycopg
        report_id = uuid.uuid4()
        try:
            saved.save_result(job.owner, report_id, saved.REPORT, *dataset.report_to_save(out), [saved.source_of(this.dataset)],
                              also=lambda conn: _end(conn, job, "done", result_id=report_id))
        except psycopg.errors.ForeignKeyViolation:      # the dataset was deleted meanwhile, and the job with it
            raise Lost() from None
        return True


def agent(job: Job, lease: Lease) -> bool:
    """For a job that waited while the app was updated: the agent is not part of it any more, and nothing is changed."""
    lease.finishing()
    _say(job, {"success": False, "error": NO_AGENT})
    return False


_SENTENCES = (versions.Damaged, database.DatabaseUnavailable, resilience.UserFacingError)


def failed(job: Job, exc: Exception) -> None:
    out = {"success": False, "error": str(exc) if isinstance(exc, _SENTENCES) else FAILED}
    with contextlib.suppress(Lost):
        _say(job, out)
