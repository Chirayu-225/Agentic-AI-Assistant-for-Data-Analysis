"""
run.py - the load test: the site with 1 to 40 people, one run after the other, and what must hold after each (checks.py).

    python -m loadtest.run --locust <path of locust.exe> [--minutes 3] [--only people-10 worker-killed] [--write <file.md>]

Each run has a new site, so its counts and its memory start at nothing. The exit code is 1 when something was wrong. Times are
measured and written down, not judged: they say how this computer copes, not how a server would.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

import tests  # noqa: F401 - first: away from the real data and from .env
from loadtest import checks
from loadtest.site import URL, Site

HERE = os.path.dirname(os.path.abspath(__file__))


@dataclass(frozen=True)
class Run:
    name: str
    people: int
    about: str
    model: str = "normal"
    cap: int = 100_000
    kill_worker: bool = False
    flood: bool = False
    times: float = 1            # as long as the others
    long_work: int = 5          # percent of what people do that is a job
    must_see: str = ""          # an answer without which the run has shown nothing


RUNS = [
    *(Run(f"people-{n}", n, f"{n} {'person' if n == 1 else 'people'}") for n in (1, 5, 10, 20, 40)),
    Run("worker-killed", 10, "10 people with many jobs, the worker is killed while it does one", kill_worker=True, long_work=30),
    Run("too-much", 11, "10 people, and one user who sends far too much", flood=True, must_see="too many requests"),
    Run("model-slow", 10, "10 people, the stand-in for the AI is slow", model="slow", times=0.5),
    Run("model-fails", 10, "10 people, one AI call in three fails", model="fail", times=0.5, must_see="AI provider"),
    Run("model-refuses", 10, "10 people, one AI call in three is refused", model="refuse", times=0.5, must_see="AI provider"),
    Run("cap-reached", 10, "10 people, 40 AI calls a day for everybody", cap=40, times=0.5, must_see="The daily AI usage limit"),
    Run("long", 20, "20 people, three times as long", times=3),
]


# ── memory ───────────────────────────────────────────────────────────────────

def memory_mb(process: int) -> float | None:
    """What this process alone uses. None when it has ended, or not on Windows."""
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32), *((n, ctypes.c_size_t) for n in (
            "peak", "now", "pp", "p", "np", "n", "pagefile", "peak_pagefile", "private"))]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, process)
    if not handle:
        return None
    try:
        found = Counters(cb=ctypes.sizeof(Counters))
        ok = kernel.K32GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(found), found.cb)
        code = ctypes.c_uint32()
        kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        return found.private / 2 ** 20 if ok and code.value == 259 else None        # 259: still running
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


class Memory:
    """Looks every two seconds, until stop()."""

    def __init__(self, site: Site):
        self.site, self.seen, self._over = site, {}, threading.Event()
        self._thread = threading.Thread(target=self._look, daemon=True)
        self._thread.start()

    def _look(self) -> None:
        while not self._over.wait(2):
            for number, what in self.site.processes().items():
                now = memory_mb(number)
                if now is not None:
                    self.seen.setdefault((what, number), []).append(now)

    def stop(self) -> None:
        self._over.set()
        self._thread.join()

    def peak(self, what: str) -> float:
        return max((max(v) for (w, _), v in self.seen.items() if w == what), default=0)

    def growing(self) -> list[str]:
        """For a long run: the median of its last quarter against the quarter before. The first half fills the caches."""
        out = []
        for (what, number), v in self.seen.items():
            n = len(v) // 4
            if n >= 20:
                before, last = statistics.median(v[2 * n:3 * n]), statistics.median(v[3 * n:])
                if last > before * 1.05 + 10:
                    out.append(f"the memory of a {what} still grows: {before:.0f} MB, then {last:.0f} MB")
        return out


# ── one run ──────────────────────────────────────────────────────────────────

def _at(values: list[float], share: float) -> float:
    return sorted(values)[min(int(len(values) * share), len(values) - 1)] if values else 0


def _while_a_job_runs(site: Site, then, seconds: float = 60) -> bool:
    end = time.monotonic() + seconds
    with site.db.connect("ast_owner", autocommit=True) as conn:
        while time.monotonic() < end:
            if conn.execute("SELECT EXISTS (SELECT 1 FROM jobs WHERE status = 'running')").fetchone()[0]:
                then()
                return True
            time.sleep(0.05)
    return False


def do(run: Run, locust: str, minutes: float) -> dict:
    minutes *= run.times
    with Site(run.people, run.model, run.cap) as site:
        memory, killed = Memory(site), True
        seen_file = os.path.join(site.folder, "seen.json")
        env = {**os.environ, "AST_LOAD_PEOPLE": site.people_file, "AST_LOAD_SEEN": seen_file, "AST_LOAD_FLOOD": "1" if run.flood else "",
               "AST_LOAD_LONG": str(run.long_work)}
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with open(os.path.join(site.folder, "locust.log"), "w+", encoding="utf-8", errors="replace") as log:
            p = subprocess.Popen([locust, "-f", os.path.join(HERE, "people.py"), "--host", URL, "--headless", "--users", str(run.people),
                                  "--spawn-rate", "5", "--run-time", f"{int(minutes * 60)}s", "--stop-timeout", "60", "--only-summary"],
                                 env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
            try:
                if run.kill_worker:
                    time.sleep(minutes * 30)
                    killed = _while_a_job_runs(site, site.kill_worker)
                p.wait(minutes * 60 + 180)
            finally:
                p.kill()
            log.seek(0)
            said = log.read()
        if not os.path.exists(seen_file):
            raise RuntimeError("Locust did not finish:\n" + said[-1500:])
        with open(seen_file, encoding="utf-8") as f:
            seen = json.load(f)
        began = time.monotonic()
        wrong = checks.wrong(site, seen, minutes, run.kill_worker)
        drained = time.monotonic() - began
        memory.stop()
        if run.times > 1:
            wrong += memory.growing()
        if not killed:
            wrong.append("no job was running, so nothing was shown by killing the worker")
        if run.must_see and not any(run.must_see in how for _, how, _ in seen["answers"]):
            wrong.append(f"nobody was told '{run.must_see}', so this run has shown nothing")
        if run.cap > 1000 and any("The daily AI usage limit" in how for _, how, _ in seen["answers"]):
            wrong.append("somebody was told that the calls of everybody are used up, and they were not")
        if run.kill_worker and sum(w == "worker" for w in site.processes().values()) < 2:
            wrong.append("the worker was not started again")
        with site.db.connect("ast_owner") as conn:
            calls = (conn.execute("SELECT sum(calls) FROM usage_daily").fetchone()[0] or 0)
            jobs = dict(conn.execute("SELECT status, count(*) FROM jobs GROUP BY status").fetchall())
    asked = seen["times"].get("ask", [])
    others = [t for step, v in seen["times"].items() if step != "ask" for t in v]
    n = len(asked) + len(others)
    return {"name": run.name, "about": run.about, "minutes": minutes, "wrong": wrong, "requests": n, "perSecond": n / (minutes * 60), "aiCalls": calls, "jobs": jobs,
            "ask": (_at(asked, 0.5), _at(asked, 0.95)), "other": (_at(others, 0.5), _at(others, 0.95)), "afterwards": drained,
            "backendMb": memory.peak("backend"), "workerMb": memory.peak("worker"), "answers": seen["answers"]}


def as_table(results: list[dict]) -> str:
    out = ["| Run | Requests | A second | Question: half / 95% within | Everything else: half / 95% within | AI calls | Jobs | Memory: a backend / the worker | Wrong |", "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        jobs = ", ".join(f"{n} {status}" for status, n in sorted(r["jobs"].items())) or "none"
        out.append(f"| {r['about']}, {r['minutes']:g} min | {r['requests']:,} | {r['perSecond']:.1f} | {r['ask'][0]:.1f} s / {r['ask'][1]:.1f} s | {r['other'][0]:.2f} s / {r['other'][1]:.2f} s "
                   f"| {r['aiCalls']} | {jobs} | {r['backendMb']:.0f} MB / {r['workerMb']:.0f} MB | {len(r['wrong']) or 'nothing'} |")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m loadtest.run", description="Runs the load test on this computer, with a stand-in for the AI.")
    parser.add_argument("--locust", required=True, help="the program locust.exe, from an environment with requirements-load.txt")
    parser.add_argument("--minutes", type=float, default=3)
    parser.add_argument("--only", nargs="+", choices=[r.name for r in RUNS], metavar="RUN", help=", ".join(r.name for r in RUNS))
    parser.add_argument("--write", help="a file for the table of the results")
    given = parser.parse_args()
    results = []
    for run in RUNS:
        if given.only and run.name not in given.only:
            continue
        print(f"== {run.about} ==", flush=True)
        r = do(run, given.locust, given.minutes)
        results.append(r)
        for step, how, n in r["answers"]:
            print(f"   {step}: {how}: {n}")
        print("\n".join(f"WRONG: {w}" for w in r["wrong"]) or "nothing was wrong", flush=True)
        if given.write:                 # after each run: a stop later costs nothing that was measured
            with open(given.write, "w", encoding="utf-8", newline="\n") as f:
                f.write(as_table(results) + "\n")
    print("\n" + as_table(results))
    return 1 if any(r["wrong"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
