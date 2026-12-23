"""
checks.py - for tests: does the checks of regular tables that are waiting, now and in this process, as a worker would.

    checks.do()     how many jobs were done
"""


def do() -> int:
    from jobs import worker
    from storage import job_queue
    if not hasattr(do, "worker"):
        do.worker = worker.Worker()
    n = 0
    while do.worker.one(job_queue.CHECKS):
        n += 1
    return n
