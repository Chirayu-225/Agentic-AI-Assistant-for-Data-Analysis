"""
test_outside_tokens.py - access tokens for AI programs outside of this app (docs/design/mcp-a2a.md, section 6).

  * a token is shown once, only its SHA-256 is stored, and it is in no log, no audit entry and no list
  * a wrong, ended, foreign, expired or paused one, and one of a removed member, get the same answer; the audit entry says which
  * it ends at once: by the person, with "sign out everywhere", with the account, on leaving, and when an owner switches it off
  * at most five, also when they are asked for at the same moment, and for at most 90 days
  * only an owner turns the switch; the same with the app's own checks left out; the app has no right on the table itself

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_tokens
"""
import contextlib
import hashlib
import io
import os
import re
import sys
import threading
import uuid

os.environ["RATE_LIMIT_ENABLED"] = "0"
from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    import psycopg
    db = signed.database()
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from audit import audit_log, audit_store
    from auth import outside_tokens as tokens
    from security.secret_text import without_secrets
    root = db.connect("ast_owner", autocommit=True)
    asha, ben, cleo, dan = (signed.client(api, n) for n in ("asha", "ben", "cleo", "dan"))

    @contextlib.contextmanager
    def quiet():
        """What the app prints goes to `log`. Threads use one around all of them: redirecting in each would mix up the real output."""
        if sys.stdout is log:
            yield
        else:
            with contextlib.redirect_stdout(log):
                yield

    def ask(who, method, path, **body):
        with quiet():
            return who.request(method, path, headers=H, **({"json": body} if method == "POST" else {}))
    make = lambda who, name="Claude Desktop", rights=("read", "compute"), days=30: ask(who, "POST", "/outside-tokens", name=name, rights=list(rights), days=days)
    switch = lambda who, to: ask(who, "POST", "/privacy/outside", outside=to).json()
    listed = lambda who: ask(who, "GET", "/outside-tokens").json()

    def state(token):
        """What the app does with it: the token's owner, or the sentence of the refusal."""
        with quiet():
            try:
                return tokens.caller(token)
            except tokens.NotAccepted as e:
                return str(e)

    def why():
        return [e.get("reason") for e in signed.audit_entries() if e["event"] == "outside_refused"][-1]
    works = lambda t: isinstance(state(t), tokens.Caller)

    print("== making one ==")
    r = make(asha).json()
    check("not before an owner allowed it", not r["success"] and "switched off" in r["error"] and root.execute("SELECT count(*) FROM outside_tokens").fetchone()[0] == 0, r)
    check("the owner of the personal workspace allows it", switch(asha, "figures") == {"success": True} and listed(asha)["outside"] == "figures")
    first = make(asha).json()
    token = first.get("token", "")
    check("a token has the agreed form", re.fullmatch(r"ast_out_[A-Za-z0-9_-]{43}", token), first)
    row = root.execute("SELECT to_jsonb(t)::text, token_sha256 FROM outside_tokens t").fetchone()
    check("only its SHA-256 is stored", row[1] == hashlib.sha256(token.encode()).hexdigest() and token not in row[0], row)
    everywhere = "\n".join(str(r) for t in root.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall() for r in root.execute(f'SELECT to_jsonb(x)::text FROM "{t[0]}" x').fetchall())
    mine = listed(asha)
    check("... it is in no table, no list and no audit entry", token not in everywhere and token not in str(mine) and token not in signed.audit_text(), mine)
    check("the list says what it may do and until when", [(i["name"], i["rights"], i["team"], i["lastUsedAt"]) for i in mine["items"]] == [("Claude Desktop", ["read", "compute"], None, None)], mine)
    who = state(token)
    check("it stands for asha, in this workspace, with these rights", isinstance(who, tokens.Caller) and (who.space, who.space.person, who.space.role, who.rights) == (asha.user_id, asha.user_id, "owner", {"read", "compute"}), who)
    check("... and the list shows that it was used", listed(asha)["items"][0]["lastUsedAt"] is not None)
    check("two tokens differ", make(asha, "Second").json()["token"] != token)
    for label, kw, says in (("no name", {"name": " \n "}, "name"), ("no rights", {"rights": ()}, "may do"), ("91 days", {"days": 91}, "90 days"), ("0 days", {"days": 0}, "90 days")):
        r = make(asha, **kw).json()
        check(f"{label}: refused", not r["success"] and says in r["error"] and "token" not in r, r)
    check("a right that does not exist is refused", make(asha, rights=("read", "delete")).status_code == 422)

    print("\n== the same answer for all that do not work ==")
    answers = {"wrong": state(token[:-1] + ("A" if token[-1] != "A" else "B")), "not a token": state("x"), "empty": state(""), "a session id": state(asha.who[1])}
    check("a wrong one: unknown", why() == "unknown_token")
    gone = make(asha, "Third").json()
    r = ask(ben, "POST", "/outside-tokens/end", id=gone["id"]).json()
    r2 = ask(ben, "POST", "/outside-tokens/end", id=str(uuid.uuid4())).json()
    check("ben cannot end one of asha's, and learns nothing", r == r2 and not r["success"] and works(gone["token"]), (r, r2))
    check("asha ends it", ask(asha, "POST", "/outside-tokens/end", id=gone["id"]).json() == {"success": True})
    answers["ended"] = state(gone["token"])
    check("... why: ended", why() == "ended")
    check("... it is not in the list any more, and cannot be ended twice", gone["id"] not in str(listed(asha)) and not ask(asha, "POST", "/outside-tokens/end", id=gone["id"]).json()["success"])
    old = make(asha, "Old").json()
    root.execute("UPDATE outside_tokens SET created_at = now() - interval '31 days', expires_at = now() - interval '1 second' WHERE id = %s", (old["id"],))
    answers["expired"] = state(old["token"])
    check("... why: expired", why() == "expired" and old["id"] not in str(listed(asha)))
    root.execute("UPDATE users SET paused_at = now() WHERE id = %s", (asha.user_id,))
    answers["paused"] = state(token)
    check("... why: paused", why() == "account_paused")
    root.execute("UPDATE users SET paused_at = NULL WHERE id = %s", (asha.user_id,))
    check("after resuming it works again", works(token))
    check("every one of them gets the same sentence", set(answers.values()) == {tokens.NOT_ACCEPTED}, answers)

    print("\n== at most five ==")
    ask(asha, "POST", "/outside-tokens/end", id=listed(asha)["items"][0]["id"])
    have, got = len(listed(asha)["items"]), []
    threads = [threading.Thread(target=lambda n=n: got.append(make(asha, f"P{n}").json())) for n in range(8)]
    with quiet():
        [t.start() for t in threads]
        [t.join() for t in threads]
    done = [g for g in got if g["success"]]
    check("eight at the same moment: five in all", have + len(done) == 5 == len(listed(asha)["items"]), (have, len(done)))
    check("... the others are told to end one first", all("End one" in g["error"] for g in got if not g["success"]) and len(got) == 8, got)
    ask(asha, "POST", "/outside-tokens/end", id=listed(asha)["items"][0]["id"])
    second = []
    with db.connect("ast_app") as conn:             # one that is being made and not yet there for others
        conn.execute("SELECT set_config('ast.user_id', %s, true), set_config('ast.workspace_id', %s, true)", (str(asha.user_id), str(asha.user_id)))
        how = conn.execute("SELECT how FROM ast_make_outside_token(%s, 'slow', '{read}', 30)", (hashlib.sha256(b"slow").hexdigest(),)).fetchone()[0]
        t = threading.Thread(target=lambda: second.append(make(asha, "Fast").json()))
        with quiet():
            t.start()
            t.join(1.5)
            waited = not second
            conn.commit()
            t.join()
    check("the last free place is asked for twice: the second one waits, and gets none", how == "done" and waited and not second[0]["success"] and len(listed(asha)["items"]) == 5, (how, waited, second))
    check("ben is not limited by that", switch(ben, "figures")["success"] and make(ben).json()["success"])

    print("\n== in a team ==")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    a, b, c, d = (who.within(team) for who in (asha, ben, cleo, dan))
    for name, who in (("ben (editor)", b), ("cleo (viewer)", c), ("somebody from outside", signed.client(api, "eve").within(team))):
        r = ask(who, "POST", "/privacy/outside", outside="figures")
        check(f"{name} cannot turn the switch on", (r.status_code == 404 or not r.json()["success"]) and listed(a)["outside"] == "off", r.text)
    check("... nor make one while it is off, although their own workspace allows it", not make(b).json()["success"])
    ask(asha, "POST", "/outside-tokens/end", id=listed(asha)["items"][0]["id"])
    check("the owner turns it on", switch(a, "figures_and_text")["success"] and ask(b, "GET", "/privacy").json()["outside"] == "figures_and_text")
    r = make(c).json()
    check("a viewer gets none that calculates", not r["success"] and "viewer" in r["error"], r)
    of_cleo, of_dan, of_ben = make(c, rights=("read", "documents")).json(), make(d).json(), make(b, "Team tool").json()
    check("... but one that reads", works(of_cleo.get("token", "")), of_cleo)
    check("the list of ben has both workspaces, with the team's name", sorted((i["team"] or "", i["name"]) for i in listed(ben)["items"]) == [("", "Claude Desktop"), ("Sales", "Team tool")])
    check("nobody sees the tokens of the others, also no owner", of_ben["id"] not in str(listed(a)) + str(listed(c)))
    ask(a, "POST", "/workspace/role", person=str(ben.user_id), role="viewer")
    check("the role is read at each call", state(of_ben["token"]).space.role == "viewer")
    ask(a, "POST", "/workspace/remove", person=str(dan.user_id))
    check("a removed member: the same answer", state(of_dan["token"]) == tokens.NOT_ACCEPTED)
    signed.put_in(team, "dan", "editor")
    check("... and it does not come back with the membership", state(of_dan["token"]) == tokens.NOT_ACCEPTED)
    switch(a, "figures")
    check("another choice than off keeps them", works(of_ben["token"]))
    switch(a, "off")
    check("the owner switches it off: every token of the team ends", state(of_ben["token"]) == state(of_cleo["token"]) == tokens.NOT_ACCEPTED)
    switch(a, "figures")
    check("... for good, and those for other workspaces stay", state(of_ben["token"]) == tokens.NOT_ACCEPTED and len(listed(ben)["items"]) == 1)
    root.execute("UPDATE workspace_policy SET outside_ai = 'off' WHERE workspace_id = %s", (ben.user_id,))
    of_ben_own = root.execute("SELECT count(*) FROM outside_tokens WHERE user_id = %s AND ended_at IS NULL", (ben.user_id,)).fetchone()[0]
    fresh = None
    root.execute("UPDATE workspace_policy SET outside_ai = 'figures' WHERE workspace_id = %s", (ben.user_id,))
    fresh = make(ben, "Fresh").json()["token"]
    root.execute("UPDATE workspace_policy SET outside_ai = 'off' WHERE workspace_id = %s", (ben.user_id,))
    check("a token that slipped through a switch that is off does not work either", of_ben_own == 1 and state(fresh) == tokens.NOT_ACCEPTED and why() == "switched_off", why())
    root.execute("UPDATE workspace_policy SET outside_ai = 'figures' WHERE workspace_id = %s", (ben.user_id,))

    print("\n== past the app ==")

    def raw(person, workspace, sql, *args):
        with db.connect("ast_app", autocommit=True) as conn:
            conn.execute("SELECT set_config('ast.user_id', %s, false), set_config('ast.workspace_id', %s, false)", (str(person), str(workspace)))
            try:
                return conn.execute(sql, args).fetchone()
            except psycopg.errors.InsufficientPrivilege:
                return "refused"
    tried = [raw(asha.user_id, asha.user_id, q) for q in ("SELECT * FROM outside_tokens", "UPDATE outside_tokens SET ended_at = NULL RETURNING 1", "DELETE FROM outside_tokens RETURNING 1",
             "INSERT INTO outside_tokens (user_id) VALUES (gen_random_uuid()) RETURNING 1", "UPDATE workspace_policy SET outside_ai = 'figures' RETURNING 1")]
    check("the app has no right on the table, nor on the switch", tried == ["refused"] * 5, tried)
    sha = hashlib.sha256(b"x").hexdigest()
    new = lambda person, where, rights="{read}", days=30: raw(person, where, "SELECT how FROM ast_make_outside_token(%s, 'x', %s, %s)", sha, rights, days)[0]
    check("... and its function makes none for a stranger, a viewer who calculates, or 91 days", [new(signed.user_id("eve"), team), new(cleo.user_id, team, "{compute}"), new(ben.user_id, team, "{read}", 91)] == ["not allowed", "viewer", "days"],
          [new(signed.user_id("eve"), team), new(cleo.user_id, team, "{compute}"), new(ben.user_id, team, "{read}", 91)])
    check("... and turns no switch for an editor", raw(dan.user_id, team, "SELECT ast_set_outside('figures_and_text')")[0] == "not allowed")

    print("\n== sign out everywhere, and the account ==")
    kept = [make(ben, f"K{n}").json()["token"] for n in range(2)]
    before = works(kept[0])
    ask(signed.client(api, "ben"), "POST", "/outside-tokens/end", id="not an id")
    check("(they work)", before and works(kept[1]))
    import copy
    from auth import sessions
    from storage import database
    with database.transaction() as conn:
        other = sessions.open_session(conn, uuid.UUID(str(ben.user_id)), "google")
    single = copy.copy(ben)
    single = signed.SignedClient(api.app, (ben.user_id, other))
    check("signing out once leaves them", ask(single, "POST", "/auth/sign-out", everywhere=False).json()["success"] and works(kept[0]))
    check("signing out everywhere ends them", ask(ben, "POST", "/auth/sign-out", everywhere=True).json()["success"] and [state(t) for t in kept] == [tokens.NOT_ACCEPTED] * 2)
    switch(dan, "figures")
    last = make(dan, "Dans tool").json()["token"]
    shown = ask(dan, "GET", "/me/deletion").json()
    check("the page says that the programs lose their access with the account", any("1 AI program" in g for g in shown.get("goes", [])), shown)
    caught = []
    stop = threading.Event()

    def keep_asking():
        while not stop.is_set():
            caught.append(works(last))
    t = threading.Thread(target=keep_asking)
    with quiet():
        t.start()
        r = ask(dan, "POST", "/me/delete", confirm="DELETE", teams={})
        stop.set()
        t.join()
    check("an account that is deleted while its token is in use", r.json().get("success") and state(last) == tokens.NOT_ACCEPTED and caught, r.text)
    check("... leaves no row of it", root.execute("SELECT count(*) FROM outside_tokens WHERE user_id = %s", (dan.user_id,)).fetchone()[0] == 0)

    print("\n== what is kept about it ==")
    entries = [e for e in signed.audit_entries() if e["event"].startswith("outside_")]
    check("made, ended, refused and the switch are recorded", {e["event"] for e in entries} == {"outside_token_made", "outside_token_ended", "outside_refused", "outside_changed"}, {e["event"] for e in entries})
    bodies = "\n".join(b for (b,) in root.execute("SELECT body FROM audit_entries").fetchall())
    check("the name of a program is only in the part that can be erased", "Claude Desktop" not in bodies and "Team tool" not in bodies and "Claude Desktop" in signed.audit_text())
    audit_log.flush()
    said = [i["text"] for i in ask(asha, "GET", "/my-activity").json()["items"]]
    check("My activity says it in words", {"Claude Desktop got access", "Allowed figures for AI programs outside of this app", "Switched AI programs outside of this app off"} <= {i["text"] for n in range(1, 4) for i in ask(asha, "GET", f"/my-activity?page={n}").json()["items"]}, said)
    check("no token is in the app's own log", "ast_out_" not in log.getvalue() and "ast_out_" not in signed.audit_text())
    check("a token typed into a question is hidden like other secrets", token not in without_secrets(f"use {token} please"))
    check("the audit chain verifies", audit_store.verify()["ok"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
