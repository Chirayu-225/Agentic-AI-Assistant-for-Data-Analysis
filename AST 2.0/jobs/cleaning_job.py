"""
cleaning_job.py - the cleaning of a large file (data_cleaning/clean_large.py) as a job: a look for the page, or one press of Apply.

    run(job, lease)       one version, or none. The version, the decisions and the end of the job are one transaction
    failed(job, exc)

Asks no AI, so a job whose worker was killed is done again. Cancelled, or the dataset deleted: the process is ended and its file removed.
"""
from __future__ import annotations

import os

from audit import audit_log
from data_cleaning import clean_engine, clean_large, clean_review, clean_versions, notice
from jobs.lease import Lease, Lost
from monitoring import arrivals
from storage import cleaning_decisions, cleaning_states, cleaning_work, database, datasets, in_use, job_queue, local_store, owner as acting, versions
from storage.job_queue import Job

FAILED = clean_large.NOT_DONE


def _end(conn, job: Job, status: str) -> None:
    if not job_queue.end(conn, job, status):
        raise Lost()


def _say(job: Job, work, words: str) -> None:
    with database.transaction(job.owner) as conn:
        cleaning_work.failed(conn, job.owner, work.id, words)
        _end(conn, job, "failed")


def run(job: Job, lease: Lease) -> bool:
    space = job.owner
    with in_use.working(space), acting.acting_for(space):
        work, dataset = cleaning_work.of_job(space, job.id), datasets.get(space, job.dataset_id)
        if work is None or dataset is None:             # deleted just before
            raise Lost()
        lease.at("cleaning")
        try:
            order, before = clean_review.order(space, dataset, work)
            place = os.path.join(versions.folder(space), f"w_{work.id.hex}")
            out = clean_large.run(order, place, lease.confirm)
        except (clean_review.Refused, clean_large.Stopped) as e:
            if work.answers is not None and getattr(e, "by_check", False):
                cleaning_decisions.stop(space, dataset.id, before, clean_engine.ENGINE)
            _say(job, work, str(e))
            return False
        try:
            if out.get("refused"):
                _say(job, work, out["refused"])
                return False
            lease.finishing()
            if work.answers is None:
                clean_review.remember(space, dataset, out["found"])
                with database.transaction(space) as conn:
                    cleaning_work.found(conn, space, work.id, out["found"])
                    _end(conn, job, "done")
                return True
            return _save(job, work, dataset, out, before, f"{place}.table{clean_large.PART}")
        finally:
            clean_large._remove(place)


def _save(job: Job, work, dataset, out: dict, before, path: str) -> bool:
    space = job.owner
    right = cleaning_decisions.right(None, space, dataset.id)

    def also(conn) -> None:
        cleaning_decisions.decide(conn, space, dataset.id, [(a["question"], a["choice"], a["seen"]) for a in work.answers], right)
        _end(conn, job, "done")
    try:
        if not right:
            raise clean_review.Refused(clean_review.NOT_YOURS)
        version = clean_versions.save_made(space, dataset, out["made"], out["status"], versions.Written(path, out["rows"], out["columns"]), also=also, instead_of=before)
    except Lost:
        raise
    except versions.Refused:
        _say(job, work, str(clean_review.Changed()))
        return False
    except clean_review.Refused as e:
        _say(job, work, str(e))
        return False
    cleaning_states.keep(space, dataset.id, version, notice.ENGINE, {**out["state"], "recipe": cleaning_decisions.recipe_of(space, dataset.id)})
    audit_log.record("cleaning_decided", decisions=len(work.answers), waiting=out["waiting"])
    arrivals.decided(space, datasets.get(space, dataset.id), out["recipe"])
    return True


def failed(job: Job, exc: Exception) -> None:
    with acting.acting_for(job.owner):
        work = cleaning_work.of_job(job.owner, job.id)
        if work is not None:
            _say(job, work, FAILED)
