"""
test_delete_resume.py - a deletion that was stopped at any point is finished by the next start.

Other processes play the backend: each ends itself at another point of a deletion, as if it was killed, and one more plays the
next start. Five points for an account and for a team, five for a document (two of them while its
index is still in an old folder), one for a dataset.
  * what was being deleted is gone from every file and table, and the other document still answers without being indexed again
  * the user next door: not one row or file is different

Run from the "AST 2.0" folder:   python -m tests.api.test_delete_resume
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from tests.api import test_deleting as one
from tests.api.test_delete_everything import fill
from tests.support import old_index, signed

FAIL = one.FAIL
check, send, everywhere = one.check, one.send, one.everywhere
STOPPED = 9
# where a process ends itself: (what is deleted, stage)
WHOLE = ("marked", "work stopped", "rows deleted", "half of the folder removed", "folder removed")
STAGES = [("account", s) for s in WHOLE] + [("team", s) for s in WHOLE] \
    + [("document", s) for s in ("rows deleted", "half of the index removed", "index removed", "rows deleted, old index folder", "others copied, old index folder")] + [("dataset", "rows deleted")]


def stop_at(stage: str) -> None:
    """Makes this process end, as if it was killed, when a deletion reaches the stage."""
    from erasure import erase
    from rag import index_files, old_chroma
    end = lambda *a, **k: os._exit(STOPPED)
    what, at = stage.split(": ")

    def half_removed(path):
        import shutil
        shutil.rmtree(os.path.join(path, "uploads"))
        end()

    def half_of_it(document, owner):
        folder = os.path.join(index_files.index_dir(owner), document)
        os.remove(os.path.join(folder, sorted(os.listdir(folder))[0]))
        end()
    remove = index_files.remove_document

    def all_of_it(document, owner):
        remove(document, owner)
        end()
    where, name, instead = {
        "account: marked": (erase, "_stop_work", end), "account: work stopped": (erase, "_erase_rows", end), "account: rows deleted": (erase, "_remove_folder", end),
        "account: half of the folder removed": (erase, "_remove_tree", half_removed), "account: folder removed": (erase, "_cross_off", end),
        "document: rows deleted": (erase, "_remove", end), "document: half of the index removed": (index_files, "remove_document", half_of_it),
        "document: index removed": (index_files, "remove_document", all_of_it), "document: rows deleted, old index folder": (old_chroma, "without_deleted", end),
        "document: others copied, old index folder": (old_chroma, "_remove", end), "dataset: rows deleted": (erase, "_remove", end)}[stage.replace("team:", "account:")]
    setattr(where, name, instead)


def stopped(given: dict) -> None:
    api = one.start()
    who = signed.SignedClient(api.app, tuple(given["who"]))
    stop_at(given["stage"])
    if given["what"] == "account":
        send(who, "/me/delete", {"confirm": "DELETE"})
    elif given["what"] == "team":
        send(who.within(given["team"]), "/workspace/delete", {"name": "Stopped"})
    else:
        send(who, f"/{given['what']}s/{given[given['what']]}", method="DELETE")
    os._exit(0)                                     # it was not stopped


def next_start(given: dict) -> None:
    api = one.start()
    from storage import database
    out = {}

    def left() -> tuple:
        with database.transaction() as c:
            return c.execute("SELECT (SELECT count(*) FROM erasures), (SELECT count(*) FROM users WHERE erasing) + (SELECT count(*) FROM ast_teams_being_erased())").fetchone()
    out["left before"] = left()
    first = signed.SignedClient(api.app, tuple(given["users"]["dataset: rows deleted"]["who"]))
    with first:
        end = time.time() + 60
        while time.time() < end and left() != (0, 0):
            time.sleep(0.1)
        out["left after"] = left()
        for stage, user in given["users"].items():
            who = signed.SignedClient(api.app, tuple(user["who"]))
            if stage.startswith("account"):
                out[stage] = who.get("/me", headers=one.H).status_code
            elif stage.startswith("team"):
                out[stage] = who.within(user["team"]).get("/datasets", headers=one.H).status_code
            else:
                embedded = one.docs.calls["embedded"]
                out[stage] = {"documents": [d["name"] for d in send(who, "/documents").json()["documents"]], "datasets": [d["name"] for d in send(who, "/datasets").json()["datasets"]],
                              "answer": send(who, "/rag/query", {"docId": user["keep"], "filename": "keep.txt", "query": "gardens?"}).json(), "embedded": one.docs.calls["embedded"] - embedded}
    with open(given["out"], "w", encoding="utf-8") as f:
        json.dump(out, f)
    os._exit(0)


def other_process(mode: str, given: dict) -> tuple[int, str]:
    from tests import ROOT
    r = subprocess.run([sys.executable, "-m", "tests.api.test_delete_resume", mode, json.dumps(given)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=240)
    return r.returncode, r.stderr[-1500:]


def main():
    db = signed.database()
    api = one.start()
    from audit import audit_store
    from erasure import erase
    from storage import database, local_store
    asha = signed.client(api)
    ben = asha.another("ben")
    fill(ben, "MARKBEN")
    rows = lambda sql, *p: db.connect("ast_owner").execute(sql, p).fetchall()
    before = one.belongs_to(db, ben.user_id)

    print("== stopped halfway ==")
    users = {}
    for n, (what, stage) in enumerate(STAGES):
        who = asha.another(f"stop{n}")
        team = signed.team("Stopped", **{f"stop{n}": "owner", "ben": "editor"}) if what == "team" else ""
        users[f"{what}: {stage}"] = {**fill(who.within(team), f"MARKSTOP{n}x", answers=False), "team": team}
        if "old index folder" in stage:
            old_index.make_old(db, users[f"{what}: {stage}"]["who"][0])
    assert audit_store.verify()["ok"]
    database.close()
    with ThreadPoolExecutor(5) as pool:
        ends = dict(zip(users, pool.map(lambda s: other_process("--stopped", {**users[s], "stage": s, "what": s.split(":")[0]}), users)))
    for stage, (code, error) in ends.items():
        check(f"({stage}: the process was stopped there)", code == STOPPED, (code, error))
    states = {s: rows("SELECT erasing FROM users WHERE id = %s", u["who"][0]) for s, u in users.items()}
    check("(each account is as far as its stage)", [states[s] for s in list(users)[:5]] == [[(True,)], [(True,)], [], [], []], states)
    out = os.path.join(os.environ["AST_TEST_STATE"], "next_start.json")
    code, error = other_process("--next-start", {"users": users, "out": out})
    check("(the next start ran)", code == 0, error)
    with open(out, encoding="utf-8") as f:
        after = json.load(f)
    os.remove(out)
    check("the next start found unfinished deletions and finished them all", after["left before"][0] >= 12 and after["left before"][1] == 4 and after["left after"] == [0, 0], (after["left before"], after["left after"]))
    for stage, user in users.items():
        left = everywhere(db, user["mark"] + ("" if stage.startswith(("account", "team")) else "DOC" if stage.startswith("document") else " sales"))
        home = local_store.user_dir(user["who"][0])
        if stage.startswith("account"):
            check(f"{stage}: the account, its folder and its text are gone", after[stage] == 401 and not os.path.exists(home) and left == [] and not rows("SELECT 1 FROM users WHERE id = %s", user["who"][0]), (after[stage], left))
        elif stage.startswith("team"):
            check(f"{stage}: the team, its folder and its text are gone, its owner is still there", after[stage] == 404 and left == [] and everywhere(db, user["team"]) in ([], ["table audit_entries"])
                  and not rows("SELECT 1 FROM workspaces WHERE id = %s", user["team"]) and len(rows("SELECT 1 FROM users WHERE id = %s", user["who"][0])) == 1, (after[stage], left, everywhere(db, user["team"])))
        elif stage.startswith("document"):
            got = after[stage]
            check(f"{stage}: its text is gone, and the other document still answers without being indexed again", got["documents"] == ["keep.txt"] and got["answer"].get("success") and "gardens" in str(got["answer"].get("sources"))
                  and got["embedded"] == 0 and left == [] and not [d for d in os.listdir(home) if d.startswith("chroma")] and len(os.listdir(os.path.join(home, "index"))) == 1, (got, left, os.listdir(home)))
        else:
            check(f"{stage}: its files are gone, the documents stay", after[stage]["datasets"] == [] and len(after[stage]["documents"]) == 2 and os.listdir(os.path.join(home, "versions")) == [] and left == [], (after[stage], left))
    check("the chain verifies after all of it", one.chain_holds())
    check("the user next door is still the same, to the byte", {k: v for k, v in one.belongs_to(db, ben.user_id).items() if k != "audit"} == {k: v for k, v in before.items() if k != "audit"})
    assert erase.resume()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    if len(sys.argv) > 2:
        {"--stopped": stopped, "--next-start": next_start}[sys.argv[1]](json.loads(sys.argv[2]))
    main()
