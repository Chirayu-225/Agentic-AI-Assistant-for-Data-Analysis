"""
start.py - starts the backend and a worker together, and ends them together.

    python -m start                     two backend processes on port 8000 and one worker
    python -m start --backends 1        one backend process, which needs less memory
    python -m start --reload            one backend, which starts again when its code changes (the worker does not)
    python -m start --port 8010

Ctrl+C ends all. A process that stops by itself is started again. When this program is killed, the others notice and end too.
"""
from __future__ import annotations

import argparse
import asyncio
import multiprocessing
import os
import signal
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = ["-m", "jobs.worker"]          # tests put their own in its place
APP = "api:app"                         # and in this one
BACKENDS = 2
FINISH_WITHIN_S = 10                    # told to end: how long the requests that are being answered may go on
END_WITHIN_S = 15
KEEP_OPEN_S = 75                        # a connection without a request. Longer than any client keeps it, so that the client closes first:
                                        # a request that is sent just as the server closes gets no answer
NOT_SET_UP = 2                          # the worker's way to say that starting it again is no use
CANNOT_START = 3                        # a backend's


class Kept:
    """A process that is started again when it stops by itself. It ends when its pipe to this program closes: that is how it is
    told to, and it also happens when this program ends, however it does. (A Ctrl+Break sent to one process would reach every
    program in the same terminal.)"""
    name, no_use = "", 0

    def __init__(self):
        self._ending = False
        self.given_up = False
        self._process = None
        self._thread = threading.Thread(target=self._keep_running, name=self.name, daemon=True)

    def begin(self):
        """Starts it once. wait() of what is returned gives the exit code."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def start(self) -> None:
        self._thread.start()

    def _keep_running(self) -> None:
        pause = 1
        while not self._ending:
            began = time.monotonic()
            self._process = self.begin()
            if self._ending:
                self.close()
            code = self._process.wait()
            if self._ending:
                return
            if code == self.no_use:
                self.given_up = True
                return
            pause = 1 if time.monotonic() - began > 60 else min(pause * 2, 60)
            print(f"[start] {self.name} has stopped; it is started again in {pause} s", flush=True)
            time.sleep(pause)

    def tell_to_end(self) -> None:
        self._ending = True
        if self._process is not None:
            try:
                self.close()
            except OSError:
                pass

    def wait_for_end(self) -> None:
        if self._process is not None:
            try:
                self._process.wait(END_WITHIN_S)
            except subprocess.TimeoutExpired:
                self._process.kill()


class WorkerProcess(Kept):
    name, no_use = "the worker", NOT_SET_UP

    def begin(self):
        return subprocess.Popen([sys.executable, *WORKER, "--with-parent"], cwd=HERE, stdin=subprocess.PIPE)

    def close(self) -> None:
        self._process.stdin.close()


class _Backend:
    def __init__(self, port: socket.socket):
        there, self.pipe = multiprocessing.Pipe(duplex=False)
        self._p = multiprocessing.get_context("spawn").Process(target=serve, args=(APP, port, there), name="backend")
        self._p.start()
        there.close()
        self.kill = self._p.kill

    def wait(self, seconds: float | None = None) -> int:
        self._p.join(seconds)
        if self._p.exitcode is None:
            raise subprocess.TimeoutExpired("backend", seconds)
        return self._p.exitcode


class BackendProcess(Kept):
    name, no_use = "a backend", CANNOT_START

    def __init__(self, port: socket.socket):
        super().__init__()
        self._port = port

    def begin(self):
        return _Backend(self._port)

    def close(self) -> None:
        self._process.pipe.close()


def serve(app: str, port: socket.socket, pipe) -> None:
    """One backend process. All of them take their connections from the same port."""
    import uvicorn

    class Server(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets=[])           # listens to nothing itself
            if not self.should_exit:
                threading.Thread(target=_accept, args=(self, port, asyncio.get_running_loop()), name="accept", daemon=True).start()
    server = Server(uvicorn.Config(app, port=port.getsockname()[1], timeout_keep_alive=KEEP_OPEN_S, timeout_graceful_shutdown=FINISH_WITHIN_S))

    def end_with_starter() -> None:
        try:
            pipe.recv()
        except (EOFError, OSError):
            pass
        server.should_exit = True
        time.sleep(END_WITHIN_S)
        os._exit(1)
    threading.Thread(target=end_with_starter, name="starter", daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:           # Ctrl+C reaches every process of the terminal. It has ended in order by now
        pass
    if not server.started:
        sys.exit(CANNOT_START)


def _accept(server, port: socket.socket, loop) -> None:
    """Takes connections, in a thread that may wait. When several processes are woken by one connection, Windows can leave those
    that come too late waiting inside accept(), although they asked not to wait. In the thread that answers, that would stop every
    request of the process until somebody else connects."""
    def answer() -> asyncio.Protocol:
        return server.config.http_protocol_class(config=server.config, server_state=server.server_state, app_state=server.lifespan.state)

    async def take(connection: socket.socket) -> None:
        try:
            await loop.connect_accepted_socket(answer, connection)
        except OSError:                 # it was closed again meanwhile
            connection.close()
    while not server.should_exit:
        try:
            connection, _ = port.accept()
        except OSError:
            time.sleep(0.1)
            continue
        connection.setblocking(False)
        try:
            asyncio.run_coroutine_threadsafe(take(connection), loop)
        except RuntimeError:            # the process is ending
            connection.close()
            return


def _open_port(number: int) -> socket.socket:
    s = socket.socket()
    if os.name == "nt":                 # otherwise Windows lets a second program use the same port
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", number))
    s.listen(2048)
    return s


def _run(number: int, backends: int) -> int:
    try:
        port = _open_port(number)
    except OSError:
        print(f"[start] port {number} is in use. Is the app already running?", flush=True)
        return 1
    ended = threading.Event()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *a: ended.set())
    kept = [WorkerProcess(), *(BackendProcess(port) for _ in range(backends))]
    for k in kept:
        k.start()
    while not ended.wait(0.5) and not any(k.given_up for k in kept[1:]):
        pass
    for k in kept:
        k.tell_to_end()
    for k in kept:
        k.wait_for_end()
    return 0 if ended.is_set() else 1


def _run_reloading(number: int) -> int:
    import uvicorn
    worker = WorkerProcess()
    worker.start()
    try:
        uvicorn.run(APP, host="127.0.0.1", port=number, timeout_keep_alive=KEEP_OPEN_S, reload=True, reload_dirs=[HERE])
    except KeyboardInterrupt:
        pass
    finally:
        worker.tell_to_end()
        worker.wait_for_end()
    return 0


def main(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m start", description="Starts the backend and a worker together. Ctrl+C ends all.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--backends", type=int, choices=range(1, 9), metavar="1-8", help=f"how many backend processes share the port (default {BACKENDS}, with --reload 1)")
    parser.add_argument("--reload", action="store_true", help="start the backend again when its code changes")
    given = parser.parse_args(args)
    if given.reload and (given.backends or 1) > 1:
        parser.error("--reload works with one backend only")
    return _run_reloading(given.port) if given.reload else _run(given.port, given.backends or BACKENDS)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
