"""
site.py - the whole app for a load test: two backends and a worker on port 8200, as the start command runs them, with a throwaway
database, a temporary data folder and the stand-in for the AI. Ctrl+C ends it, and everything it made is removed.

    python -m loadtest.site [--people 40] [--model normal]

The accounts of the people are made here, and written to a file that people.py reads: there is no real sign-in.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import tests  # noqa: F401 - first: away from the real data and from .env
from loadtest import guard
from tests import ROOT
from tests.support import postgres, signed, signing

PORT = 8200
URL = f"http://127.0.0.1:{PORT}"
KEYS = ("GROQ_", "GEMINI_", "FALLBACK_", "OPENAI_", "GOOGLE_API", "DATABASE_URL")     # settings that lead to a real provider or store


def marker(number: int) -> str:
    """A word that is in everything this person has, and in nothing of anybody else."""
    return f"MARK{number:03d}X"


def environment(folder: str, model: str, cap: int, limit: int) -> dict:
    """The settings of the site's processes."""
    kept = {k: v for k, v in os.environ.items() if not k.upper().startswith(KEYS)}
    return {**kept, guard.FOLDER: folder, "AST_LOAD_MODEL": model, "PYTHON_SERVICE_SECRET": signing.SERVICE_SECRET, "PYTHONUTF8": "1",
            "LLM_DAILY_CALL_LIMIT": str(cap), "LLM_USER_DAILY_LIMIT": str(limit), "LLM_MODEL_DAILY_LIMIT": "0", "AST_QUERY_PLAN": "0", "RATE_LIMIT_ENABLED": "1",
            "RATE_LIMIT_MULTIPLIER": "1", "AST_TEST_LIBRARY": "", "AST_TEST_HOLD": "", "AST_TEST_AI_LOG": ""}


class Site:
    def __init__(self, people: int, model: str = "normal", cap: int = 100_000, limit: int = 100):
        self.model, self.cap, self.limit, self.log = model, cap, limit, []
        self.folder = tempfile.mkdtemp(prefix="ast_load_")
        self.people_file = os.path.join(self.folder, "people.json")
        self._database = postgres.database()
        self.db = self._new_database()
        self.people = [{"user": u, "session": s, "marker": marker(n)} for n in range(people) for u, s in [signed.account(f"p{n:03d}")]]
        with open(self.people_file, "w", encoding="utf-8") as f:
            json.dump({"url": URL, "secret": signing.SERVICE_SECRET, "key": signing.KEY, "people": self.people}, f)
        self._env = environment(self.folder, model, cap, limit)
        self._p = None

    def _new_database(self):
        """One for this site alone. The accounts are made through it by tests/support/signed.py."""
        from storage import database
        postgres.skip_without_postgres()
        database.close()
        db = self._database.__enter__()
        os.environ["AST_DATABASE_URL"], os.environ["AUTH_ASSERTION_SECRET"] = db.url("ast_app"), signing.KEY
        signed._db = db
        signed._who.clear()
        return db

    def __enter__(self) -> "Site":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self._p = subprocess.Popen([sys.executable, "-m", "loadtest.processes", "start", "--port", str(PORT)], cwd=ROOT, env=self._env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=flags)
        threading.Thread(target=lambda: self.log.extend(self._p.stdout), daemon=True).start()
        try:
            self._wait_until(lambda: self._answers() and len(self.processes()) == 3, 90)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc) -> None:
        if self._p.poll() is None:
            self._p.kill()              # the others notice and end
            self._p.wait(20)
        end = time.monotonic() + 30
        while self._answers() and time.monotonic() < end:
            time.sleep(0.2)
        from storage import database
        database.close()
        self._database.__exit__(None, None, None)

    def _wait_until(self, what, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not what():
            if self._p.poll() is not None or time.monotonic() > end:
                raise RuntimeError("the app did not start:\n" + "".join(self.log[-15:]))
            time.sleep(0.1)

    @staticmethod
    def _answers() -> bool:
        try:
            return urllib.request.urlopen(URL + "/health", timeout=3).status == 200
        except OSError:
            return False

    def processes(self) -> dict[int, str]:
        """The backends and the worker that were started, those that have ended included."""
        found = {}
        for line in list(self.log):
            if m := re.search(r"Started server process \[(\d+)\]", line):
                found[int(m[1])] = "backend"
            elif m := re.match(r"PROCESS (\d+)", line):
                found[int(m[1])] = "worker"
        return found

    def kill_worker(self) -> None:
        os.kill([n for n, what in self.processes().items() if what == "worker"][-1], signal.SIGTERM)       # on Windows it ends at once


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m loadtest.site", description="Starts the app for a load test. Ctrl+C ends it.")
    parser.add_argument("--people", type=int, default=40)
    parser.add_argument("--model", choices=("normal", "slow", "fail", "refuse"), default="normal")
    given = parser.parse_args()
    with Site(given.people, given.model) as site:
        print(f"The app runs on {URL}, with {given.people} people and no real AI. In another terminal, with Locust installed:\n"
              f'  $env:AST_LOAD_PEOPLE = "{site.people_file}"; locust -f loadtest\\people.py --host {URL}\nCtrl+C ends it.', flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
