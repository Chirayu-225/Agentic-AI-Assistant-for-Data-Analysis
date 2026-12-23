"""
test_service_page.py - the administrator's page Service (docs/design/scale-enterprise.md, section 5).

  * somebody who is no administrator gets nothing: from the routes, and from the database itself with the app's checks left out
  * no reply has a word of anybody's data: file names, questions, answers, contents and team names are planted and looked for
  * the totals are right when two processes count at the same time, and survive a while without the database
  * a deleted account is gone from the list, the totals stay

Run from the "AST 2.0" folder:   python -m tests.api.test_service_page
"""
import contextlib
import io
import os
import subprocess
import sys

os.environ["RATE_LIMIT_ENABLED"] = "0"
from tests.support import fake_ai, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
MARK = "zqmarker"
COUNT = """
import sys
from storage import database, pulse
p = pulse.Pulse("backend", lambda: ("closed", "none"))
for n in range(40):
    pulse.add("questions", 3)
    pulse.add("refused")
    assert p.beat()
database.close()
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    import psycopg
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from llm import llm_provider
    from storage import database, job_queue, pulse
    llm_provider._call_groq = lambda prompt, *a, **k: fake_ai.reply(prompt)
    llm_provider.fallback_configured = lambda: False
    root = db.connect("ast_owner", autocommit=True)
    boss, asha = signed.client(api, "boss", admin=True), signed.client(api, "asha")
    routes = ("/admin/service", "/admin/people", "/admin/jobs")

    def get(who, path):
        with contextlib.redirect_stdout(io.StringIO()):
            return who.get(path, headers=H)

    print("== not an administrator ==")
    for path in (*routes, "/admin/stats"):
        r = get(asha, path)
        check(f"{path} is refused", r.status_code == 403 and "administrator" in r.text and "@" not in r.text, r.text)
        check(f"... and opens for an administrator", get(boss, path).status_code == 200, get(boss, path).text)
    calls = ("ast_admin_processes()", "ast_admin_database_bytes()", "ast_admin_days(30)", "ast_admin_people('', 0, 10)", "ast_admin_jobs(10)")
    known = {r[0] for r in root.execute("SELECT proname FROM pg_proc WHERE proname LIKE 'ast\\_admin\\_%'").fetchall()}
    check("every function for administrators is tried here", {c.split("(")[0] for c in calls} | {"ast_admin_only"} >= {k for k in known if k not in ("ast_admin_set_limit", "ast_admin_pause")}, known)

    def refused(sql, person=None) -> bool:
        with db.connect("ast_app") as conn:
            if person:
                conn.execute("SELECT set_config('ast.user_id', %s, true)", (person,))
            try:
                conn.execute(sql)
                return False
            except psycopg.errors.InsufficientPrivilege:
                return True
    open_to = [c for c in calls for who in (None, str(asha.user_id)) if not refused("SELECT * FROM " + c, who)]
    check("the database refuses the same, with the app's own checks left out", not open_to, open_to)
    check("... and answers an administrator", not [c for c in calls if refused("SELECT * FROM " + c, str(boss.user_id))])
    direct = [s for s in ("SELECT * FROM processes", "SELECT * FROM service_daily", "UPDATE service_daily SET number = 0", "SELECT ast_admin_only()",
                          "UPDATE users SET is_admin = true") if not refused(s, str(boss.user_id))]
    check("the app cannot read or change the tables, nor make an administrator, even as one", not direct, direct)
    root.execute("UPDATE users SET erasing = true WHERE id = %s", (boss.user_id,))
    check("an administrator whose account is being deleted sees nothing", refused("SELECT * FROM ast_admin_people('', 0, 10)", str(boss.user_id)))
    root.execute("UPDATE users SET erasing = false WHERE id = %s", (boss.user_id,))

    print("\n== nothing of anybody's data ==")
    team = signed.team(f"{MARK} team", asha="owner")
    theirs = asha.within(team)
    with contextlib.redirect_stdout(io.StringIO()):
        for who in (asha, theirs):
            url = who.post("/upload", content=f"region,amount\n{MARK} north,7\nsouth,8\n".encode(), headers={**H, "x-filename": f"{MARK} sales.csv"}).json()["url"]
            file = {"fileUrl": url, "filename": f"{MARK} sales.csv"}
            answer = who.post("/analyze", headers=H, json={**file, "query": f"how much did {MARK} north sell in 2024"}).json()
            who.post("/auto-analyze/start", headers=H, json=file)
    saved = root.execute("SELECT count(*) FROM history WHERE question LIKE %s", (f"%{MARK}%",)).fetchone()[0]
    check("(there is data with the marker)", saved == 2 and answer.get("success") is not None, (saved, answer))
    pulse.Pulse("backend", lambda: ("closed", "none")).beat()
    replies = {p: get(boss, p).text for p in (*routes, "/admin/stats", "/admin/people?search=asha")}
    check("no reply has the marker", not [p for p, t in replies.items() if MARK in t.lower()], {p: t[:300] for p, t in replies.items() if MARK in t.lower()})
    jobs = get(boss, "/admin/jobs").json()["items"]
    check("a job is a kind, a state and times", len(jobs) == 2 and all(set(j) == {"kind", "status", "createdAt", "startedAt", "endedAt", "attempt"} for j in jobs), jobs)
    people = {p["email"].split("@")[0]: p for p in get(boss, "/admin/people").json()["items"]}
    check("a person is an email, a time and counts", set(people["asha"]) == {"id", "email", "lastSeen", "aiCalls", "limit", "ownLimit", "items", "admin", "bytes", "paused"}, people)
    check("... what they added in every workspace, and their calls of today", people["asha"]["items"] >= 4 and people["asha"]["aiCalls"] >= 1 and people["asha"]["bytes"] > 0 and people["boss"]["items"] == 0, people)
    check("the search is by email, and % is only a character", [p["email"].split("@")[0] for p in get(boss, "/admin/people?search=ASH").json()["items"]] == ["asha"] and get(boss, "/admin/people?search=%25").json()["items"] == [])

    print("\n== the totals ==")
    today = lambda: get(boss, "/admin/service").json()["days"][0]
    check("questions are counted", today()["questions"] == 2, today())
    before = today()
    two = [subprocess.Popen([sys.executable, "-c", COUNT], cwd=os.getcwd(), env={**os.environ}, stderr=subprocess.PIPE) for _ in range(2)]
    said = [p.communicate(timeout=120)[1] for p in two]
    after = today()
    check("two processes that count at the same time lose nothing", after["questions"] - before["questions"] == 240 and after["refused"] - before["refused"] == 80, (before, after, said))
    check("... and each is listed", len(get(boss, "/admin/service").json()["processes"]) == 3)
    mine, real = pulse.Pulse("worker", lambda: ("open", "none")), database.transaction

    def down(*a, **k):
        raise database.DatabaseUnavailable()
    pulse.add("jobs", 5)
    pulse.add("waited_s", 20)
    database.transaction = down
    check("without the database a process goes on", mine.beat() is False)
    database.transaction = real
    mine.beat()
    check("... and the totals are written later, once", (today()["jobs"], today()["waitSeconds"]) == (5, 4.0), today())
    mine.beat()
    check("... not twice", today()["jobs"] == 5)
    check("what is not on the list is not counted", not _adds("a name"))
    workers = lambda: [p for p in get(boss, "/admin/service").json()["processes"] if p["kind"] == "worker"]
    check("a worker is listed with how it finds the AI providers", workers() and workers()[0]["main"] == "open", workers())
    mine.stop()
    check("... and not after it has ended", not workers())
    root.execute("UPDATE processes SET last_seen = now() - interval '1 minute'")
    check("one that was not heard of for a minute is not running", get(boss, "/admin/service").json()["processes"] == [])
    root.execute("INSERT INTO service_daily VALUES (current_date - 402, 'questions', 1), (current_date - 390, 'questions', 1)")
    pulse.Pulse("backend", lambda: ("closed", "none")).beat()
    check("totals are kept for 400 days", root.execute("SELECT count(*) FROM service_daily WHERE day < current_date - 30").fetchone()[0] == 1)
    job, _ = job_queue.start(asha.user_id, job_queue.AGENT)
    check("(a job without a dataset can be listed too)", any(j["kind"] == "clean_agent" for j in get(boss, "/admin/jobs").json()["items"]))
    fine = get(boss, "/admin/service").json()
    check("the audit chain was looked at", fine["auditFine"] is True and fine["auditEntries"] > 0 and fine["checkedAt"], fine)

    print("\n== a deleted account ==")
    total = today()["questions"]
    with contextlib.redirect_stdout(io.StringIO()):
        gone = asha.post("/me/delete", headers=H, json={"confirm": "DELETE", "teams": {team: "delete"}})
    check("(it was deleted)", gone.status_code == 200 and gone.json().get("success"), gone.text)
    check("it is gone from the list, and the totals stay", [p["email"].split("@")[0] for p in get(boss, "/admin/people").json()["items"]] == ["boss"] and today()["questions"] == total)
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _adds(what) -> bool:
    from storage import pulse
    try:
        pulse.add(what)
        return True
    except ValueError:
        return False


if __name__ == "__main__":
    main()
