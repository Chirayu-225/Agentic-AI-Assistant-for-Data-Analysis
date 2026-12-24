"""
test_load_rules.py - the load test (loadtest/) keeps its own rules, and its checks see what is wrong. Locust is not needed.

  * a connection that would leave this computer is refused before a name is looked up, written down, and makes a run fail
  * the site's processes get no key of an AI provider and no address of a real database, and .env is not read
  * six people for a short while, one of them flooding: nothing is wrong, and the flood is held back
  * the same checks find: a wrong count, a job that did not end once, somebody else's marker, a server error

It uses port 8100. Run from the "AST 2.0" folder:   python -m tests.loadtest.test_load_rules
"""
import json
import os
import socket
import sys
import threading
import time

import requests

os.environ["GROQ_API_KEY"] = os.environ["GEMINI_API_KEY"] = os.environ["DATABASE_URL"] = "planted-value"       # as in a developer's shell
from loadtest import checks, guard, model, person  # noqa: E402
from loadtest.site import PORT, Site, environment  # noqa: E402

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def refused(what) -> bool:
    try:
        what()
        return False
    except PermissionError:
        return True


def go(site: Site, seconds: float, flood: bool = False) -> dict:
    """Everybody at once, for a while. The last one asks without a pause when `flood`."""
    with open(site.people_file, encoding="utf-8") as f:
        about = json.load(f)
    seen, end, threads = person.Seen(), time.monotonic() + seconds, []

    def refused():
        return any(step == "ask" and how == "too many requests" for step, how, _ in seen.as_dict()["answers"])

    def live(who, busy):
        me = person.Person(requests.Session(), about, who, seen, sleep=lambda s: time.sleep(min(s, 0.5)))
        me.arrive()
        if not busy:
            me.index(), me.ask()
            me.seen.jobs[me.send("start report", "POST", "/auto-analyze/start", me.file)["jobId"]] = "report"      # and the page is closed
        while time.monotonic() < end or (busy and not refused() and time.monotonic() < end + 38):     # a busy computer needs longer for 21 questions
            me.ask() if busy else me.something()
            time.sleep(0 if busy else 0.3)
    people = about["people"]
    for n, who in enumerate(people):
        busy = flood and n == len(people) - 1
        threads += [threading.Thread(target=live, args=(who, busy)) for _ in range(12 if busy else 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return seen.as_dict()


def main():
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print(f"SKIPPED: something is using port {PORT}")
            raise SystemExit(77)

    print("== the settings of the site ==")
    env = environment("x", "normal", 5, 5)
    check("no key and no real database reach its processes", "planted-value" not in env.values() and not any(k.startswith(("GROQ_", "GEMINI_", "FALLBACK_")) for k in env) and "DATABASE_URL" not in env,
          [k for k, v in env.items() if v == "planted-value"])

    print("\n== six people, one of them asks far too much ==")
    with Site(6) as site:
        seen = go(site, 12, flood=True)
        found = checks.wrong(site, seen, 0.5)
        check("nothing is wrong", found == [], found)
        count = {(step, how): n for step, how, n in seen["answers"]}
        flooding = site.people[-1]["user"]
        by = {who: n for who, step, n in seen["accepted"] if step == "ask"}
        check("the flood is held back at 20 questions a minute", count.get(("ask", "too many requests"), 0) > 0 and by[flooding] <= 40, (count, by))
        check("... and the others are not", all(by.get(p["user"], 0) > 0 for p in site.people[:-1]), by)
        with site.db.connect("ast_owner") as conn:
            jobs = dict(conn.execute("SELECT kind, count(*) FROM jobs WHERE status = 'done' GROUP BY kind").fetchall())
        begun = [{"index": "index_document", "report": "auto_analyze"}[what] for what in seen["jobs"].values()]            # five of each, and what somebody chose by chance
        check("(every job that somebody began was done, and AI calls made)", jobs == {k: begun.count(k) for k in ("index_document", "auto_analyze")} and min(jobs.values()) >= 5 and len(model.calls(site.folder)) > 10, (jobs, begun))

        print("\n== the checks see what is wrong ==")
        with site.db.connect("ast_owner", autocommit=True) as conn:
            sees = lambda words, **more: any(words in w for w in checks.wrong(site, {**seen, **more}, 0.5))
            somebody, other = site.people[0]["user"], site.people[1]["marker"]
            with open(os.path.join(site.folder, "calls-0.jsonl"), "a", encoding="utf-8") as f:
                print('{"what": "asked"}\n{"what": "refused"}', file=f, flush=True)
                check("a refused call that was not counted is right", not sees("AI calls were counted"))
                print('{"what": "asked"}\n{"what": "failed"}', file=f, flush=True)
            check("a failed call that was not counted is wrong", sees("AI calls were counted"))
            conn.execute("UPDATE usage_daily SET calls = calls + 2 WHERE user_id = %s", (somebody,))
            check("two AI calls more for one person than for everybody", sees("the calls of everybody are") and sees("AI calls were counted"))
            conn.execute("UPDATE usage_daily SET calls = 101 WHERE user_id = %s", (somebody,))
            check("a person over the limit", sees("over the limit of 100"))
            conn.execute("UPDATE datasets SET name = %s WHERE id = (SELECT id FROM datasets WHERE workspace_id = %s LIMIT 1)", (f"{other} x.csv", somebody))
            check("a row with the marker of somebody else", sees("a row in datasets of MARK000X has ['MARK001X']"))
            job, report = conn.execute("SELECT id, kind = 'auto_analyze' FROM jobs WHERE status = 'done' LIMIT 1").fetchone()
            site.log.append(f"[worker] job {job} done (0.1 s)\n")
            check("a job that ended twice", sees("ended 2 times"))
            from storage import saved
            failed, of = conn.execute("SELECT id, workspace_id FROM jobs WHERE status = 'done' AND kind = 'index_document' LIMIT 1").fetchone()
            why = lambda error: conn.execute("INSERT INTO job_results (job_id, workspace_id, response) VALUES (%s, %s, %s) ON CONFLICT (job_id) DO UPDATE SET response = EXCLUDED.response",
                                             (failed, of, saved.pack({}, json.dumps({"error": error}))))
            conn.execute("UPDATE jobs SET status = 'failed' WHERE id = %s", (failed,))
            why("The daily AI usage limit is reached.")
            check("a job that failed, saying that the limit was reached when it was not", sees("is failed"))
            cap, site.cap = site.cap, conn.execute("SELECT calls FROM usage_all").fetchone()[0]
            check("... it is right when the calls of the day really are used up", not sees("is failed"))
            why("Something else.")
            check("... but not with another reason", sees("is failed"))
            site.cap = cap
            conn.execute("DELETE FROM job_results WHERE job_id = %s", (failed,))
            conn.execute("UPDATE jobs SET status = 'done' WHERE id = %s", (failed,))
            conn.execute("DELETE FROM results WHERE kind = 'auto_analyze'")
            check("a report that was not saved", sees("and 0 are saved"))
            check("a job that is lost", sees("jobs are lost", jobs={**seen["jobs"], person.NOBODY: "index"}))
            check("one person with too many questions let through", sees("at most 30 are right", accepted=[[somebody, "ask", 31]]))
        me = person.Person(None, {"secret": "", "key": "", "url": ""}, site.people[0], person.Seen())

        def says(status, text):
            me.request = lambda *a, **k: type("R", (), {"status_code": status, "text": text, "json": lambda self: json.loads(text)})()
            me.seen.problems.clear()
            me.send("ask", "GET", "/x")
            return me.seen.problems
        check("a server error, the marker of somebody else, and words nobody expects", "status 500" in str(says(500, "{}")) and "was shown ['MARK001X']" in str(says(200, '{"a": "MARK001X"}'))
              and "said: Oh" in str(says(200, '{"success": false, "error": "Oh"}')) and says(200, '{"success": true, "a": "MARK000X"}') == [], me.seen.problems)

    print("\n== an app that tries to reach the real provider ==")
    with Site(1, "real") as site:
        with open(site.people_file, encoding="utf-8") as f:
            about = json.load(f)
        seen = person.Seen()
        me = person.Person(requests.Session(), about, about["people"][0], seen)
        me.arrive()
        me.ask()
        found = checks.wrong(site, seen.as_dict(), 0.5)
        check("it is refused, and the run is wrong", "tried to reach api.groq.com" in found, found)

    print("\n== the guard ==")
    os.environ[guard.FOLDER] = os.environ["AST_TEST_STATE"]
    guard.install()
    check("a name, an address and a message without a connection are refused", refused(lambda: socket.create_connection(("api.groq.com", 443), 2)) and refused(lambda: socket.gethostbyname_ex and socket.getaddrinfo("example.com", 80))
          and refused(lambda: socket.socket().connect(("93.184.215.14", 80))) and refused(lambda: socket.socket(type=socket.SOCK_DGRAM).sendto(b"x", ("8.8.8.8", 53))))
    check("... and written down", guard.tried(os.environ["AST_TEST_STATE"]) == ["8.8.8.8", "93.184.215.14", "api.groq.com", "example.com"], guard.tried(os.environ["AST_TEST_STATE"]))
    with socket.socket() as here:
        here.bind(("127.0.0.1", 0))
        here.listen()
        socket.create_connection(("localhost", here.getsockname()[1]), 5).close()
    check("this computer can be reached", True)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
