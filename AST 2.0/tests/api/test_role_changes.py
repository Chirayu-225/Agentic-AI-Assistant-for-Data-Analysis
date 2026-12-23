"""
test_role_changes.py - somebody loses a role, or something is deleted, in the middle of what they do in a team.

  * a file that could not be recorded is removed, and it stays when a colleague has the same file
  * the limit of uploads a minute counts for the person, in a team too
  * neither an answer nor My activity says whether an id exists in somebody else's workspace

Run from the "AST 2.0" folder:   python -m tests.api.test_role_changes
"""
import contextlib
import io
import os
import uuid

import pandas as pd
import psycopg

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    os.environ["RATE_LIMIT_ENABLED"] = "0"
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from audit import audit_log
    from storage import datasets, in_use, local_store, saved, versions
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    asha = signed.client(api)
    ben, eve = asha.another("ben"), asha.another("eve")
    team = signed.team("Sales", asha="owner", ben="editor")
    root = db.connect("ast_owner", autocommit=True)

    def send(who, path, body=None, **k):
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request("GET" if body is None and not k else "POST", path, headers={**H, **k.pop("more", {})}, **({} if body is None else {"json": body}), **k)
    upload = lambda who, data, name: send(who, "/upload", content=data, more={"x-filename": name})
    folder = os.path.join(local_store.data_dir(), "workspaces", team)
    files = lambda: sorted(os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/") for d, _, names in os.walk(folder) for f in names)
    a, b = asha.within(team), ben.within(team)

    print("== the role ends while a file arrives ==")
    her_file = upload(a, b"k;v\n1;2\n", "hers.csv").json()["url"]
    hers, real = files(), datasets.record
    for role, words in ((None, "removed"), ("viewer", "made a viewer")):
        for data, what in ((b"k;v\n3;4\n", "a file of his own"), (b"k;v\n1;2\n", "a file that a colleague has too")):
            def late(*args):
                signed.put_in(team, "ben", role)
                return real(*args)
            datasets.record = late
            got = upload(b, data, "his.csv")
            datasets.record = real
            signed.put_in(team, "ben", "editor")
            check(f"{words}, {what}: it says so", got.json().get("error") == datasets.NOT_ANY_MORE, got.text)
            check("... nothing is left of it, and nothing of hers is gone", files() == hers, (files(), hers))
    ben_space = signed.space(team, "ben", "editor")

    def saving(content):
        try:
            datasets.save(ben_space, content, "joined.csv", "join", origin=uuid.uuid4())
        except in_use.BeingDeleted:
            return "refused"
    check("a dataset from a join result that was just deleted is refused", saving(b"k;v\n5;6\n") == "refused" and files() == hers, files())
    check("... and does not take the file of a colleague with it", saving(b"k;v\n1;2\n") == "refused" and files() == hers and send(a, "/profile", {"fileUrl": her_file, "filename": "hers.csv"}).json()["success"], files())
    signed.put_in(team, "ben", None)
    stored = []
    versions.store_table, store = lambda *args: stored.append(store(*args)) or stored[0], versions.store_table
    try:
        saved.save_result(ben_space, uuid.uuid4(), saved.JOIN, "t", "{}", [], pd.DataFrame({"a": [1]}))
        why = ""
    except psycopg.Error as e:
        why = type(e).__name__
    versions.store_table = store
    signed.put_in(team, "ben", "editor")
    check("the table of an answer that could not be saved is removed too", stored and why == "InsufficientPrivilege" and files() == hers, (stored, why, files()))

    print("\n== the limit of uploads ==")
    os.environ["RATE_LIMIT_ENABLED"] = "1"
    codes = {}
    for where, who in (("in a team", b), ("in the personal workspace", eve)):
        codes[where] = [upload(who, b"a;b\n%d;1\n" % n, f"{n}.csv").status_code for n in range(34)]
        check(f"34 uploads in a minute {where}: 30 are taken", codes[where].count(200) == 30 and codes[where].count(429) == 4, codes)
    check("one person at the limit does not hold up a colleague", upload(a, b"a;b\n7;7\n", "more.csv").status_code == 200)
    os.environ["RATE_LIMIT_ENABLED"] = "0"

    print("\n== an id of somebody else's workspace ==")
    signed.user_id("asha")
    doc = signed.document("asha")
    dataset = str(root.execute("SELECT id FROM datasets WHERE workspace_id = %s LIMIT 1", (team,)).fetchone()[0])

    def activity(path, i):
        got = send(eve, path, {"docId": i, "filename": "probe.txt", "query": "what is it?"})
        audit_log.flush()
        return got.json(), send(eve, "/my-activity").json()["items"][0]
    for path in ("/rag/query", "/rag/insights"):
        there, never = activity(path, doc), activity(path, str(uuid.uuid4()))
        same = lambda x: (x[0], {k: v for k, v in x[1].items() if k not in ("id", "at", "time", "when")})
        check(f"{path}: the answer and My activity are those of an id that never existed", same(there) == same(never) and "probe.txt" not in str(there[1]), (there, never))
    actor = root.execute("SELECT audit_actor FROM users WHERE id = %s", (eve.user_id,)).fetchone()[0]
    gone = lambda **k: root.execute("SELECT ast_is_deleted(%s, NULL, %s, %s)", (actor, k.get("dataset"), k.get("detail"))).fetchone()[0]
    check("the database does not tell either", gone(dataset=dataset) and gone(dataset=str(uuid.uuid4())) and gone(detail='{"document_id": "%s"}' % doc) and gone(detail='{"dataset_ids": ["%s"]}' % dataset) and not gone())
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
