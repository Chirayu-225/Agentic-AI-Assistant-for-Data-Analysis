"""
backend_server.py - the real backend on port 8200 for browser-level tests, in two processes as the app runs, without a worker:
python -m tests.support.backend_server

Being in the tests package keeps it away from real data and from .env (tests/__init__.py). Everything it needs comes from
the environment the test gives it.
"""
import sys

import start

PORT = 8200


def __getattr__(name):
    if name != "app":
        raise AttributeError(name)
    import api
    api.start_warmup = lambda: None         # documents are not part of these tests
    return api.app


if __name__ == "__main__":
    start.APP = "tests.support.backend_server:app"
    start.WorkerProcess.start = lambda self: None
    sys.exit(start.main(["--port", str(PORT)]))
