"""
test_several_backends.py - the app as it is started: two backend processes on one port and a worker (python -m start).

Over HTTP. Each answer says which process gave it, so the test can choose the one it asks. "Turns" asks them in turn.
  * what is changed through one is used by the other: a cleaned table, a name, a deletion, a join result, a long job
  * Asha against Ben with their requests in turns: the same answer for Ben's id as for one that never existed
  * deleting an item and an account in turns: nothing of the marker text is left
  * one backend is killed: the other answers, the job that runs goes on, and a new one takes its place
  * everything is started again: all is still there
  * a connection wakes both, one gets it, and the other goes on answering
  * starting it twice is refused; files that were never recorded are removed at the start by one process at a time
  * the end: no backend is left, also when the start command is killed

It uses port 8100. Run from the "AST 2.0" folder:   python -m tests.api.test_several_backends
"""
import contextlib
import http.client
import itertools
import os
import signal
import socket
import sys
import tempfile
import time

import requests

from tests.support import signed, signing

os.environ.update(RATE_LIMIT_ENABLED="0", AST_QUERY_PLAN="0", PYTHON_SERVICE_SECRET=signing.SERVICE_SECRET,
                  AST_TEST_AI_LOG=os.path.join(tempfile.mkdtemp(prefix="ast_ai_"), "calls.jsonl"))
from tests.api import test_deleting as one  # noqa: E402
from tests.api.test_delete_everything import fill  # noqa: E402
from tests.jobs import test_start  # noqa: E402
from tests.jobs.test_worker import until  # noqa: E402
from tests.support import fake_ai, old_agent  # noqa: E402

FAIL = one.FAIL
check = one.check
URL = f"http://127.0.0.1:{test_start.PORT}"
ORDERS = b"order_id,customer_id,region,amount\n" + b"".join(b"%d,%d,%s,%d\n" % (i, i % 4, (b"North", b"South", b"Nrth", b"East")[i % 4], i * 10) for i in range(1, 41)) + b"41,1,South,210\n42,1,--,210\n"                 # the -- is what the list of changes has
PEOPLE = b"customer_id,country\n0,Peru\n1,Kenya\n2,Japan\n3,Chile\n"
CONTRACT = b"Ben's contract. The notice period is 30 days and the fee is 900 euros."
NOBODY = "00000000-0000-4000-8000-000000000000"


def _open(process=None, seconds=30):
    """An open connection to this process, or to any. A connection stays with the process that took it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        http = requests.Session()
        try:
            number = int(http.get(URL + "/health", timeout=20).headers["x-process"])
            if process in (None, number):
                return http, number
        except requests.RequestException:
            time.sleep(0.05)
        http.close()
    raise RuntimeError(f"no answer from process {process}")


_kept: dict[int, tuple[requests.Session, float]] = {}


def _to(process: int) -> requests.Session:
    """The connection used a moment ago. Kept only for a while: a new one could reach the other process."""
    http, used = _kept.get(process, (None, 0.0))
    if time.monotonic() - used > 3:
        http, _ = _open(process)
    _kept[process] = http, time.monotonic()
    return http


def processes() -> set[int]:
    try:
        return {_open(seconds=5)[1] for _ in range(24)}
    except RuntimeError:
        return set()


class Person:
    """A signed-in user. Asks the given processes in turn."""

    def __init__(self, name: str, *numbers: int):
        self.who, self.numbers = signed.account(name), numbers
        self.user_id = self.who[0]
        self._next = itertools.cycle(numbers)

    def at(self, number: int) -> "Person":
        other = object.__new__(Person)
        other.__dict__.update(self.__dict__, numbers=(number,), _next=itertools.cycle([number]))
        return other

    def request(self, method, path, json=None, content=None, headers=None):
        process = next(self._next)
        http = _to(process)
        sent = {**{k: v for k, v in (headers or {}).items() if k != "x-service-secret"}, **signing.headers(path.split("?")[0], *self.who)}
        r = http.request(method, URL + path, json=json, data=content, headers=sent, timeout=120)
        _kept[process] = http, time.monotonic()
        assert r.headers["x-process"] == str(process), "another process answered"
        return r

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def ask(self, path, body=None, method=None) -> dict:
        return self.request(method or ("GET" if body is None else "POST"), path, json=body).json()

    def file(self, data: bytes, name: str) -> dict:
        return {"fileUrl": self.post("/upload", content=data, headers={"x-filename": name}).json()["url"], "filename": name}


def main():
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", test_start.PORT)) == 0:
            print(f"SKIPPED: something is using port {test_start.PORT}")
            raise SystemExit(77)
    db = signed.database()
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *p: root.execute(sql, p).fetchall()
    from storage import job_queue
    everywhere = lambda word: [x for x in one.everywhere(db, word) if "ast_ai_" not in x]       # the stand-in's own list of calls

    from storage import local_store, work_locks
    folder = local_store.upload_dir(signed.user_id("asha"))
    os.makedirs(folder)
    lost = os.path.join(folder, "f" * 32 + ".bin")          # never recorded, and old
    with open(lost, "wb") as f:
        f.write(b"x")
    os.utime(lost, (1, 1))
    turn = work_locks.exclusive("sweep", "all", 5)
    turn.__enter__()                    # as if another backend were at it

    print("== two backends and a worker ==")
    app = test_start.Start({"AST_TEST_AI_HOLD": "planning an analysis@2", "AST_TEST_LIBRARY": ""})
    check("two processes answer on one port", until(lambda: len(processes()) == 2, 90), app.log[-10:])
    a, b = sorted(processes())
    check("... and a worker runs", until(job_queue.worker_is_running, 60))
    asha, ben = Person("asha", a, b), Person("ben", a, b)
    slow = 0.0
    for _ in range(300):                # each new connection wakes both; only one gets it, and the other must go on answering
        with socket.create_connection(("127.0.0.1", test_start.PORT)):
            for n in (a, b):
                began = time.monotonic()
                _to(n).get(URL + "/health", timeout=30)
                slow = max(slow, time.monotonic() - began)
    check(f"a connection that one of them takes does not hold up the other (slowest answer {slow:.2f} s)", slow < 3, slow)
    quiet = http.client.HTTPConnection("127.0.0.1", test_start.PORT, timeout=30)
    answers = []
    for pause in (6, 0):                # uvicorn closes a connection after five quiet seconds, and a request sent at that moment gets no answer
        with contextlib.suppress(OSError, http.client.HTTPException):
            quiet.request("GET", "/health")
            answers.append(quiet.getresponse().read())
        time.sleep(pause)
    check("a connection that was quiet for six seconds is still open", len(answers) == 2, answers)
    second = test_start.Start()
    check("started a second time on the same port: it says so and ends", second.p.wait(60) == 1 and second.said("is in use", 5) and processes() == {a, b}, second.log[-5:])

    print("\n== changed through one, used by the other ==")
    orders = ben.at(a).file(ORDERS, "orders.csv")
    total = lambda who: who.ask("/analyze", {**orders, "query": "what is the sum of amount?"})["resultData"]
    state = lambda who: ("is_large" in who.request("POST", "/profile", json=orders).text, total(who))
    before = state(ben.at(a)), state(ben.at(b))
    check("both answer about the uploaded file, and have it in memory now", before[0] == before[1] and before[0][0] is False and before[0][1], before)
    made = old_agent.left(ben.user_id, ben.at(a).ask("/datasets")["datasets"][0]["id"], lambda t: t.assign(region=t["region"].replace("Nrth", "North"), is_large=t["amount"] > 100))
    check("a worker makes a version with one more column: neither backend is told", made is not None)
    after = state(ben.at(b)), state(ben.at(a))
    check("the second uses the new version, although it had the old one in memory", after[0] == after[1] == (True, before[0][1]), (before, after))
    trail = [ben.at(n).ask("/clean/audit", {**orders, "scope": "agent"}) for n in (a, b)]
    check("... and both show the same list of changes", trail[0]["success"] and [t["total"] for t in trail][0] == trail[1]["total"] > 0, trail)
    number = ben.ask("/datasets")["datasets"][0]["id"]
    ben.at(b).ask(f"/datasets/{number}", {"name": "sales.csv"}, "PATCH")
    check("a new name", [d["name"] for d in ben.at(a).ask("/datasets")["datasets"]] == ["sales.csv"])
    ben.at(a).ask(f"/datasets/{number}", {"name": "orders.csv"}, "PATCH")
    people = ben.at(b).file(PEOPLE, "people.csv")
    tables = [{"alias": "orders", **orders}, {"alias": "people", **people}]
    joined = ben.at(a).ask("/multi-table/query", {"datasets": tables, "query": "orders with their country"})
    got = ben.at(b).post("/multi-table/result", json={"resultId": joined.get("resultId"), "kind": "csv"})
    check("a join made by one is downloaded from the other", joined.get("success") and "Kenya" in got.text, (joined, got.text[:200]))
    contract = ben.at(a).file(CONTRACT, "contract.txt")
    job = ben.at(a).ask("/rag/index/start", contract)["jobId"]
    until(lambda: ben.at(b).ask("/rag/index/status", {"jobId": job})["status"] not in ("waiting", "running"), 60)
    made = ben.at(b).ask("/rag/index/status", {"jobId": job})
    doc = ben.at(b).ask("/documents")["documents"][0]["id"]
    question = {"docId": doc, "filename": "contract.txt", "query": "the notice period?"}
    check("a document indexed by the worker answers in both", made["status"] == "done" and all(ben.at(n).ask("/rag/query", question)["success"] for n in (a, b)), made)
    job = ben.at(a).ask("/auto-analyze/start", orders)["jobId"]
    until(lambda: ben.at(b).ask("/jobs/status", {"jobId": job})["status"] not in ("waiting", "running"), 90)
    done = ben.at(b).ask("/jobs/status", {"jobId": job})
    check("an analysis started through one is followed through the other", done["status"] == "done" and ben.at(a).ask("/jobs/latest", orders)["jobs"]["auto_analyze"]["result"] == done["result"], done)

    print("\n== Asha asks for what is Ben's, in turns ==")
    answer = ben.ask("/history")["items"][0]["id"]
    result = joined["saved"]["id"]
    file = lambda url: {"fileUrl": url, "filename": "orders.csv"}
    unknown = "local://" + "0" * 32
    own = asha.file(PEOPLE, "mine.csv")
    wrong = []

    def same(method, his, none, body=lambda i: None):
        """Both processes, Ben's id and one that never existed: four times the same answer, and not a success."""
        got = [asha.at(n).request(method, path, json=json) for n in (a, b) for path, json in ((his[0], body(his[1])), (none[0], body(none[1])))]
        seen = {(r.status_code, r.content) for r in got}
        if len(seen) != 1 or got[0].json().get("success") is not False:
            wrong.append((method, his[0], [r.text[:120] for r in got]))
    kinds = {
        ("/profile", "/clean", "/pii/scan", "/data-checks", "/clean/fill", "/clean/audit", "/clean/audit/csv", "/clean/duplicates", "/auto-analyze", "/rag/index",
         "/rag/index/start", "/auto-analyze/start", "/jobs/latest"): (orders["fileUrl"], unknown, file),
        ("/analyze",): (orders["fileUrl"], unknown, lambda u: {**file(u), "query": "total"}),
        ("/clean/scale",): (orders["fileUrl"], unknown, lambda u: {**file(u), "columns": ["amount"]}),
        ("/auto-analyze/chart",): (orders["fileUrl"], unknown, lambda u: {**file(u), "title": "t", "spec": "s"}),
        ("/auto-analyze/follow-up",): (orders["fileUrl"], unknown, lambda u: {**file(u), "insights": [{"finding": "f", "action": "a"}], "question": "q"}),
        ("/multi-table/query",): (orders["fileUrl"], unknown, lambda u: {"query": "q", "datasets": [{"alias": "a", **own}, {"alias": "b", **file(u)}]}),
        ("/multi-table/result",): (joined["resultId"], "0" * 32, lambda i: {"resultId": i, "kind": "csv"}),
        ("/rag/index/status", "/rag/index/cancel", "/jobs/status", "/jobs/cancel"): (job, "0" * 32, lambda i: {"jobId": i}),
        ("/rag/query",): (doc, "0" * 32, lambda i: {**question, "docId": i}),
        ("/rag/insights",): (doc, "0" * 32, lambda i: {"docId": i, "filename": "contract.txt"}),
    }
    asked = 0
    for paths, (his, none, body) in kinds.items():
        for path in paths:
            same("POST", (path, his), (path, none), body)
            asked += 1
    for method, path, body in (("GET", "", None), ("GET", "/deletion", None), ("POST", "/open", {}), ("PATCH", "", {"name": "x"}), ("DELETE", "", None)):
        for kind, his in (("datasets", number), ("documents", doc), ("history", answer), ("results", result)):
            if (path == "/open" and kind in ("history", "results")) or (method == "PATCH" and kind != "datasets"):
                continue
            same(method, (f"/{kind}/{his}{path}", None), (f"/{kind}/{NOBODY}{path}", None), lambda _: body)
            asked += 1
    check(f"{asked} routes give the same answer for Ben's id and one that never existed, in both processes", asked >= 40 and not wrong, wrong[:3])
    check("her lists have nothing of his", [d["name"] for d in asha.ask("/datasets")["datasets"]] == ["mine.csv"] and all(asha.ask(p)["total"] == 0 for p in ("/history", "/results", "/documents")))
    check("... and his things are all still there", len(ben.ask("/datasets")["datasets"]) == 2 and ben.ask("/documents")["total"] == 1)

    print("\n== deleted, with every request to the other process ==")
    cleo = Person("cleo", a, b)
    user = fill(cleo, "MARKTURN")
    check("(planted)", len(everywhere("MARKTURN")) >= 5, everywhere("MARKTURN"))
    for n in (a, b):                        # both have it in memory
        cleo.at(n).ask("/analyze", {"fileUrl": "local://" + rows("SELECT file_sha256 FROM datasets WHERE id = %s", user["dataset"])[0][0][:32], "filename": "MARKTURN sales.csv", "query": "what is the sum of amount?"})
    check("a document is deleted through one", cleo.at(a).ask(f"/documents/{user['document']}", method="DELETE")["success"] and everywhere("MARKTURNDOC") == [], everywhere("MARKTURNDOC"))
    gone = cleo.at(b).ask("/rag/query", {"docId": user["document"], "filename": "x", "query": "?"})
    never = cleo.at(b).ask("/rag/query", {"docId": NOBODY, "filename": "x", "query": "?"})
    check("... the other says what it says about an id that never existed", gone == never and not gone["success"], (gone, never))
    check("the account is deleted through the other", cleo.at(b).ask("/me/delete", {"confirm": "DELETE"}) == {"success": True, "finished": True})
    check("... nothing of it is left, and both have signed it out", everywhere("MARKTURN") == everywhere(cleo.user_id) == [] and {cleo.at(n).get("/me").status_code for n in (a, b)} == {401}, everywhere("MARKTURN"))
    check("Ben's things are untouched", state(ben) == after[0] and ben.ask("/rag/query", question)["success"])

    print("\n== one backend is killed while a job runs ==")
    job = ben.at(a).ask("/auto-analyze/start", {**people})["jobId"]
    check("(the worker is at it, and waits for the AI)", until(lambda: ben.at(b).ask("/jobs/status", {"jobId": job}).get("aiCalls"), 60), app.log[-5:])
    os.kill(a, signal.SIGTERM)
    check("the other one answers at once", ben.at(b).ask("/datasets")["total"] == 2)
    check("a new one takes its place", until(lambda: len(processes()) == 2 and a not in processes(), 90), (a, processes(), app.log[-10:]))
    a = next(iter(processes() - {b}))
    ben.numbers, ben._next = (a, b), itertools.cycle((a, b))
    st = ben.at(a).ask("/jobs/status", {"jobId": job})
    check("... which did not touch the job that runs", st["status"] == "running" and rows("SELECT attempt, status FROM jobs WHERE id = %s", job) == [(1, "running")], st)
    check("... and uses the cleaned version", state(ben.at(a)) == after[0])
    asked = len(fake_ai.calls())
    app.go()
    check("the job ends as if nothing had happened", until(lambda: ben.at(a).ask("/jobs/status", {"jobId": job})["status"] not in ("waiting", "running"), 60)
          and ben.at(a).ask("/jobs/status", {"jobId": job})["status"] == "done", (ben.at(a).ask("/jobs/status", {"jobId": job}), asked))

    print("\n== everything is started again ==")
    seen = lambda: {p: ben.ask(p) for p in ("/datasets", "/documents", "/history", "/results")}
    until(lambda: ben.ask("/results")["total"] >= 2)
    kept = seen()
    check("a file that was never recorded is left alone while another process has the turn to look for them", os.path.exists(lost))
    turn.__exit__(None, None, None)
    app.p.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGINT))
    code = app.p.wait(60)
    check("told to end: no process is left", until(lambda: not test_start.answers() and not job_queue.worker_is_running(), 20), (code, app.log[-10:]))
    app = test_start.Start({"AST_TEST_LIBRARY": ""})
    check("(two backends again)", until(lambda: len(processes()) == 2, 90), app.log[-10:])
    a, b = sorted(processes())
    ben.numbers, ben._next = (a, b), itertools.cycle((a, b))
    check("lists, answers and reports are as they were, in both", seen() == kept and seen() == kept, (seen(), kept))
    check("... the cleaned version and the document too", {state(ben.at(n)) for n in (a, b)} == {after[0]} and all(ben.at(n).ask("/rag/query", question)["success"] for n in (a, b)))
    check("... and the lost file was removed at the start", until(lambda: not os.path.exists(lost)))
    check("the audit chain holds after the writes of all processes", one.chain_holds())
    app.kill()
    check("the start command is killed: both backends and the worker end by themselves", until(lambda: not test_start.answers() and not job_queue.worker_is_running(), 30), app.log[-10:])
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    try:
        main()
    finally:                            # also after a failure: nothing may keep the port
        for p in test_start.STARTED:
            p.kill()
