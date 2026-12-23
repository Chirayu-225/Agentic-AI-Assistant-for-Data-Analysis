"""
person.py - what one person does with the app, over HTTP, as the web app would send it. Standard library only: it is used by
people.py inside Locust, which has an environment of its own, and by the test, without Locust.

Everything a person has contains that person's marker word. An answer with the marker of somebody else, a server error and an
answer in unexpected words are problems, written down in `problems`.
"""
from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import json
import random
import re
import time

MARKER = re.compile(r"MARK\d{3}X")
NOBODY = "00000000-0000-4000-8000-000000000000"
# What the app says when it is right to say no.
REFUSALS = ("You have used today's", "The daily AI usage limit", "waiting", "AI provider", "try again", "being indexed", "was interrupted", "not there any more")


def token(key: str, path: str, user: str, session: str) -> str:
    """The signed note of the web app: who asks, and for which path."""
    def part(data: bytes) -> bytes:
        return base64.urlsafe_b64encode(data).rstrip(b"=")
    now = int(time.time())
    text = part(b'{"alg":"HS256","typ":"JWT"}') + b"." + part(json.dumps(
        {"iss": "ast-web", "aud": "ast-backend", "iat": now, "exp": now + 60, "path": path, "sub": user, "sid": session}).encode())
    return (text + b"." + part(hmac.new(key.encode(), text, hashlib.sha256).digest())).decode()


class Seen:
    """What all people together were answered."""

    def __init__(self):
        self.problems: list[str] = []
        self.answers: collections.Counter = collections.Counter()       # (step, how it ended)
        self.accepted: collections.Counter = collections.Counter()      # (user, step): not refused by a limit
        self.times: dict[str, list[float]] = collections.defaultdict(list)
        self.jobs: dict[str, str] = {}

    def as_dict(self) -> dict:
        return {"problems": self.problems[:200], "problemCount": len(self.problems), "answers": [[*k, n] for k, n in sorted(self.answers.items())],
                "accepted": [[*k, n] for k, n in sorted(self.accepted.items())], "times": self.times, "jobs": self.jobs}


class Person:
    def __init__(self, http, site: dict, who: dict, seen: Seen, sleep=time.sleep):
        self.http, self.site, self.who, self.seen, self.sleep = http, site, who, seen, sleep
        self.random = random.Random()
        self.file: dict = {}
        self.files = self.documents = 0

    # ── one request ──────────────────────────────────────────────────────────

    def send(self, step: str, method: str, path: str, body=None, data=None, headers=None) -> dict | None:
        """The answer, or None when it was refused or was a problem."""
        head = {"x-service-secret": self.site["secret"], "x-user-assertion": token(self.site["key"], path.split("?")[0], self.who["user"], self.who["session"]),
                **(headers or {})}
        began = time.monotonic()
        try:
            r = self.request(step, method, self.site["url"] + path, json=body, data=data, headers=head, timeout=180)
        except OSError as e:
            return self._problem(step, f"no answer after {time.monotonic() - began:.1f} s: {type(e).__name__}: {str(e)[:200]}")
        self.seen.times[step].append(round(time.monotonic() - began, 3))
        others = set(MARKER.findall(r.text)) - {self.who["marker"]}
        if others:
            return self._problem(step, f"{self.who['marker']} was shown {sorted(others)}")
        if r.status_code == 429:
            self.seen.answers[step, "too many requests"] += 1
            return None
        if r.status_code != 200:
            return self._problem(step, f"status {r.status_code}")
        self.seen.accepted[self.who["user"], step] += 1
        answer = r.json()
        if answer.get("success") is False and answer.get("status") not in ("interrupted", "lost"):
            said = str(answer.get("error"))
            if not any(words in said for words in REFUSALS):
                return self._problem(step, "said: " + said[:200])
            self.seen.answers[step, "refused: " + said[:60]] += 1
            return None
        self.seen.answers[step, "answered"] += 1
        return answer

    def request(self, step: str, method: str, url: str, **more):
        """In Locust another one (people.py), which also gives it a name in the statistics."""
        return self.http.request(method, url, **more)

    def _problem(self, step: str, what: str) -> None:
        self.seen.answers[step, "PROBLEM"] += 1
        self.seen.problems.append(f"{step}: {what}")

    # ── what a person does ───────────────────────────────────────────────────

    def arrive(self) -> None:
        self.send("who am I", "GET", "/me")
        self.upload()

    def _put(self, text: str, name: str) -> str | None:
        done = self.send("upload", "POST", "/upload", data=text.encode(), headers={"x-filename": name})
        return done and done["url"]

    def upload(self) -> None:
        self.files += 1
        mark, name = self.who["marker"], f"{self.who['marker']} sales {self.files}.csv"
        rows = "".join(f"{n},{('North', 'South', mark)[n % 3]},{n * (self.files + 1)}\n" for n in range(1, 301))
        url = self._put("order_id,region,amount\n" + rows, name)
        if url:
            self.file = {"fileUrl": url, "filename": name}

    def ask(self) -> None:
        if not self.file:
            return self.upload()
        above = self.random.randrange(250)
        answer = self.send("ask", "POST", "/analyze", {**self.file, "query": f"Show the total amount by region for amount above {above}"})
        if answer is not None and self.who["marker"] not in json.dumps(answer.get("resultData")):
            self._problem("ask", "the answer is not about this person's data")

    def open_saved(self) -> None:
        page = self.send("list history", "GET", self.random.choice(("/history", "/history", "/datasets", "/documents")))
        items = (page or {}).get("items") or []
        if items:
            item = self.random.choice(items)
            where = "history" if item["type"] == "answer" else "results"
            self.send("open saved", "GET", f"/{where}/{item['id']}")

    def long_work(self) -> None:
        self.report() if self.random.random() < 0.5 and self.file else self.index()

    def report(self) -> None:
        self._follow("report", self.send("start report", "POST", "/auto-analyze/start", self.file), "/jobs/status")

    def index(self) -> None:
        self.documents += 1
        name = f"{self.who['marker']} leaflet {self.documents}.txt"
        url = self._put(f"{self.who['marker']} leaflet number {self.documents}. " + "It tells about boats and gardens. " * 60, name)
        if url:
            self._follow("index", self.send("start index", "POST", "/rag/index/start", {"fileUrl": url, "filename": name}), "/rag/index/status")

    def _follow(self, what: str, started: dict | None, path: str) -> None:
        """Asks every two seconds, as the page does; after 40 seconds the page is closed."""
        if started is None:
            return
        self.seen.jobs[started["jobId"]] = what
        for _ in range(20):
            state = self.send(f"{what} status", "POST", path, {"jobId": started["jobId"]})
            if state is not None and state["status"] not in ("waiting", "running"):
                self.seen.answers[what, state["status"]] += 1
                return
            self.sleep(2)

    def something(self) -> None:
        self.random.choices([s for _, s in self.STEPS], [n for n, _ in self.STEPS])[0](self)


def steps(long_work: int = 5) -> tuple:
    """What people do, in percent. More long work means fewer questions."""
    return (75 - long_work, Person.ask), (15, Person.open_saved), (10, Person.upload), (long_work, Person.long_work)


Person.STEPS = steps()
