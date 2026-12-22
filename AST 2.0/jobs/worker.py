"""
worker.py - does the waiting jobs (storage/job_queue.py), one after the other. Without it no document is indexed.

    python -m jobs.worker           in a window of its own; Ctrl+C ends it
    python -m start                 the backend and a worker together

Any number of workers may run: a job is taken by one of them. Each works for one user at a time and does everything under that user's
id, so the row rules, the folders and the AI limits are that user's. Told to end, it puts its job back into the queue. When it is
killed, its lease runs out and another worker, or this one after its restart, does the job.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from typing import Callable, Optional

if __name__ == "__main__":
    from dotenv import load_dotenv
    # As in api.py: on a server the platform's own variables count, not a stray file.
    load_dotenv(override=not (os.environ.get("RENDER") or os.environ.get("APP_ENV", "").lower() == "production"))

from audit import audit_log
from auth import service as auth_service
from erasure import erase           # noqa: F401 - from now on this process follows the signals of a deletion
from jobs import ai_calls, indexing
from jobs.lease import Lease, Lost
from rag.warmup import start_warmup
from storage import database, documents, in_use, job_queue, work_locks

LOOK_EVERY_S = 2.0
PUT_BACK_S = 5.0                    # a deletion is waiting for the job's document: it is decided within that time, or a few of them
WITH_PARENT = "--with-parent"       # end when the program that started this one does: its end of the pipe closes


class Worker:
    def __init__(self):
        self.ending = threading.Event()
        self._wake = threading.Event()
        self._job: Optional[job_queue.Job] = None
        self._alive = work_locks.Lock(*job_queue.WORKER, shared=True)
        work_locks.on_signal("job", lambda s: self._wake.set())
        work_locks.on_new_connection(self._say_alive)

    def _say_alive(self) -> None:
        self._alive.take_now()

    def end(self) -> None:
        self.ending.set()
        self._wake.set()

    def run(self) -> None:
        """Until end(). What it is doing then goes back into the queue."""
        doing = threading.Thread(target=self._loop, name="jobs", daemon=True)
        doing.start()
        while doing.is_alive() and not self.ending.wait(0.5):
            pass
        job = self._job
        if job is not None:
            try:
                if job_queue.put_back(job):
                    job_queue.wake_workers()
                    print("[worker] put its job back into the queue", flush=True)
            except database.DatabaseUnavailable:
                print("[worker] could not put its job back; it is taken again in a minute", flush=True)

    def _loop(self) -> None:
        while not self.ending.is_set():
            self._wake.clear()
            if not self.one():
                self._wake.wait(LOOK_EVERY_S)

    def one(self) -> bool:
        """Does the next job. False when there was none, or no database."""
        try:
            work_locks.ready()
            job = job_queue.take()
        except database.DatabaseUnavailable:
            return False
        except Exception as e:
            print(f"[worker] could not look for a job: {type(e).__name__}", flush=True)
            return False
        if job is None:
            return False
        self._job = job
        if self.ending.is_set():            # told to end while it was taking it
            return True
        try:
            do(job)
        finally:
            self._job = None
        return True


def do(job: job_queue.Job) -> None:
    """Never raises. The log names ids and kinds of errors, nothing of the user's."""
    began, how = time.monotonic(), "done"
    _, context = audit_log.begin_request(method="JOB", path="/jobs/" + job.kind.replace("_", "-"))
    try:
        audit_log.bind(actor=auth_service.audit_actor(job.owner))
        with Lease(job) as lease:
            try:
                how = "done" if WORK[job.kind](job, lease) else "failed"
            except in_use.BeingDeleted:
                how = "stopped for a deletion"
                job_queue.put_back(job, PUT_BACK_S)         # the row goes with what is deleted. If nothing was, it is done later
            except Lost:
                how = "cancelled, or taken by another worker"
            except database.DatabaseUnavailable:
                how = "stopped: the database is not available, so it is done again"
            except Exception as e:
                how = f"failed ({type(e).__name__})"
                documents.fail(job, documents.FAILED)
    except Exception as e:                                  # not even that could be recorded: its lease runs out
        how += f"; not recorded ({type(e).__name__})"
    finally:
        audit_log.end_request(context)
    print(f"[worker] job {job.id} {how} ({time.monotonic() - began:.1f} s)", flush=True)


WORK: dict[str, Callable] = {job_queue.INDEX: indexing.run}


def _end_with_parent(worker: Worker) -> None:
    def wait() -> None:
        try:
            if os.name == "nt":
                # Looked at, not read: while a thread waits for input, Windows lets no library ask about it, and torch never loads.
                import _winapi
                import msvcrt
                pipe = msvcrt.get_osfhandle(sys.stdin.fileno())
                while True:
                    _winapi.PeekNamedPipe(pipe, 0)
                    time.sleep(0.5)
            while sys.stdin.buffer.read(1024):
                pass
        except OSError:                 # closed
            pass
        worker.end()
    threading.Thread(target=wait, name="parent", daemon=True).start()


def main(args: list[str]) -> int:
    if not database.configured():
        print("[worker] AST_DATABASE_URL is not set, so there is no queue to work on. See step 4 of the README.", flush=True)
        return 2
    database.open_at_startup()              # stops here when the role would ignore the row rules
    ai_calls.count_in_the_database()
    worker = Worker()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *a: worker.end())
    if WITH_PARENT in args:
        _end_with_parent(worker)
    start_warmup()
    print("[worker] ready. It indexes documents until it is stopped", flush=True)
    worker.run()
    audit_log.flush()
    database.close()
    sys.stdout.flush()
    os._exit(0)                             # a step that cannot be interrupted may still be running; its result does not count


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
