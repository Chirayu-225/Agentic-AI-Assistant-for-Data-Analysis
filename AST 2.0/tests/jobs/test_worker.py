"""
test_worker.py - real worker processes (jobs/worker.py), with the backend in this process.

  * no worker: the page is told so, and the document is indexed as soon as one runs
  * three workers: every document is indexed once, each in its user's folder, and answers questions
  * a worker that is killed: another one does its job; one that comes back late saves nothing
  * a worker that is told to end puts its job back
  * cancelling, deleting the document and deleting the account while a worker is at it: nothing of the text is left

Run from the "AST 2.0" folder:   python -m tests.jobs.test_worker
"""
import os
import subprocess
import sys
import threading
import time

from tests import ROOT
from tests.api import test_documents as docs
from tests.api.test_deleting import everywhere
from tests.support import signed

FAIL, check, send = docs.FAIL, docs.check, docs.send
os.environ["RATE_LIMIT_ENABLED"] = "0"


def until(what, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.03)
    return bool(what())


class Process:
    """A worker. `hold`: it stops while it embeds a text with this word, until go()."""

    def __init__(self, hold="", lease="", module="tests.support.job_worker", args=("--with-parent",), **more):
        self.go_file = os.path.join(os.environ["AST_TEST_STATE"], f"go{id(self)}")
        self.log = []
        self.p = subprocess.Popen([sys.executable, "-m", module, *args], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                  env={**os.environ, "PYTHONUTF8": "1", "AST_TEST_HOLD": hold, "AST_TEST_GO": self.go_file, "AST_TEST_LEASE": lease, **more})
        threading.Thread(target=lambda: [self.log.append(line) for line in self.p.stdout], daemon=True).start()

    def said(self, what, seconds=60):
        return until(lambda: any(what in line for line in self.log), seconds)

    def go(self):
        with open(self.go_file, "w"):
            pass

    def end(self):
        """As the start command ends it: the pipe closes."""
        self.p.stdin.close()
        return self.p.wait(30)

    def kill(self):
        self.p.kill()
        self.p.wait(20)


def main():
    db = signed.database()
    api = docs.start(worker=False)
    from rag import index_files
    from storage import documents
    asha = signed.client(api)
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *p: root.execute(sql, p).fetchall()

    def upload(who, text, name):
        return who.post("/upload", content=text.encode(), headers={**docs.H, "x-filename": name}).json()["url"]

    def begin(who, text, name, again=False):
        out = send(who, "/rag/index/start", {"fileUrl": upload(who, text, name), "filename": name, "again": again}).json()
        return out["jobId"]
    status = lambda who, job: send(who, "/rag/index/status", {"jobId": job}).json()
    ended = lambda who, job: until(lambda: status(who, job)["status"] not in ("waiting", "running"))
    files = lambda who, job: sorted(os.listdir(os.path.join(index_files.index_dir(who.user_id), job.replace("-", "")))) if os.path.isdir(os.path.join(index_files.index_dir(who.user_id), job.replace("-", ""))) else []
    workers = [Process(), Process(), Process()]             # they start while the first part runs without any
    early = begin(asha, "MARKEARLY words about boats. " * 30, "early.txt") if not any(p.log for p in workers) else None

    print("== three workers ==")
    check("(they are ready)", all(p.said("ready") for p in workers), [p.log[-3:] for p in workers])
    people = [asha.another(f"w{i}") for i in range(4)]
    texts = {(w.user_id, n): f"MARKW{i}N{n} plan number {n}. The fee is {i}{n} euros. " * 30 for i, w in enumerate(people) for n in range(3)}
    jobs = {(w.user_id, n): (w, begin(w, texts[w.user_id, n], f"plan {n}.txt")) for w in people for n in range(3)}
    check("twelve documents of four users are all indexed", all(ended(w, j) for w, j in jobs.values()) and all(status(w, j)["result"]["success"] for w, j in jobs.values()), [status(w, j) for w, j in jobs.values()][:3])
    check("... each once", rows("SELECT count(*), max(attempt) FROM jobs j JOIN documents d ON d.id = j.document_id WHERE d.name LIKE 'plan%%'") == [(12, 1)] and all(len(files(w, j)) == 2 for w, j in jobs.values()))
    said = "".join("".join(p.log) for p in workers)
    check("... by more than one of them, and their logs name no file and no text", sum("done" in "".join(p.log) for p in workers) >= 2 and "plan " not in said and "euros" not in said, said[-600:])
    w, j = jobs[people[1].user_id, 2]
    answer = send(w, "/rag/query", {"docId": j, "filename": "plan 2.txt", "query": "the fee?"}).json()
    check("what a worker indexed answers in the backend, from that text", answer["success"] and "MARKW1N2" in answer["sources"][0]["text"], answer)
    check("the document that was started before they were ready is done too", early is None or ended(asha, early))
    entries = [e for e in signed.audit_entries() if e.get("event") == "pii_scan"]
    actor = {str(a) for a, in rows("SELECT audit_actor FROM users WHERE id = %s", people[0].user_id)}
    check("the personal-data scans are on record for the right user", sum(e.get("actor") in actor for e in entries) == 3, entries[:2])

    print("\n== told to end ==")
    codes = [p.end() for p in workers[1:]]
    check("two of them end when the pipe closes", codes == [0, 0], codes)
    check("the page still knows that one runs", (lambda j: (status(asha, j).get("worker") is not False) and ended(asha, j))(begin(asha, "MARKONE " * 40, "one.txt")))
    workers[0].kill()
    job = begin(asha, "MARKNONE words. " * 40, "none.txt")
    st = status(asha, job)
    check("the last one was killed: the page is told at once that none runs", (st["status"], st["before"], st["worker"]) == ("waiting", 0, False), st)
    opened = send(asha, f"/documents/{job}/open", {}).json()
    check("... the document opens as being indexed, so that the page can follow it", opened["status"] == "indexing" and opened["fileUrl"], opened)
    p = Process(hold="MARKNONE")
    check("(one starts and takes it)", p.said("EMBEDDING MARKNONE") and until(lambda: status(asha, job).get("stage") == "embedding"), p.log)
    check("... its stage is shown", status(asha, job)["status"] == "running" and status(asha, job)["total"] >= 1, status(asha, job))
    took = time.monotonic()
    code, took = p.end(), time.monotonic() - took
    st = status(asha, job)
    check(f"told to end in the middle of it: it ends ({took:.1f} s) and the job waits again", code == 0 and took < 10 and st["status"] == "waiting" and rows("SELECT crashes FROM jobs WHERE document_id = %s", job) == [(0,)], (code, took, st))

    print("\n== killed, and late ==")
    p = Process(hold="MARKNONE", lease="2,0.5")
    p.said("EMBEDDING MARKNONE")
    p.kill()
    dead = time.monotonic()
    late = Process(hold="MARKNONE", lease="2,60")          # it does not renew, so it loses the job while it is held
    check("a worker is killed: another one starts its job again by itself", late.said("EMBEDDING MARKNONE"), late.log)
    print(f"      ({time.monotonic() - dead:.1f} s later, with a lease of 2 s)")
    with root.transaction():                                # the first crash was that kill; this one is about being late, not about the second try
        root.execute("UPDATE jobs SET crashes = 0 WHERE document_id = %s", (job,))
    time.sleep(2.2)
    other = Process()
    check("... and that one is late: a third one has the job, and finishes it", ended(asha, job) and status(asha, job)["result"]["success"], (status(asha, job), other.log))
    index = documents.get(asha.user_id, job).index
    late.go()
    check("the late one saves nothing", late.said("taken by another worker") and documents.get(asha.user_id, job).index == index and len(files(asha, job)) == 2, (late.log[-3:], files(asha, job)))
    check("... and what counts answers", send(asha, "/rag/query", {"docId": job, "filename": "none.txt", "query": "words?"}).json()["success"])
    late.end(), other.end()

    print("\n== cancelled and deleted while a worker is at it ==")
    ben = asha.another("ben")
    p = Process(hold="MARKHELD")
    p.said("ready")
    job = begin(ben, "MARKHELD one. " * 40, "held.txt")
    p.said("EMBEDDING MARKHELD")
    queued = begin(ben, "MARKQUEUED two. " * 40, "queued.txt")
    check("the second document of the same user waits for the first", status(ben, queued)["before"] == 1, status(ben, queued))
    check("Asha cannot cancel Ben's", send(asha, "/rag/index/cancel", {"jobId": job}).json() == send(asha, "/rag/index/cancel", {"jobId": "0" * 32}).json() and status(ben, job)["status"] == "running")
    check("cancelled while it runs: the page is told at once, with a way to index it", send(ben, "/rag/index/cancel", {"jobId": job}).json() == {"success": True, "cancelled": True}
          and status(ben, job)["status"] == "interrupted" and status(ben, job)["canIndexAgain"] is True and "cancelled" in status(ben, job)["error"], status(ben, job))
    check("... a second time there is nothing to cancel", send(ben, "/rag/index/cancel", {"jobId": job}).json() == {"success": True, "cancelled": False})
    p.go()
    check("the worker drops it, saves nothing, and goes on with the next", p.said("cancelled") and ended(ben, queued) and status(ben, queued)["result"]["success"] and files(ben, job) == [], (p.log[-4:], files(ben, job)))
    p.end()
    p = Process(hold="MARKGONE")
    p.said("ready")
    job = begin(ben, "MARKGONE three. " * 40, "gone.txt")
    p.said("EMBEDDING MARKGONE")
    later = begin(ben, "MARKLATER four. " * 40, "later.txt")
    threading.Timer(0.7, p.go).start()
    began = time.monotonic()
    out = send(ben, f"/documents/{job}", method="DELETE").json()
    check("a document is deleted while a worker indexes it, once that has stopped", out == {"success": True} and time.monotonic() - began > 0.6, (out, time.monotonic() - began))
    check("... nothing of its text is left, and its job is gone", until(lambda: everywhere(db, "MARKGONE") == []) and rows("SELECT count(*) FROM jobs WHERE document_id = %s", job) == [(0,)], everywhere(db, "MARKGONE"))
    check("... the worker goes on with the next", ended(ben, later) and status(ben, later)["result"]["success"], (p.log[-4:], status(ben, later)))
    p.end()
    cleo = asha.another("cleo")
    p = Process(hold="MARKALL")
    p.said("ready")
    begin(cleo, "MARKALL five. " * 40, "all.txt")
    p.said("EMBEDDING MARKALL")
    begin(cleo, "MARKWAITS six. " * 40, "waits.txt")
    threading.Timer(0.7, p.go).start()
    out = send(cleo, "/me/delete", {"confirm": "DELETE"}).json()
    left = lambda: everywhere(db, "MARKALL") + everywhere(db, "MARKWAITS") + everywhere(db, cleo.user_id)
    check("an account is deleted with one job running and one waiting: nothing is left", out == {"success": True, "finished": True} and until(lambda: left() == []) and "EMBEDDING MARKWAITS" not in "".join(p.log), (out, left(), p.log[-4:]))
    check("... and the worker works on for others", ended(asha, begin(asha, "MARKOTHER " * 40, "other.txt")))
    p.end()
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
