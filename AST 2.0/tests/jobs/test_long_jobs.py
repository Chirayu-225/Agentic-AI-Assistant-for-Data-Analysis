"""
test_long_jobs.py - Auto-Analyze in real worker processes, when something comes in between.

  * documents of others are indexed while long jobs run, and two people's long jobs run side by side
  * a worker is killed after it asked the AI: interrupted, no call is made again by itself, and "Run again" works
  * a worker is told to end: before its first AI call the job waits again, after it the job is interrupted
  * cancelled in the middle: no further AI call, and the data is as it was
  * the dataset or the whole account is deleted while a job runs and another waits: nothing is left

Run from the "AST 2.0" folder:   python -m tests.jobs.test_long_jobs
"""
import os
import sys
import tempfile
import threading
import time

from tests.support import signed

os.environ.update(RATE_LIMIT_ENABLED="0", AST_TEST_AI_LOG=os.path.join(tempfile.mkdtemp(prefix="ast_ai_"), "calls.jsonl"))
from tests.support import fake_ai  # noqa: E402
from tests.jobs import test_dataset_jobs as same  # noqa: E402
from tests.jobs.test_worker import Process, until  # noqa: E402

check, send, ended, file_of, FAIL = same.check, same.send, same.ended, same.file_of, same.FAIL


def table(mark: str) -> bytes:
    return ("order_id,region,amount,note\n" + "\n".join(f"{n},{same.REGIONS[n % 4]},{n * 5},{mark}{n}" for n in range(1, 41)) + "\n").encode()


def main():
    db = signed.database()
    api = same.start_api()
    from storage import datasets
    from tests.api import test_deleting
    everywhere = lambda db, word: [x for x in test_deleting.everywhere(db, word) if "ast_ai_" not in x]        # the stand-in's own list of calls
    asha = signed.client(api)
    ben, cleo = asha.another("ben"), asha.another("cleo")
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *p: root.execute(sql, p).fetchall()
    status = lambda who, job: send(who, "/jobs/status", {"jobId": job})
    calls_of = lambda who: sum(c["who"] == who.user_id for c in fake_ai.calls())
    had = {}

    def start(who, f, what="auto-analyze"):
        n = calls_of(who)
        job = send(who, f"/{what}/start", f)["jobId"]
        had.setdefault(job, n)
        return job
    asked = lambda: len(fake_ai.calls())
    used = lambda who: (rows("SELECT calls FROM usage_daily WHERE user_id = %s", who.user_id) or [(0,)])[0][0]
    running = lambda who, job: until(lambda: status(who, job).get("aiCalls") and calls_of(who) > had[job])         # a job says that it asks just before it does

    def index(who, name, text):
        f = file_of(who, (text * 30).encode(), name)
        job = send(who, "/rag/index/start", f)["jobId"]
        began = time.monotonic()
        until(lambda: send(who, "/rag/index/status", {"jobId": job})["status"] not in ("waiting", "running"))
        return send(who, "/rag/index/status", {"jobId": job})["status"], time.monotonic() - began

    print("== long jobs and documents ==")
    p = Process(AST_TEST_AI_HOLD="planning an analysis")
    a, b = file_of(asha, table("MARKA"), "a.csv"), file_of(ben, table("MARKB"), "b.csv")
    held = start(asha, a)
    check("(Asha's analysis waits for the AI)", running(asha, held), p.log[-5:])
    got, took = index(cleo, "c.txt", "Boats and pumps. ")
    check(f"Cleo's document is indexed meanwhile ({took:.1f} s)", got == "done" and status(asha, held)["status"] == "running" and took < 15, (got, took))
    got, took = index(asha, "own.txt", "Valves and hoses. ")
    check(f"... and so is Asha's own ({took:.1f} s)", got == "done" and status(asha, held)["status"] == "running", (got, took))
    done = ended(ben, start(ben, b))
    check("Ben's analysis runs beside hers", done["status"] == "done" and done["result"]["success"] and status(asha, held)["status"] == "running", done)
    a2 = file_of(asha, table("MARKC"), "a2.csv")
    second = start(asha, a2)
    time.sleep(1)
    st = status(asha, second)
    check("a second long one of the same user waits for her first", (st["status"], st["worker"]) == ("waiting", True), st)
    check("started again while it runs: the same job, nothing twice", start(asha, a) == held)

    print("\n== killed ==")
    before, mine = asked(), used(asha)
    p.kill()
    root.execute("UPDATE jobs SET lease_until = now() - interval '1 second' WHERE id = %s", (held,))       # 45 seconds later
    st = status(asha, held)
    check("the page says that it was interrupted and offers to run it again", (st["status"], st["canRunAgain"], st["cancelled"]) == ("interrupted", True, False) and "no AI call is made twice" in st["error"], st)
    p = Process(AST_TEST_AI_HOLD="planning an analysis")
    check("(another worker takes the job that waited)", running(asha, second), p.log[-5:])
    check("the interrupted one is not started by itself: no planning call again", sum("planning an analysis" in c["prompt"] for c in fake_ai.calls()[before:]) <= 1
          and rows("SELECT status, attempt FROM jobs WHERE id = %s", held) == [("interrupted", 1)], rows("SELECT status, attempt FROM jobs WHERE id = %s", held))
    check("opened again, the page finds each at its own file", [{k: v["status"] for k, v in send(asha, "/jobs/latest", f)["jobs"].items()} for f in (a, a2)] == [{"auto_analyze": "interrupted"}, {"auto_analyze": "running"}], send(asha, "/jobs/latest", a))

    print("\n== cancelled in the middle ==")
    until(lambda: any("planning an analysis" in c["prompt"] for c in fake_ai.calls()[before:]))
    check("(that one call is of the job that waited)", sum("planning an analysis" in c["prompt"] for c in fake_ai.calls()[before:]) == 1 and rows("SELECT attempt FROM jobs WHERE id = %s", held) == [(1,)])
    dataset = next(x for x in datasets.list_all(asha.user_id)[0] if x.name == "a2.csv")
    check("cancelled", send(asha, "/jobs/cancel", {"jobId": second}) == {"success": True, "cancelled": True} and status(asha, second)["cancelled"] is True and "was cancelled" in status(asha, second)["error"], status(asha, second))
    check("... and that the data was not changed", status(asha, second)["error"] == "Auto-Analyze was cancelled. Your data was not changed.", status(asha, second)["error"])
    now = asked()
    p.go()
    check("(the worker drops it)", p.said("cancelled"), p.log[-5:])
    check("no further AI call, and the data is as it was", asked() == now and datasets.get(asha.user_id, str(dataset.id)).version in (None, dataset.version)
          and rows("SELECT count(*) FROM dataset_versions WHERE dataset_id = %s AND version_no > 1", dataset.id) == [(0,)], (asked(), now))
    again = ended(asha, start(asha, a))
    check("run again: it works, and every call counted once", again["status"] == "done" and again["result"]["success"] and used(asha) == sum(c["who"] == asha.user_id for c in fake_ai.calls()), (again, used(asha), mine))
    p.end()

    print("\n== told to end ==")
    p = Process(AST_TEST_AI_HOLD="planning an analysis")
    d = file_of(ben, table("MARKD"), "d.csv")
    before = asked()
    job = start(ben, d)
    running(ben, job)
    until(lambda: any(c["who"] == ben.user_id and "planning an analysis" in c["prompt"] for c in fake_ai.calls()[before:]))        # it runs a moment before it asks
    now, took = asked(), time.monotonic()
    code = p.end()
    took = time.monotonic() - took
    st = status(ben, job)
    check(f"it had asked the AI: it ends at once ({took:.1f} s) and the job is interrupted, not repeated", code == 0 and took < 12 and st["status"] == "interrupted" and asked() == now, (code, took, st))
    from jobs import worker as app_worker
    from jobs.lease import Lease
    from storage import job_queue
    job = start(ben, d)
    taken = job_queue.take(job_queue.LONG)
    app_worker.let_go(Lease(taken))
    check("it had not asked yet: the job waits again", str(taken.id) == job and status(ben, job)["status"] == "waiting", status(ben, job))
    send(ben, "/jobs/cancel", {"jobId": job})
    check("a waiting job is cancelled", status(ben, job)["cancelled"] is True)

    print("\n== deleted ==")
    p = Process(AST_TEST_AI_HOLD="planning an analysis")
    gone = file_of(ben, table("MARKGONE"), "gone.csv")
    dataset = next(x for x in datasets.list_all(ben.user_id)[0] if x.name == "gone.csv")
    before = asked()
    job, waits = start(ben, gone), str(job_queue.start(ben.user_id, job_queue.CLEAN, dataset.id)[0])
    check("(one runs, one waits)", until(lambda: any("planning an analysis" in c["prompt"] and c["who"] == ben.user_id for c in fake_ai.calls()[before:])) and status(ben, waits)["status"] == "waiting", p.log[-4:])
    out = send(ben, f"/datasets/{dataset.id}", method="DELETE")
    now = asked()
    check("the dataset is deleted, and both jobs with it", out == {"success": True} and [status(ben, j)["status"] for j in (job, waits)] == ["lost", "lost"], out)
    p.go()
    check("(the worker drops it)", until(lambda: any("deletion" in line or "cancelled" in line for line in p.log)), p.log[-4:])
    check("... no further AI call, and nothing is left", asked() == now and until(lambda: everywhere(db, "MARKGONE") == [], 20), (asked(), now, everywhere(db, "MARKGONE")))
    p.end()
    p = Process(AST_TEST_AI_HOLD="planning an analysis")
    every, other = file_of(cleo, table("MARKALL"), "all.csv"), file_of(cleo, table("MARKWAIT"), "wait.csv")
    before = asked()
    job, waits = start(cleo, every), start(cleo, other)
    running(cleo, job)
    until(lambda: any(c["who"] == cleo.user_id and "planning an analysis" in c["prompt"] for c in fake_ai.calls()[before:]))        # it runs a moment before it asks
    now, seen = asked(), []

    def let_go_when_it_is_being_deleted():               # not after a fixed time: before the deletion has begun, another call is right
        with db.connect("ast_owner", autocommit=True) as own:
            seen.append(until(lambda: own.execute("SELECT erasing FROM users WHERE id = %s", (cleo.user_id,)).fetchone() in ((True,), None), 30))
        p.go()
    threading.Thread(target=let_go_when_it_is_being_deleted).start()
    out = send(cleo, "/me/delete", {"confirm": "DELETE"})
    left = lambda: everywhere(db, "MARKALL") + everywhere(db, "MARKWAIT") + everywhere(db, cleo.user_id)
    check("the account is deleted with one job running and one waiting: nothing is left", out == {"success": True, "finished": True} and until(lambda: left() == [], 30), (out, left(), p.log[-4:]))
    check("... and no further AI call was made", asked() == now and seen == [True], (asked(), now, seen, [(c["who"] == cleo.user_id, c["prompt"][:60]) for c in fake_ai.calls()[now - 1:]]))
    check("... the worker works on for others", ended(ben, start(ben, d))["status"] == "done", p.log[-4:])
    p.end()
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
