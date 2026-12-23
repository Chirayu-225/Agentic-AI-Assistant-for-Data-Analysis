"""
test_limit_and_pause.py - the administrator's two actions (docs/design/scale-enterprise.md, section 5).

  * only an administrator can do them, also when the app's own checks are left out; nobody can pause themselves, and two
    administrators cannot pause each other at the same moment
  * a paused account: requests, sign-in, AI calls and jobs stop, waiting and running ones; nothing is deleted; others notice nothing
  * resumed, everything works again with the same session
  * the person finds each change in My activity, and the chain still verifies

Run from the "AST 2.0" folder:   python -m tests.api.test_limit_and_pause
"""
import contextlib
import io
import os
import threading
import uuid

os.environ["RATE_LIMIT_ENABLED"] = "0"
from tests.support import fake_ai, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    import psycopg
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from audit import audit_log, audit_store
    from auth import accounts, usage
    from jobs.lease import Lease, Lost
    from llm import llm_provider
    from storage import database, job_queue
    llm_provider._call_groq = lambda prompt, *a, **k: fake_ai.reply(prompt)
    llm_provider.fallback_configured = lambda: False
    root = db.connect("ast_owner", autocommit=True)
    boss, asha, ben = signed.client(api, "boss", admin=True), signed.client(api, "asha"), signed.client(api, "ben")

    def ask(who, method, path, **body):
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers=H, **({"json": body} if method == "POST" else {}))

    def activity(who):
        audit_log.flush()
        return [i["text"] for i in ask(who, "GET", "/my-activity").json()["items"]]
    row = lambda who: root.execute("SELECT daily_call_limit, paused_at IS NOT NULL FROM users WHERE id = %s", (who.user_id,)).fetchone()
    set_limit = lambda who, whom, n: ask(who, "POST", "/admin/limit", person=str(whom), limit=n)
    pause = lambda who, whom, on=True: ask(who, "POST", "/admin/pause", person=str(whom), paused=on)

    print("== who may ==")
    r1, r2 = set_limit(asha, ben.user_id, 1), pause(asha, ben.user_id)
    check("somebody who is no administrator is refused, and nothing changes", r1.status_code == r2.status_code == 403 and row(ben) == (None, False), (r1.text, r2.text, row(ben)))

    def raw(person, sql, *args):
        with db.connect("ast_app", autocommit=True) as conn:
            conn.execute("SELECT set_config('ast.user_id', %s, false)", (str(person),))
            try:
                return conn.execute(sql, args).fetchone()[0]
            except psycopg.errors.InsufficientPrivilege:
                return "refused"
    tried = [raw(asha.user_id, "SELECT ast_admin_set_limit(%s, 5)", ben.user_id), raw(asha.user_id, "SELECT ast_admin_pause(%s, true)", ben.user_id),
             raw(boss.user_id, "UPDATE users SET paused_at = now() WHERE id = %s RETURNING 1", ben.user_id),
             raw(boss.user_id, "UPDATE users SET daily_call_limit = 5 WHERE id = %s RETURNING 1", ben.user_id)]
    check("the database refuses it too, and the app has no other way to these columns", tried == ["refused"] * 4 and row(ben) == (None, False), tried)
    r = pause(boss, boss.user_id)
    check("an administrator cannot pause themselves", r.json() == {"success": False, "error": "You cannot pause your own account."} and row(boss) == (None, False), r.text)
    check("... nor past the app", raw(boss.user_id, "SELECT ast_admin_pause(%s, true)", boss.user_id) == "yourself" and not row(boss)[1])
    check("an account that does not exist", "no such account" in pause(boss, uuid.uuid4()).json()["error"] and "no such account" in set_limit(boss, uuid.uuid4(), 3).json()["error"])
    check("a limit that is no limit is refused", set_limit(boss, asha.user_id, -1).status_code == 422 and raw(boss.user_id, "SELECT ast_admin_set_limit(%s, -1)", asha.user_id) == "limit")

    print("\n== the daily limit ==")
    check("a new limit is set and shown", set_limit(boss, asha.user_id, 2).json()["success"] and ask(asha, "GET", "/me").json()["aiCalls"]["limit"] == 2)
    day = usage.utc_day()
    refusals = [usage.take(asha.user_id.person, day) for _ in range(3)]
    check("... and holds with the next call", refusals[:2] == [None, None] and "today's 2 AI calls" in refusals[2], refusals)
    check("ben's limit is as before", row(ben) == (None, False))
    check("the usual one again", set_limit(boss, asha.user_id, None).json()["success"] and row(asha)[0] is None)
    said = activity(asha)
    check("asha finds both in My activity", said[:2] == ["An administrator set your limit of AI calls back to the usual one", "An administrator set your limit of AI calls to 2 a day"], said[:3])
    mine = activity(boss)
    check("the administrator has entries too, without a name", mine[:2] == ["Changed somebody's limit of AI calls, as administrator"] * 2 and not any("@" in t for t in mine), mine[:3])

    print("\n== marked to be deleted, before any process was told to stop ==")
    from jobs import ai_calls
    from storage import owner
    old = signed.team("Old", asha="owner", ben="editor")
    made = lambda: root.execute("SELECT coalesce(sum(calls), 0) FROM usage_daily").fetchone()[0]

    def call(space):
        with owner.acting_for(space):
            try:
                ai_calls._Calls.take(day, 0, dict)
                return "made"
            except (llm_provider.CannotCount, llm_provider.DailyLimitReached) as e:
                return str(e)
    in_old, own = signed.space(old, "ben", "editor"), ben.user_id
    check("(a call is made, in the team and for oneself)", [call(in_old), call(own)] == ["made", "made"], (call(in_old), call(own)))
    before = made()
    root.execute("UPDATE workspaces SET erasing = true WHERE id = %s", (old,))
    check("a team that is marked: no AI call in it, and none is counted", call(in_old) == usage.BEING_DELETED and made() == before, (call(in_old), made(), before))
    check("... and the same person's own work goes on", call(own) == "made")
    root.execute("UPDATE workspaces SET erasing = false WHERE id = %s", (old,))
    before = made()
    root.execute("UPDATE users SET erasing = true WHERE id = %s", (ben.user_id,))
    check("an account that is marked: no AI call, for oneself or in a team", [call(own), call(in_old)] == [usage.BEING_DELETED] * 2 and made() == before, (call(own), call(in_old)))
    root.execute("UPDATE users SET erasing = false WHERE id = %s", (ben.user_id,))
    root.execute("DELETE FROM usage_daily")

    print("\n== paused ==")
    team = signed.team("Sales", asha="owner", ben="editor")
    in_team = asha.within(team)
    with contextlib.redirect_stdout(io.StringIO()):
        url = in_team.post("/upload", content=b"region,amount\nnorth,7\nsouth,8\n", headers={**H, "x-filename": "sales.csv"}).json()["url"]
        in_team.post("/auto-analyze/start", headers=H, json={"fileUrl": url, "filename": "sales.csv"})
    running = job_queue.take(job_queue.KINDS[job_queue.REPORT].lane)
    check("(a job of asha's is running)", running is not None and str(running.owner) == team, running)
    with contextlib.redirect_stdout(io.StringIO()):
        private = asha.post("/upload", content=b"a,b\n1,2\n", headers={**H, "x-filename": "own.csv"}).json()["url"]
        asha.post("/auto-analyze/start", headers=H, json={"fileUrl": private, "filename": "own.csv"})
    states = lambda: sorted(r[0] for r in root.execute("SELECT status FROM jobs WHERE created_by = %s", (asha.user_id,)).fetchall())
    count = lambda: root.execute("SELECT (SELECT count(*) FROM datasets), (SELECT count(*) FROM documents), (SELECT count(*) FROM history)").fetchone()
    check("(another one waits)", states() == ["running", "waiting"], states())
    lease, before = Lease(running), count()
    lease.confirm()
    check("asha is paused", pause(boss, asha.user_id).json()["success"] and row(asha)[1])
    refused = {p: ask(asha, m, p, **b) for m, p, b in (("GET", "/me", {}), ("GET", "/datasets", {}), ("POST", "/analyze", {"fileUrl": private, "filename": "own.csv", "query": "sum of a"}), ("GET", "/my-activity", {}))}
    check("their requests are refused, with the reason", all(r.status_code == 403 and accounts.PAUSED in r.text for r in refused.values()), {k: (v.status_code, v.text[:80]) for k, v in refused.items()})
    check("... in the team as well", ask(in_team, "GET", "/datasets").status_code == 403)
    check("the running and the waiting job are cancelled", states() == ["cancelled", "cancelled"], states())
    try:
        lease.before_ai_call()
        stopped = False
    except llm_provider.CannotCount:
        stopped = True
    try:
        lease.finishing()
        saved = True
    except Lost:
        saved = False
    check("the running one makes no more AI call and saves nothing", stopped and not saved)
    check("an AI call of theirs from a request that was under way is not made", "paused" in (usage.take(asha.user_id.person, day) or ""))
    root.execute("UPDATE jobs SET status = 'waiting', ended_at = NULL WHERE created_by = %s", (asha.user_id,))
    check("a job that slipped in all the same is not taken", job_queue.take(job_queue.KINDS[job_queue.REPORT].lane) is None)
    root.execute("UPDATE jobs SET status = 'cancelled', ended_at = now() WHERE created_by = %s", (asha.user_id,))
    with database.transaction(signed.space(team, "asha", "owner")) as conn:
        seen = conn.execute("SELECT count(*) FROM datasets").fetchone()[0]
        changed = conn.execute("UPDATE datasets SET name = 'x'").rowcount
    check("the row rules show and change nothing for them", (seen, changed) == (0, 0), (seen, changed))
    provider_id = root.execute("SELECT provider, provider_account_id, email FROM identities WHERE user_id = %s", (asha.user_id,)).fetchone()
    try:
        with database.transaction() as conn:
            accounts.sign_in(conn, provider_id[0], provider_id[1], "Asha", [accounts.Email(provider_id[2], True, True)])
        again = "signed in"
    except accounts.SignInRefused as e:
        again = e.code
    check("signing in again does not help", again == "paused", again)
    check("nothing was deleted", count() == before, (before, count()))
    check("ben works on in the team, and sees asha's file", len(ask(ben.within(team), "GET", "/datasets").json()["datasets"]) == 1)
    shown = {p["email"].split("@")[0]: p["paused"] for p in ask(boss, "GET", "/admin/people").json()["items"]}
    check("the page shows who is paused", shown == {"asha": True, "ben": False, "boss": False}, shown)

    print("\n== resumed ==")
    check("asha is resumed", pause(boss, asha.user_id, False).json()["success"] and not row(asha)[1])
    check("the same session works again, with everything there", ask(asha, "GET", "/me").status_code == 200 and len(ask(in_team, "GET", "/datasets").json()["datasets"]) == 1)
    said = activity(asha)
    check("asha finds the pause and the end of it in My activity", "An administrator resumed your account" in said and "An administrator paused your account" in said, said[:6])
    check("the audit chain verifies", audit_store.verify()["ok"])

    print("\n== two administrators at once ==")
    signed.account("cleo", admin=True)
    cleo, together = signed.user_id("cleo"), []
    for _ in range(12):
        root.execute("UPDATE users SET paused_at = NULL")
        gate = threading.Barrier(2)

        def one(me, other):
            gate.wait()
            raw(me, "SELECT ast_admin_pause(%s, true)", other)
        two = [threading.Thread(target=one, args=a) for a in ((boss.user_id, cleo), (cleo, boss.user_id))]
        [t.start() for t in two]
        [t.join(30) for t in two]
        together.append(root.execute("SELECT count(*) FROM users WHERE is_admin AND paused_at IS NOT NULL").fetchone()[0])
    check("one of them always stays", set(together) == {1}, together)
    root.execute("UPDATE users SET paused_at = now() WHERE id = %s", (cleo,))
    check("a paused administrator can do nothing", raw(cleo, "SELECT ast_admin_pause(%s, true)", asha.user_id) == "refused" and raw(cleo, "SELECT count(*) FROM ast_admin_people('', 0, 9)") == "refused")
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
