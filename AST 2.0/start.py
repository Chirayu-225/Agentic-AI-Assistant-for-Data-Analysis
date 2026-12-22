"""
start.py - starts the backend and a worker together, and ends them together.

    python -m start                     the backend on port 8000 and one worker
    python -m start --reload            the backend starts again when its code changes (the worker does not)
    python -m start --port 8010

Ctrl+C ends both. A worker that stops by itself is started again. When this program is killed, the worker notices and ends too.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = ["-m", "jobs.worker"]          # tests put their own in its place
APP = "api:app"
END_WITHIN_S = 15
NOT_SET_UP = 2                          # the worker's way to say that starting it again is no use


class WorkerProcess:
    def __init__(self):
        self._ending = False
        self._process = None
        self._thread = threading.Thread(target=self._keep_running, name="worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _keep_running(self) -> None:
        pause = 1
        while not self._ending:
            began = time.monotonic()
            # The pipe is never written to: the worker ends when it closes, and it closes when this program ends, however it does.
            self._process = subprocess.Popen([sys.executable, *WORKER, "--with-parent"], cwd=HERE, stdin=subprocess.PIPE)
            if self._ending:
                self._process.stdin.close()
            code = self._process.wait()
            if self._ending or code == NOT_SET_UP:
                return
            pause = 1 if time.monotonic() - began > 60 else min(pause * 2, 60)
            print(f"[start] the worker has stopped; it is started again in {pause} s", flush=True)
            time.sleep(pause)

    def end(self) -> None:
        self._ending = True
        process = self._process
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(END_WITHIN_S)
        except subprocess.TimeoutExpired:
            process.kill()


def main(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m start", description="Starts the backend and a worker together. Ctrl+C ends both.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="start the backend again when its code changes")
    given = parser.parse_args(args)
    import uvicorn
    worker = WorkerProcess()
    worker.start()
    try:
        uvicorn.run(APP, host="127.0.0.1", port=given.port, reload=given.reload, reload_dirs=[HERE] if given.reload else None)
    except KeyboardInterrupt:
        pass
    finally:
        worker.end()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
