"""
processes.py - the processes of the site: python -m loadtest.processes start --port 8100, or worker.

They import the tests package first: it keeps them away from the real data folder and from .env (tests/__init__.py). The model
that embeds texts is a stand-in too (tests/support/job_worker.py).
"""
import os
import sys

import tests  # noqa: F401 - first
import start
from loadtest import guard

APP, WORKER = "loadtest.processes:app", ["-m", "loadtest.processes", "worker"]


def _stand_ins() -> None:
    guard.install()
    from loadtest import model
    from tests.support import job_worker
    job_worker.stand_in()
    model.install()


def __getattr__(name):
    """`app`, when a backend asks for it."""
    if name != "app":
        raise AttributeError(name)
    import api
    _stand_ins()
    api.start_warmup = lambda: None
    return api.app


def _worker(args) -> int:
    print(f"PROCESS {os.getpid()}", flush=True)
    from jobs import worker
    _stand_ins()
    worker._start_small()
    worker.start_warmup = lambda: None
    return worker.main(args)


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    if what == "worker":
        sys.exit(_worker(rest))
    start.APP, start.WORKER = APP, WORKER
    sys.exit(start.main(rest))
