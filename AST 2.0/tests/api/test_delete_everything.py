"""
test_delete_everything.py - "Delete my data" removes an account with everything in it, and a stop at any point is finished.

Through the real API with a stand-in for the models. What happens when the backend is stopped halfway: test_delete_resume.py.
  * the page's counts are real, and the word must be typed, also when the page is left out
  * while it runs: new requests and sign-ins are refused, running work is waited for and leaves nothing
  * afterwards no file, no row and no memory has anything of the user, except the audit entries without their details
  * the user next door: not one row or file is different

Run from the "AST 2.0" folder:   python -m tests.api.test_delete_everything
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from tests.api import test_deleting as one
from tests.support import signed

FAIL = one.FAIL
check, send, upload, index, everywhere = one.check, one.send, one.upload, one.index, one.everywhere


def fill(who, mark: str, answers: bool = True) -> dict:
    """One cleaned dataset, one document that goes and one that stays, all with the mark; and saved answers about them."""
    sales = upload(who, one.SALES.replace("MARKSALES", mark), f"{mark} sales.csv")
    file = {"fileUrl": sales, "filename": f"{mark} sales.csv"}
    send(who, "/clean/duplicates", file)
    if answers:
        send(who, "/analyze", {**file, "query": "what is the sum of amount?"})
        send(who, "/auto-analyze", file)
    goes = index(who, upload(who, f"Private words {mark}DOC.", f"{mark} plan.txt"), f"{mark} plan.txt")["result"]["documentId"]
    keep = index(who, upload(who, "Kept words about gardens.", "keep.txt"), "keep.txt")["result"]["documentId"]
    send(who, "/rag/query", {"docId": goes, "filename": f"{mark} plan.txt", "query": f"what of {mark}?"})
    return {"who": who.who, "dataset": one.id_of(who, f"{mark} sales.csv"), "document": goes, "keep": keep, "mark": mark}


def main():
    db = signed.database()
    api = one.start()
    from audit import audit_ledger
    from analysis import profiler
    from auth import accounts
    from llm import llm_provider
    from rag import index_jobs, rag_engine
    from storage import cache_layer, database, local_store, result_store, session_cache
    asha = signed.client(api)
    ben = asha.another("ben")
    fill(ben, "MARKBEN")
    fill(asha, "MARKASHA")
    upload(asha, "never indexed MARKASHA", "MARKASHA idle.txt")
    rows = lambda sql, *p: db.connect("ast_owner").execute(sql, p).fetchall()
    actor = rows("SELECT audit_actor FROM users WHERE id = %s", asha.user_id)[0][0]
    folder = local_store.user_dir(asha.user_id)
    rag_engine.close_indexes()
    before = one.belongs_to(db, ben.user_id)

    print("== before it is confirmed ==")
    found = send(asha, "/me/deletion").json()
    check("the counts are real", found["counts"] == {"signIns": 1, "datasets": 1, "versions": 2, "documents": 2, "answers": 3, "neverIndexed": 1}, found["counts"])
    check("... and said in words", found["goes"] == ["your account", "1 linked sign-in", "1 dataset", "2 documents", "3 saved answers", "1 uploaded document that was never indexed"], found["goes"])
    for word in ("", "delete", "DELETE ", "yes"):
        r = send(asha, "/me/delete", {"confirm": word}).json()
        check(f"the word {word!r} deletes nothing", r["success"] is False and send(asha, "/datasets").json()["total"] == 1, r)

    print("\n== while it is being deleted ==")
    reached, go_on, model = threading.Event(), threading.Event(), rag_engine.llm_chat_call

    def slow(*a, **k):
        reached.set()
        go_on.wait(20)
        return model(*a, **k) + " MARKASHA late"
    rag_engine.llm_chat_call = slow
    doc = send(asha, "/documents?search=plan").json()["documents"][0]["id"]
    post = lambda path, body: asha.post(path, json=body, headers=one.H)       # not send(): two threads cannot both hold back what is printed
    with ThreadPoolExecutor(2) as pool:
        running = pool.submit(post, "/rag/query", {"docId": doc, "filename": "MARKASHA plan.txt", "query": "slow one"})
        reached.wait(20)
        deleting = pool.submit(post, "/me/delete", {"confirm": "DELETE"})
        end = time.time() + 10
        while time.time() < end and not rows("SELECT 1 FROM users WHERE id = %s AND erasing", asha.user_id):
            time.sleep(0.02)
        time.sleep(0.3)
        check("a new request is refused", asha.get("/me", headers=one.H).status_code == 401 and asha.get("/datasets", headers=one.H).status_code == 401)
        with database.transaction() as c:
            try:
                refused = accounts.sign_in(c, "google", "test-asha", "asha", [accounts.Email("asha@example.com", True, True)])
            except accounts.SignInRefused as e:
                refused = e.code
        check("so is a sign-in, with a sentence of its own", refused == "being_deleted", refused)
        check("it waits for the request that is still running", not deleting.done() and os.path.isdir(folder))
        go_on.set()
        done = deleting.result(60).json()
        running.result(60)
    rag_engine.llm_chat_call = model
    check("it is done, with nothing left over", done == {"success": True, "finished": True}, done)

    print("\n== afterwards ==")
    check("the folder is gone, and so is the note about it", not os.path.exists(folder) and rows("SELECT path FROM erasures") == [], rows("SELECT path FROM erasures"))
    check("the planted text is in no file and no table", everywhere(db, "MARKASHA") == [], everywhere(db, "MARKASHA"))
    check("neither is the user id or the email address", everywhere(db, asha.user_id) == everywhere(db, "asha@example.com") == [], (everywhere(db, asha.user_id), everywhere(db, "asha@example.com")))
    kept = rows("SELECT body, detail, detail_salt FROM audit_entries WHERE actor = %s", actor)
    check("the audit entries are kept, all without their details", len(kept) > 10 and all(d is None and s is None for _, d, s in kept), [k for k in kept if k[1]][:3])
    check("... the last ones say that the account was deleted", "account_deleted" in {json.loads(b)["event"] for b, _, _ in kept})
    check("the chain verifies", one.chain_holds())
    keys = [str(k) for c in (cache_layer.frame_cache, cache_layer.result_cache) for k in c._data] + [str(k) for c in (session_cache._cache, result_store._items, audit_ledger._store, profiler._PROFILE_CACHE,
            llm_provider._cache, rag_engine._open, rag_engine._indexed) for k in c] + [str(j.session_id) for j in index_jobs._jobs.values()]
    check("nothing in memory is hers", not [k for k in keys if asha.user_id in k] and [k for k in keys if ben.user_id in k], [k for k in keys if asha.user_id in k])
    check("his rows and files are the same, to the byte", {k: v for k, v in one.belongs_to(db, ben.user_id).items() if k != "audit"} == {k: v for k, v in before.items() if k != "audit"})
    check("... and his audit entries kept their details", one.belongs_to(db, ben.user_id)["audit"][1] >= before["audit"][1])
    with database.transaction() as c:
        again = accounts.sign_in(c, "google", "test-asha", "asha", [accounts.Email("asha@example.com", True, True)])
    check("signing in again starts a new, empty account", str(again.user_id) != asha.user_id)

    print("\n== a file that is still open in another program ==")
    carl = asha.another("carl")
    fill(carl, "MARKCARL", answers=False)
    rag_engine.close_indexes()
    at = os.path.join(local_store.upload_dir(carl.user_id), sorted(os.listdir(local_store.upload_dir(carl.user_id)))[0])
    with open(at, "rb"):
        out = send(carl, "/me/delete", {"confirm": "DELETE"}).json()
        held = os.path.exists(at)
    end = time.time() + 40
    while time.time() < end and os.path.exists(local_store.user_dir(carl.user_id)):
        time.sleep(0.2)
    check("(Windows did not let go of it)", held or os.name != "nt")
    check("the answer says that files are left, and they go once it is closed", out == {"success": True, "finished": not held} and not os.path.exists(local_store.user_dir(carl.user_id)), out)
    time.sleep(0.5)
    check("... with the note", rows("SELECT path FROM erasures") == [], rows("SELECT path FROM erasures"))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
