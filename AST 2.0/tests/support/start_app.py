"""
start_app.py - the start command (start.py) as a program of the tests: python -m tests.support.start_app --port 8100

Being in the tests package keeps it away from real data and from .env, and its worker is tests/support/job_worker.py. Its
backends say in each answer which process gave it (X-Process). With AST_TEST_AI_LOG they have the stand-in AI of fake_ai.py.
"""
import os
import sys

import start


def __getattr__(name):
    """`app`, made when a backend process asks for it, and not in the processes that calculate."""
    if name != "app":
        raise AttributeError(name)
    import api
    from tests.support import fake_ai, job_worker
    api.start_warmup = lambda: None
    job_worker.stand_in()
    if os.environ.get("AST_TEST_AI_LOG"):
        fake_ai.install()

    class Named:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            async def named(message):
                if message["type"] == "http.response.start":
                    message["headers"] = [*message["headers"], (b"x-process", str(os.getpid()).encode())]
                await send(message)
            await self.inner(scope, receive, named)
    api.app.add_middleware(Named)
    return api.app


if __name__ == "__main__":
    start.WORKER = ["-m", "tests.support.job_worker"]
    start.APP = "tests.support.start_app:app"
    sys.exit(start.main(sys.argv[1:]))
