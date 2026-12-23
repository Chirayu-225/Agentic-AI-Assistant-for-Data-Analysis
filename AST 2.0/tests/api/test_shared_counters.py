"""
test_shared_counters.py - what the app counts holds for all its processes together.

Two real processes of the app on one throwaway PostgreSQL, started at the same moment:
  * 200 AI calls against a cap of 50 for everybody: exactly 50 are made, and the users' own counts add up to the same 50
  * the limit on requests: together as many as one process may
  * redoing one chart of a saved report: twice, however many try at once
Then in one process: midnight, the count of the old file, the end of a minute, a deleted account, and a database that is down
(no AI call is made without being counted). No real model is called.

Run from the "AST 2.0" folder:   python -m tests.api.test_shared_counters
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from concurrent.futures import ThreadPoolExecutor

from tests.support.fake_ai import declared
from tests.support import signed, signing

from security import sending  # noqa: E402
from storage.space import Person  # noqa: E402

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
CHART = {"title": "Amount by region", "spec": "bar of amount by region", "why": "1", "failed": True}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def load():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
        from llm import llm_provider as lp
    for k in list(os.environ):       # api.py loads the developer's settings: nothing from them may reach a provider here
        if k.startswith(("GEMINI_", "FALLBACK_", "GROQ_", "LLM_USER_", "LLM_DAILY_", "RATE_LIMIT_")):
            os.environ.pop(k)
    return api, lp


def child(user: str, dataset: str, report: str, folder: str):
    """One process of the app. Waits until all are ready, then does its share of each part."""
    api, lp = load()
    from llm import resilience
    from security import rate_limiter
    from storage import owner, saved
    from storage.space import personal
    user = personal(user)
    os.environ["LLM_DAILY_CALL_LIMIT"] = "50"
    made = []
    lp._call_groq = lambda prompt, *a, **k: made.append(1) or "ok"

    def ask(i):
        with owner.acting_for(user), sending.rules(sending.Rules()):
            try:
                return lp._call(declared(f"q{i}"), 0.1, "m")
            except lp.DailyLimitReached as e:
                return str(e)

    def redo(i):
        this = types.SimpleNamespace(owner=user, dataset=None)
        return api._count_redo(this, api.ChartRedoRequest(fileUrl="", filename="", reportId=report, **{k: CHART[k] for k in ("title", "spec")}), 1)
    api.saved.source_of = lambda _: saved.Source(saved.uuid.UUID(dataset), None)
    from storage import database
    with database.transaction(user) as c:
        c.execute("SELECT 1")
    open(os.path.join(folder, f"ready-{os.getpid()}"), "w").close()
    until = time.monotonic() + 60
    while not os.path.exists(os.path.join(folder, "go")):
        if time.monotonic() > until:
            raise SystemExit("never told to start")
        time.sleep(0.005)
    with ThreadPoolExecutor(8) as pool:
        said = list(pool.map(ask, range(100)))
        allowed = list(pool.map(lambda i: rate_limiter.check("heavy", signed_user)[0], range(20))) if (signed_user := os.environ["SAME_USER"]) else []
        redone = list(pool.map(redo, range(6))) if report else []
    print("RESULT " + json.dumps({"made": len(made), "refused": said.count(lp.CAP_REACHED), "breakers": resilience.breaker_stats() is not None,
                                  "allowed": allowed.count(True), "redone": [n for n in redone if n is not None and n <= 2]}))


def usage_refused(usage, who, day) -> bool:
    try:
        usage.take(Person(str(who)), day, 50)
        return False
    except usage.AllUsed:
        return True


def main():
    db = signed.database()
    api, lp = load()
    from auth import usage
    from security import rate_limiter
    from storage import database, owner, saved
    asha = signed.client(api)
    ben = asha.another("ben")
    root = db.connect("ast_owner", autocommit=True)
    count = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    calls = lambda: count("SELECT coalesce(sum(calls), 0) FROM usage_all")

    def clean():
        for table in ("usage_all", "usage_daily", "request_counts"):
            root.execute(f"DELETE FROM {table}")
        os.environ.pop("LLM_DAILY_CALL_LIMIT", None)

    print("== two processes at the same moment ==")
    up = asha.post("/upload", content=b"region,amount\nnorth,1\nsouth,2\n", headers={**H, "x-filename": "o.csv"}).json()
    asha.post("/profile", json={"fileUrl": up["url"], "filename": "o.csv"}, headers=H)
    dataset = str(count("SELECT id FROM datasets WHERE workspace_id = %s", asha.user_id))
    report = saved.uuid.uuid4()
    source = saved.Source(saved.uuid.UUID(dataset), None)
    saved.save_result(asha.user_id, report, saved.REPORT, "r", json.dumps({"success": True, "insights": [], "charts": [CHART], "followUps": []}), [source])
    clean()
    folder = tempfile.mkdtemp(prefix="counters_")
    env = {**os.environ, "SAME_USER": asha.user_id, "PYTHONUTF8": "1"}
    both = [subprocess.Popen([sys.executable, "-m", "tests.api.test_shared_counters", "child", who, dataset, str(report) if who == asha.user_id else "", folder],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
            for who in (asha.user_id, ben.user_id)]
    until = time.monotonic() + 90
    while len(os.listdir(folder)) < 2 and time.monotonic() < until and all(p.poll() is None for p in both):
        time.sleep(0.05)
    open(os.path.join(folder, "go"), "w").close()
    said = [p.communicate(timeout=120)[0] for p in both]
    got = [json.loads(line[7:]) for out in said for line in out.splitlines() if line.startswith("RESULT ")]
    if len(got) != 2:
        check("both processes finished", False, said)
        raise SystemExit(1)
    made = [g["made"] for g in got]
    check("200 AI calls against a cap of 50: exactly 50 are made", sum(made) == 50 and calls() == 50, (made, calls()))
    check("... by both processes, and the other 150 get the plain sentence", min(made) > 0 and sum(g["refused"] for g in got) == 150, got)
    check("... and the users' own counts add up to the same 50", count("SELECT sum(calls) FROM usage_daily") == 50, count("SELECT sum(calls) FROM usage_daily"))
    check("40 requests for one user against 4 a minute: 4 pass", sum(g["allowed"] for g in got) == 4, got)
    check("12 redos of one chart at once: 2", sorted(got[0]["redone"] + got[1]["redone"]) == [1, 2]
          and count("SELECT redo_counts FROM results WHERE id = %s", report) == {"0": 2}, (got, count("SELECT redo_counts FROM results WHERE id = %s", report)))

    print("\n== the last free place ==")
    clean()
    six = [signed.user_id(f"person{n}") for n in range(6)]
    signed.calls_so_far(49)
    with ThreadPoolExecutor(6) as pool:
        with db.connect("ast_owner") as holding:            # all six have looked before the first of them can count
            holding.execute("SELECT 1 FROM usage_all FOR UPDATE")

            def take(who):
                try:
                    return usage.take(Person(str(who)), lp._today(), 50)
                except usage.AllUsed:
                    return "all used"
            waiting = [pool.submit(take, who) for who in six]
            until = time.monotonic() + 20
            while count("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()") < 6 and time.monotonic() < until:
                time.sleep(0.02)
        got = [w.result() for w in waiting]
    check("six people want the last of 50 at the same moment: one gets it", got.count(None) == 1 and got.count("all used") == 5 and calls() == 50, (got, calls()))
    check("... and the other five are not charged for it", count("SELECT coalesce(sum(calls), 0) FROM usage_daily") == 1)

    print("\n== the first calls of a day ==")
    clean()

    class Between:
        """The connection of a call that looks for today's row, while another process makes that row right after the look."""
        def __init__(self, conn):
            self.conn, self.looks = conn, 0

        def execute(self, sql, *a):
            done = self.conn.execute(sql, *a)
            self.looks += sql.startswith("UPDATE usage_all")
            if sql.startswith("UPDATE usage_all") and self.looks == 1:
                root.execute("INSERT INTO usage_all (day, calls) VALUES (%s, 1)", (lp._today(),))
            return done
    try:
        with database.transaction(asha.user_id) as c:
            usage._take_for_all(Between(c), lp._today(), 50, dict)
        took = True
    except usage.AllUsed:
        took = False
    check("another process counts the first call of the day in between: this one counts too, and is not told that all are used", took and calls() == 2, (took, calls()))
    clean()
    signed.calls_so_far(50)
    check("... and on a day that is really used up it is", usage_refused(usage, asha.user_id, lp._today()) and calls() == 50, calls())

    print("\n== redoing a chart of a saved report ==")
    from analysis import auto_analyze_service as aa
    drawn, spent = [], {"yes": False}

    def draw(plan, *a, **k):
        if spent["yes"]:
            raise lp.DailyLimitReached(lp.CAP_REACHED)
        drawn.append(1)
        return {"title": plan["title"], "why": "1", "resultType": "error", "resultData": None, "error": None, "failed": True, "spec": plan["spec"]}
    real_draw, aa._run_one_chart = aa._run_one_chart, draw
    root.execute("UPDATE results SET redo_counts = '{}' WHERE id = %s", (report,))
    root.execute("DELETE FROM request_counts")
    redo = lambda: asha.post("/auto-analyze/chart", json={"fileUrl": up["url"], "filename": "o.csv", "reportId": str(report), **{k: CHART[k] for k in ("title", "spec", "why")}}, headers=H).json()
    kept = lambda: count("SELECT redo_counts FROM results WHERE id = %s", report)
    spent["yes"] = True
    r = redo()
    check("no AI call left: the plain sentence, and the redo is not used up", r.get("error") == lp.CAP_REACHED and kept() == {"0": 0}, (r, kept()))
    spent["yes"] = False
    one, two = redo(), redo()
    aa._redo_counts.clear()                 # nothing is remembered in this process, as after a restart
    three = redo()
    check("two are drawn, the third is refused without drawing, also after a restart", [r["redosLeft"] for r in (one, two, three)] == [1, 0, 0]
          and len(drawn) == 2 and three["chart"]["limitReached"] and kept() == {"0": 2} and not aa._redo_counts, (one, two, three, kept()))
    aa._run_one_chart = real_draw

    print("\n== the day, and the old file ==")
    made = []
    lp._call_groq = lambda prompt, *a, **k: made.append(1) or "ok"

    def ask():
        with owner.acting_for(asha.user_id), sending.rules(sending.Rules()):
            try:
                return lp._call(declared("q"), 0.1, "m")
            except (lp.DailyLimitReached, lp.CannotCount) as e:
                return str(e)
    clean()
    os.environ["LLM_DAILY_CALL_LIMIT"] = "2"
    today, day = lp._today, {"now": "2030-05-01"}
    lp._today = lambda: day["now"]
    try:
        check("two of two, the third is refused", [ask(), ask(), ask()] == ["ok", "ok", lp.CAP_REACHED] and len(made) == 2, made)
        day["now"] = "2030-05-02"
        check("after midnight it starts again, and yesterday stays", ask() == "ok" and count("SELECT calls FROM usage_all WHERE day = '2030-05-01'") == 2 and lp.usage_stats()["calls"] == 1)
        day["now"] = "2030-05-03"
        with open(lp._usage_path, "w", encoding="utf-8") as f:
            json.dump({"day": "2030-05-03", "calls": 1, "fallbackCalls": 1, "fallbackFailures": 0}, f)
        check("the old file of today is taken over: one of two is left", [ask(), ask()] == ["ok", lp.CAP_REACHED] and lp.usage_stats()["fallbackCalls"] == 1, lp.usage_stats())
        with open(lp._usage_path, "w", encoding="utf-8") as f:
            json.dump({"day": "2030-05-03", "calls": 0}, f)
        check("... once: what it says later does not matter", ask() == lp.CAP_REACHED)
        with open(lp._usage_path, encoding="utf-8") as f:
            check("... and the app does not write it", json.load(f) == {"day": "2030-05-03", "calls": 0})
        with open(lp._usage_path, "w", encoding="utf-8") as f:
            json.dump({"day": "2030-05-03", "calls": 2}, f)
        day["now"] = "2030-05-04"
        check("a file of another day counts for nothing", ask() == "ok" and lp.usage_stats()["calls"] == 1)
    finally:
        lp._today = today
        os.remove(lp._usage_path)

    print("\n== requests in a minute ==")
    clean()
    tries = lambda n, group="heavy", who=asha.user_id: [rate_limiter.check(group, who) for _ in range(n)]
    passed = lambda got: sum(ok for ok, _ in got)
    later = lambda s: root.execute("UPDATE request_counts SET started = started - make_interval(secs => %s)", (s,))
    first = tries(6)
    check("4 of 6 pass; the others are told to wait up to 75 s", passed(first) == 4 and all(60 < wait <= 75 for ok, wait in first if not ok), first)
    check("somebody else and another kind of request are not held up", passed(tries(4, who=ben.user_id)) == 4 and passed(tries(5, "medium")) == 5)
    later(first[-1][1] + 0.1)
    check("after exactly that wait one more passes, and no second one", passed(tries(2)) == 1)
    later(120)
    check("after two quiet minutes all 4 again", passed(tries(6)) == 4)
    clean()
    for _ in range(12):
        tries(4)
        later(125)
    check("the hour holds as well: 30, however they are spread", count("SELECT max(this_window) FROM request_counts WHERE window_s = 3600") == 30)
    stored = str(root.execute("SELECT limit_key FROM request_counts").fetchall())
    rate_limiter.check("light", f"{asha.user_id}:file:abc"), rate_limiter.check("ip", "203.0.113.9")
    check("the keys are hashes: no address and no user id in them", asha.user_id not in stored and count("SELECT count(*) FROM request_counts WHERE limit_key !~ '^[0-9a-f]{64}$'") == 0
          and count("SELECT count(*) FROM request_counts WHERE user_id IS NULL") == 1)
    from psycopg import errors
    try:
        with database.transaction(asha.user_id) as c:
            c.execute("DELETE FROM request_counts")
        check("the app cannot change the counts except by counting", False)
    except errors.InsufficientPrivilege:
        check("the app cannot change the counts except by counting", True)
    rate_limiter.check("light", ben.user_id)
    mine = count("SELECT count(*) FROM request_counts WHERE user_id = %s", asha.user_id)
    with database.transaction(ben.user_id) as c:
        c.execute("SELECT ast_erase_user()")
    check("a deleted account takes its counts along, and nobody else's", count("SELECT count(*) FROM request_counts WHERE user_id = %s", ben.user_id) == 0
          and count("SELECT count(*) FROM request_counts WHERE user_id = %s", asha.user_id) == mine > 0)
    check("... and a last request of it is no error", rate_limiter.check("light", ben.user_id) == (True, 0.0))

    print("\n== the database is down ==")
    clean()
    url, before = os.environ["AST_DATABASE_URL"], len(made)
    database.close()
    os.environ["AST_DATABASE_URL"] = "postgresql://ast_app@127.0.0.1:1/none"
    said = ask()
    check("no AI call is made uncounted: the plain sentence instead", said == database.UNAVAILABLE and len(made) == before, (said, len(made) - before))
    rate_limiter.limiter.reset()
    check("requests are still limited, by this process", passed(tries(6)) == 4)
    database.close()
    os.environ["AST_DATABASE_URL"] = url
    check("when it is back, it counts there again", ask() == "ok" and calls() == 1 and passed(tries(1)) == 1 and count("SELECT count(*) FROM request_counts") == 2)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    child(*sys.argv[2:]) if sys.argv[1:2] == ["child"] else main()
