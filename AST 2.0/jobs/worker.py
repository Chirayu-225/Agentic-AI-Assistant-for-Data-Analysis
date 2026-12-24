"""
worker.py - does the waiting jobs (storage/job_queue.py). Without it no document is indexed, and neither Auto-Analyze nor the Data
Quality Agent runs.

    python -m jobs.worker           in a window of its own; Ctrl+C ends it
    python -m start                 the backend and a worker together

Any number of workers may run: a job is taken by one of them. A worker does one short job, two long ones and one check at a time (AT_ONCE), so
a long job does not hold up the documents of others. They share one process, and with it the memory for the libraries. Each job is
done under its user's id, so the row rules, the folders and the AI limits are that user's.

Told to end, a worker puts its jobs back into the queue. When it is killed, their leases run out and another worker, or this one
after its restart, does them. Neither holds for a job that has asked the AI: that one is marked interrupted, and its user decides.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

if __name__ == "__main__":
    from dotenv import load_dotenv
    # As in api.py: on a server the platform's own variables count, not a stray file.
    load_dotenv(override=not (os.environ.get("RENDER") or os.environ.get("APP_ENV", "").lower() == "production"))

from audit import audit_log
from auth import service as auth_service
from erasure import erase           # noqa: F401 - from now on this process follows the signals of a deletion
from jobs import ai_calls, brief_job, check_job, cleaning_job, clock, dataset_jobs, fetch_job, indexing, investigation_job
from jobs.lease import Lease, Lost
from rag.warmup import start_warmup
from llm import llm_provider, resilience
from storage import database, documents, in_use, job_queue, pulse, work_locks

LOOK_EVERY_S = 2.0
AT_ONCE = {job_queue.SHORT: 1, job_queue.LONG: 2, job_queue.CHECKS: 1}       # a long job mostly waits for the AI
SAVE_WAIT_S = 5.0                   # told to end: how long a job that is saving its result may go on
PUT_BACK_S = 5.0                    # a deletion is waiting for the job's document: it is decided within that time, or a few of them
WITH_PARENT = "--with-parent"       # end when the program that started this one does: its end of the pipe closes


class Worker:
    def __init__(self):
        self.ending = threading.Event()
        self._wake = {(lane, n): threading.Event() for lane, many in AT_ONCE.items() for n in range(many)}
        self._doing: list[Lease] = []
        self._alive = work_locks.Lock(*job_queue.WORKER, shared=True)
        work_locks.on_signal("job", lambda s: self._wake_all())
        work_locks.on_new_connection(self._say_alive)

    def _say_alive(self) -> None:
        self._alive.take_now()

    def end(self) -> None:
        self.ending.set()
        self._wake_all()

    def _wake_all(self) -> None:
        for event in self._wake.values():
            event.set()

    def run(self) -> None:
        """Until end(). What it is doing then goes back into the queue, or is marked interrupted."""
        self.start()
        self.ending.wait()
        until = time.monotonic() + SAVE_WAIT_S
        while any(lease.saving for lease in self._doing) and time.monotonic() < until:
            time.sleep(0.05)
        for lease in list(self._doing):
            try:
                said = let_go(lease)
                if said:
                    print(f"[worker] {said}", flush=True)
            except database.DatabaseUnavailable:
                print("[worker] could not put its job back; that is seen to in a minute", flush=True)
        job_queue.wake_workers()

    def start(self) -> None:
        for lane, n in self._wake:
            threading.Thread(target=self._loop, args=(lane, n), name=f"jobs-{lane}-{n}", daemon=True).start()

    def _loop(self, lane: str, n: int) -> None:
        wake = self._wake[lane, n]
        while not self.ending.is_set():
            wake.clear()
            if not self.one(lane):
                wake.wait(LOOK_EVERY_S)

    def one(self, lane: str) -> bool:
        """Does the next job of this lane. False when there was none, or no database."""
        try:
            work_locks.ready()
            job = job_queue.take(lane)
        except database.DatabaseUnavailable:
            return False
        except Exception as e:
            print(f"[worker] could not look for a job: {type(e).__name__}", flush=True)
            return False
        if job is None:
            return False
        lease = Lease(job)
        self._doing.append(lease)
        try:
            if self.ending.is_set():        # told to end while it was taking it
                let_go(lease)
            else:
                do(job, lease)
        except database.DatabaseUnavailable:
            pass                            # its lease runs out
        finally:
            self._doing.remove(lease)
        return True


def let_go(lease: Lease, seconds: float = 0) -> str:
    """Not done by this worker any more, and not crashed: it waits again. One that has asked the AI does not, so that no call is
    made twice. Says what became of it; "" when it was not this worker's any more."""
    if lease.ai_calls == 0:
        return "put a job back into the queue" if job_queue.put_back(lease.job, seconds) else ""
    with database.transaction(lease.job.owner) as conn:
        return "a job that has asked the AI is interrupted, and not started again by itself" if job_queue.end(conn, lease.job, "interrupted") else ""


def do(job: job_queue.Job, lease: Lease | None = None) -> None:
    """Never raises. The log names ids and kinds of errors, nothing of the user's."""
    began, how = time.monotonic(), "done"
    _, context = audit_log.begin_request(method="JOB", path="/jobs/" + job.kind.replace("_", "-"))
    try:
        if job.attempt == 1:
            pulse.add("jobs")
            pulse.add("waited_s", job_queue.waited(job))
        audit_log.bind(actor=auth_service.audit_actor(job.owner.person), workspace_id=str(job.owner) if job.owner.team else None)
        with lease or Lease(job) as lease:
            try:
                how = "done" if WORK[job.kind].run(job, lease) else "failed"
            except in_use.BeingDeleted:
                how = "stopped for a deletion"
                let_go(lease, PUT_BACK_S)                   # the row goes with what is deleted. If nothing was, it is done later
            except Lost:
                how = "cancelled, or taken by another worker"
            except database.DatabaseUnavailable:
                how = "stopped: the database is not available"         # its lease runs out
            except Exception as e:
                how = f"failed ({type(e).__name__})"
                WORK[job.kind].failed(job, e)
    except Exception as e:                                  # not even that could be recorded: its lease runs out
        how += f"; not recorded ({type(e).__name__})"
    finally:
        audit_log.end_request(context)
    if how.startswith("failed"):
        pulse.add("jobs_failed")
    print(f"[worker] job {job.id} {how} ({time.monotonic() - began:.1f} s)", flush=True)


@dataclass(frozen=True)
class Work:
    """How a kind of job is done. run() records its own end; failed() records what stopped it."""
    run: Callable[[job_queue.Job, Lease], object]
    failed: Callable[[job_queue.Job, Exception], object] = dataset_jobs.failed


WORK: dict[str, Work] = {
    job_queue.INDEX: Work(indexing.run, lambda job, e: documents.fail(job, documents.FAILED)),
    job_queue.REPORT: Work(dataset_jobs.report),
    job_queue.AGENT: Work(dataset_jobs.agent),
    job_queue.CLEAN: Work(cleaning_job.run, cleaning_job.failed),
    job_queue.CHECK: Work(check_job.run, check_job.failed),
    job_queue.BRIEF: Work(brief_job.run, brief_job.failed),
    job_queue.INVESTIGATE: Work(investigation_job.run, investigation_job.failed),
    job_queue.FETCH: Work(fetch_job.run, fetch_job.failed),
}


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
    alive = pulse.Pulse("worker", lambda: resilience.providers(llm_provider.fallback_configured())).start()
    clock.start(worker.ending)
    print("[worker] ready. It does the waiting jobs until it is stopped", flush=True)
    worker.run()
    alive.stop()
    audit_log.flush()
    database.close()
    sys.stdout.flush()
    os._exit(0)                             # a step that cannot be interrupted may still be running; its result does not count


def _start_small() -> None:
    """Each calculation runs in a process of its own. On Windows that one would first load this whole program again."""
    program = sys.modules["__main__"]
    program.__spec__ = None
    vars(program).pop("__file__", None)


if __name__ == "__main__":
    _start_small()
    sys.exit(main(sys.argv[1:]))
