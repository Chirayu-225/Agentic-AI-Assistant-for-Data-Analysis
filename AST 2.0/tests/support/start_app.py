"""
start_app.py - the start command (start.py) as a program of the tests: python -m tests.support.start_app --port 8100

Being in the tests package keeps it away from real data and from .env, and its worker is tests/support/job_worker.py.
"""
import sys

import start

if __name__ == "__main__":
    start.WORKER = ["-m", "tests.support.job_worker"]
    import api
    api.start_warmup = lambda: None
    sys.exit(start.main(sys.argv[1:]))
