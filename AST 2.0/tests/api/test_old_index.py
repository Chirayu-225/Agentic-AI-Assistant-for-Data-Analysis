"""
test_old_index.py - the first start brings the old Chroma indexes over: without embedding, and compared before anything is removed.
A stop in the middle of it: test_old_index_stopped.py.

Made-up Chroma folders in a temporary data folder, written as the app used to. Other processes play the starts.
  * after the first start every document answers from files, with the same passages, nothing embedded, no old folder left
  * a folder that is damaged, a document that is incomplete and a copy that is not the same: the old folder stays to the byte, the
    log names the document by its id and says nothing of its contents, the app works, and the page offers to index it again
  * a document or an account deleted before its index was brought over leaves no text in the old folder
  * another process that is at it already, and a question that comes before the copy has

Run from the "AST 2.0" folder:   python -m tests.api.test_old_index
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import time

from tests.api import test_deleting as one
from storage.space import personal  # noqa: E402
from tests.support import old_index, signed

FAIL = one.FAIL
check, send, everywhere, upload, index = one.check, one.send, one.everywhere, one.upload, one.index
STOPPED = 9
STAGES = ["half of the vectors written", "copied, not compared", "compared, not switched", "one of two switched", "all switched", "half of the old folder removed", "old folder removed"]


def fill(who, mark: str) -> dict:
    """Two documents, one of them with several passages, and what each answers now."""
    long = "\n\n".join(f"{mark} part {i}. " + f"word{i} " * 150 for i in range(12))
    docs = {name: index(who, upload(who, text, name), name)["result"]["documentId"] for name, text in ((f"{mark} long.txt", long), (f"{mark} short.txt", f"Short words of {mark}."))}
    return {"who": who.who, "mark": mark, "docs": docs, "answers": answers(who, docs)}


def new_person(db, first, n: int, make: bool = True):
    who = first.another(f"p{n}")
    p = fill(who, f"MARKP{n}x")
    if make:
        old_index.make_old(db, who.user_id)
    return who, p


def answers(who, docs: dict) -> dict:
    out = {}
    for name, doc in docs.items():
        out[name] = [send(who, path, {"docId": doc, "filename": name, "query": "part 7?"}).json() for path in ("/rag/query", "/rag/insights")]
        for a in out[name]:
            a.pop("saved", None)
    return json.loads(json.dumps(out))


def stop_at(stage: str) -> None:
    """Makes this process end, as if it was killed, when the copy reaches the stage."""
    from rag import index_files, old_chroma
    from storage import documents
    end = lambda *a, **k: os._exit(STOPPED)
    take, seen = documents.take_index, []

    def second(*a):
        seen.append(1)
        end() if len(seen) == 2 else None
        return take(*a)

    def half(f):
        f.truncate(200)
        end()

    def half_removed(owner):
        os.remove(os.path.join(old_chroma.folder(owner), "chroma.sqlite3"))
        end()
    remove = old_chroma._remove

    def after(owner):
        remove(owner)
        end()
    where, name, instead = {
        STAGES[0]: (index_files, "_to_disk", half), STAGES[1]: (old_chroma, "_switch_if_same", end), STAGES[2]: (documents, "take_index", end), STAGES[3]: (documents, "take_index", second),
        STAGES[4]: (old_chroma, "_remove", end), STAGES[5]: (old_chroma, "_remove", half_removed), STAGES[6]: (old_chroma, "_remove", after)}[stage]
    setattr(where, name, instead)


def stopped(given: dict) -> None:
    one.start()
    stop_at(given["stage"])
    from rag import old_chroma
    old_chroma.bring_over(personal(given["user"]))
    os._exit(0)                                     # it was not stopped


def started(given: dict) -> None:
    """A start of the app: waits until its start-up work is done, then asks everything again."""
    log = io.StringIO()
    api = one.start()
    from rag import index_files, old_chroma
    if given.get("altered"):                        # the disk gives back something else than was written
        real = index_files.read
        index_files.read = lambda name, owner: index_files.Index(real(name, owner).passages, real(name, owner).vectors + 1e-6)
    sweep, done = api._sweep_files, []

    def swept():
        with contextlib.redirect_stdout(log):
            sweep()
        done.append(1)
    api._sweep_files = swept
    out, people = {}, given["people"]
    first = next(iter(people.values()))
    with signed.SignedClient(api.app, tuple(first["who"])):
        end = time.time() + 100
        while time.time() < end and not done:
            time.sleep(0.05)
        index_files.read = real if given.get("altered") else index_files.read
        out["embedded"] = one.docs.calls["embedded"]
        for key, p in people.items():
            who = signed.SignedClient(api.app, tuple(p["who"]))
            out[key] = {"answers": answers(who, p["docs"]), "opened": {n: send(who, f"/documents/{d}/open", {}).json() for n, d in p["docs"].items()}, "old": old_chroma.there(who.user_id),
                        "files": sorted(os.path.relpath(os.path.join(at, f), index_files.index_dir(who.user_id)) for at, _, names in os.walk(index_files.index_dir(who.user_id)) for f in names)}
        out["embedded by asking"] = one.docs.calls["embedded"] - out["embedded"]
    out["log"] = log.getvalue()
    with open(given["out"], "w", encoding="utf-8") as f:
        json.dump(out, f)
    os._exit(0)


def process(mode: str, given: dict) -> tuple[int, str]:
    from tests import ROOT
    path = os.path.join(os.environ["AST_TEST_STATE"], f"given_{time.time_ns()}_{given.get('user', '')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(given, f)
    r = subprocess.run([sys.executable, "-m", "tests.api.test_old_index", mode, path], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200)
    os.remove(path)
    return r.returncode, r.stderr[-1500:]


def start_again(people: dict, **more) -> dict:
    out = os.path.join(os.environ["AST_TEST_STATE"], f"started_{time.time_ns()}.json")
    code, error = process("--started", {"people": people, "out": out, **more})
    if code:
        raise RuntimeError(error)
    with open(out, encoding="utf-8") as f:
        found = json.load(f)
    os.remove(out)
    return found


def main():
    import hashlib
    db = signed.database()
    api = one.start()
    from rag import index_files, old_chroma
    from storage import database, documents, local_store, work_locks
    asha = signed.client(api)
    rows = lambda sql, *p: db.connect("ast_owner").execute(sql, p).fetchall()
    names = iter(range(1000))

    person = lambda make=True: new_person(db, asha, next(names), make)
    held = lambda u: {os.path.relpath(os.path.join(at, f), old_chroma.folder(u)): hashlib.sha256(open(os.path.join(at, f), "rb").read()).hexdigest()
                      for at, _, fs in os.walk(old_chroma.folder(u)) for f in fs}

    # Everything a later start needs is made first, so that one start can show several cases
    print("== the first start ==")
    good = dict(zip(("one", "two"), (person() for _ in range(2))))
    new = person(make=False)
    was = {k: rows("SELECT id, indexed_at, status, chunk_count FROM documents WHERE workspace_id = %s ORDER BY id", w.user_id) for k, (w, _) in good.items()}
    check("(the old folders are there, and the documents have no files)", all(old_chroma.there(w.user_id) and not os.path.exists(index_files.index_dir(w.user_id)) for w, _ in good.values()))
    bad = {"cannot be opened": person(), "vectors damaged": person(make=False), "a passage missing": None, "not in the folder": person()}
    old_index.damage(old_chroma.folder(bad["cannot be opened"][0].user_id), "chroma.sqlite3")
    w, p = bad["vectors damaged"]                               # Chroma has a file of vectors only for a large document
    large = documents.get(w.user_id, p["docs"][f"{p['mark']} long.txt"])
    index_files.remove(large.index, w.user_id)
    index_files.write(large.index, [f"{p['mark']} {i}" for i in range(1500)], __import__("numpy").random.default_rng(1).normal(size=(1500, 384)), w.user_id)
    with db.connect("ast_owner") as c:
        c.execute("UPDATE documents SET chunk_count = 1500 WHERE id = %s", (large.id,))
    old_index.make_old(db, w.user_id)
    old_index.damage(old_chroma.folder(w.user_id), "data_level0.bin", cut=True)
    w = asha.another("incomplete")
    p = fill(w, "MARKHALFx")
    old_index.make_old(db, w.user_id, leave_out=[p["docs"]["MARKHALFx long.txt"]])
    bad["a passage missing"] = (w, p)
    w, p = bad["not in the folder"]
    c = old_index.client(old_chroma.folder(w.user_id))
    c.delete_collection(documents.get(w.user_id, p["docs"][f"{p['mark']} short.txt"]).id.hex)
    c.close()
    stranger = personal("00000000-0000-4000-8000-00000000000f")          # a folder of nobody this database knows
    os.makedirs(old_chroma.folder(stranger))
    open(os.path.join(old_chroma.folder(stranger), "chroma.sqlite3"), "wb").close()
    before = {k: held(w.user_id) for k, (w, _) in bad.items()}
    everyone = {**good, "new": new, **bad}
    after = start_again({k: p for k, (_, p) in everyone.items()})
    check("nothing was embedded, by the copy or by asking", after["embedded"] == after["embedded by asking"] == 0, after["embedded"])
    same = lambda k: after[k]["answers"] == json.loads(json.dumps(everyone[k][1]["answers"]))
    for k in good:
        check(f"user {k}: every document gives the same answers, passages and distances as before", same(k), after[k]["answers"])
        check("... and opens as it was", all(o["success"] for o in after[k]["opened"].values()), after[k]["opened"])
        check("... from two files for each document, and the old folder is gone", len(after[k]["files"]) == 4 and not after[k]["old"], after[k]["files"])
        now = rows("SELECT id, indexed_at, status, chunk_count FROM documents WHERE workspace_id = %s ORDER BY id", good[k][0].user_id)
        check("... so a saved answer does not say that the document was indexed again", now == was[k], now)
    check("a user who only has new indexes is left alone", same("new") and len(after["new"]["files"]) == 4)

    print("\n== what cannot be brought over ==")
    long, short = (lambda k: f"{bad[k][1]['mark']} long.txt"), (lambda k: f"{bad[k][1]['mark']} short.txt")
    for k, works in (("cannot be opened", []), ("vectors damaged", [short]), ("a passage missing", [short]), ("not in the folder", [long])):
        out, p = after[k], bad[k][1]
        fine = [f(k) for f in works]
        check(f"{k}: the others of this user were brought over", all(out["answers"][n] == p["answers"][n] for n in fine) and len(out["files"]) == 2 * len(fine), out["files"])
        lost = [n for n in p["docs"] if n not in fine]
        check("... this one says so in words, and offers to be indexed again", all(out["opened"][n].get("canIndexAgain") is True and out["opened"][n]["status"] == "missing" and out["answers"][n][0]["success"] is False
              and out["answers"][n][0].get("canIndexAgain") for n in lost), [out["opened"][n] for n in lost])
        if k == "not in the folder":
            check("... and nothing in the old folder was waited for", not out["old"])
            continue
        check("... the old folder stays", out["old"] and "chroma.sqlite3" in held(bad[k][0].user_id))
        if k == "cannot be opened":
            check("... to the byte", held(bad[k][0].user_id) == before[k])
        check("... and the log names the document by its id", all(p["docs"][n] in after["log"] for n in lost), after["log"])
    check("the log says nothing of any text or file name", "MARK" not in after["log"] and "word" not in after["log"] and "Chroma is not needed" not in after["log"], after["log"])
    check("a folder of nobody this database knows is left alone", old_chroma.there(stranger))
    index_files.remove_folder(local_store.user_dir(stranger))
    w, p = bad["a passage missing"]
    again = index(w, "local://" + rows("SELECT file_sha256 FROM documents WHERE id = %s", p["docs"][long("a passage missing")])[0][0][:32], long("a passage missing"))["result"]
    check("indexing it again makes it whole, as the same document", again["success"] and again["documentId"] == p["docs"][long("a passage missing")] and answers(w, p["docs"]) == p["answers"], again)
    check("... and then the old folder can go", old_chroma.bring_over(w.user_id) == old_chroma.GONE and not old_chroma.there(w.user_id))

    print("\n== a copy that is not the same ==")
    w, p = person()
    kept = held(w.user_id)
    after = start_again({"x": p}, altered=True)
    check("vectors that differ by a millionth: not switched, and the copy is removed", all(d.index_id is None for d in documents.list_all(w.user_id)[0]) and after["x"]["old"] and kept.keys() <= held(w.user_id).keys(), after["log"])
    check("... and the log says which", all(d in after["log"] for d in p["docs"].values()) and "MARK" not in after["log"], after["log"])
    after = start_again({"x": p})
    check("the next start tries again, and finishes", after["x"]["answers"] == p["answers"] and not after["x"]["old"] and after["embedded"] == 0, after["log"])
    check("a start that removed the last one says that Chroma is not needed any more", "Chroma is not needed any more" in after["log"] or any(old_chroma.there(u) for u in local_store.places_on_disk()), after["log"])

    print("\n== asked, deleted or worked on before the copy ==")
    w, p = person()
    check("a question that comes first brings the index over, and is answered", answers(w, p["docs"]) == p["answers"] and not old_chroma.there(w.user_id))
    w, p = person()
    mine = [n for n in p["docs"]]
    out = send(w, f"/documents/{p['docs'][mine[0]]}", method="DELETE").json()
    check("a document is deleted: its text is in no file, the old folder included", out == {"success": True} and everywhere(db, f"{p['mark']} part") == [] and not old_chroma.there(w.user_id), everywhere(db, f"{p['mark']} part"))
    check("... and the other one was brought over", answers(w, {mine[1]: p["docs"][mine[1]]}) == {mine[1]: p["answers"][mine[1]]})
    w, p = person()
    old_index.damage(old_chroma.folder(w.user_id), "chroma.sqlite3")
    out = send(w, f"/documents/{p['docs'][mine[0].replace(mine[0].split()[0], p['mark'])]}", method="DELETE").json()
    rest = send(w, "/documents").json()["documents"]
    check("the same with a damaged old folder: the deleted text goes all the same, and the other document can be indexed again", out == {"success": True} and everywhere(db, f"{p['mark']} part") == []
          and not old_chroma.there(w.user_id) and send(w, f"/documents/{rest[0]['id']}/open", {}).json().get("canIndexAgain") is True, out)
    w, p = person()
    out = send(w, "/me/delete", {"confirm": "DELETE"}).json()
    check("an account is deleted: nothing of it is left", out == {"success": True, "finished": True} and everywhere(db, p["mark"]) == [] and not os.path.exists(local_store.user_dir(w.user_id)), out)
    w, p = person()
    other = db.connect("ast_app", autocommit=True)          # plays another process that is copying
    number = work_locks.number("old index", w.user_id)
    other.execute("SELECT pg_advisory_lock(%s)", (number,))
    check("while another process is at it, this one waits and then leaves it alone", old_chroma.bring_over(w.user_id, 0.5) == old_chroma.LATER and old_chroma.there(w.user_id) and not os.path.exists(index_files.index_dir(w.user_id)))
    other.close()
    check("... and takes over when that one is gone", old_chroma.bring_over(w.user_id) == old_chroma.GONE and answers(w, p["docs"]) == p["answers"])
    w, p = person()
    import importlib.util
    real = importlib.util.find_spec
    importlib.util.find_spec = lambda n, *a: None if n == "chromadb" else real(n, *a)
    with contextlib.redirect_stdout(io.StringIO()) as log:
        what = old_chroma.bring_over(w.user_id)
    check("without chromadb installed the old folder stays, and the log says why", what == old_chroma.LATER and old_chroma.there(w.user_id) and "chromadb is not installed" in log.getvalue(), log.getvalue())
    importlib.util.find_spec = real

    w, p = person()
    deadly = os.path.join(os.environ["AST_TEST_STATE"], "deadly_reader.py")
    names = [d.name for d in documents.list_all(w.user_id)[0]]       # as they are read. The first one ends the process that reads it, as a damaged one can
    with open(old_chroma._READER, encoding="utf-8") as f, open(deadly, "w", encoding="utf-8") as g:
        g.write(f.read().replace("        try:\n            texts, vectors", f"        if name == {documents.get(w.user_id, p['docs'][names[0]]).id.hex!r}:\n            os._exit(5)\n        try:\n            texts, vectors"))
    real, old_chroma._READER = old_chroma._READER, deadly
    with contextlib.redirect_stdout(io.StringIO()) as log:
        what = old_chroma.bring_over(w.user_id)
    old_chroma._READER = real
    got = {n: index_files.exists(documents.get(w.user_id, d).index, w.user_id) for n, d in p["docs"].items()}
    check("a document that ends the process reading it: the app goes on, the other one is brought over, the old folder stays", what == old_chroma.KEPT and got == {names[0]: False, names[1]: True} and old_chroma.there(w.user_id)
          and p["docs"][names[0]] in log.getvalue() and p["docs"][names[1]] not in log.getvalue(), (what, got, log.getvalue()))

    print("\n== indexing again ==")
    w, p = new
    name = f"{p['mark']} short.txt"
    doc = p["docs"][name]
    first = documents.get(w.user_id, doc)
    again = {"fileUrl": first.url, "filename": name, "again": True}
    from rag import rag_engine
    embed, rag_engine.embed_chunks = rag_engine.embed_chunks, lambda *a, **k: 1 / 0
    out = send(w, "/rag/index", again).json()
    rag_engine.embed_chunks = embed
    check("it fails: the user is told, and the document goes on with its earlier index", out["success"] is False and documents.get(w.user_id, doc).index == first.index and answers(w, {name: doc}) == {name: p["answers"][name]}, out)
    from storage import job_queue
    from tests.api import test_documents
    test_documents.WORKERS.pop().end()          # what follows is about a job that nobody does
    finish, fail = documents.finish, documents.fail
    documents.finish = documents.fail = lambda *a, **k: 1 / 0
    out = send(w, "/rag/index", again).json()
    documents.finish, documents.fail = finish, fail
    with database.transaction(w.user_id) as c:
        c.execute("UPDATE jobs SET lease_until = now() - interval '1 second' WHERE document_id = %s AND status = 'running'", (doc,))
    with db.connect("ast_owner") as c:
        c.execute("UPDATE jobs SET crashes = 1 WHERE document_id = %s AND status = 'running'", (doc,))
    check("(the record was not switched)", out["success"] is False and documents.get(w.user_id, doc).status == "indexing", out)
    check("a stop before the record is switched: the earlier index answers", answers(w, {name: doc}) == {name: p["answers"][name]})
    job_queue.take()
    check("... and a worker that finds its job given up twice calls the document ready", documents.get(w.user_id, doc).status == "ready")
    out = send(w, "/rag/index", again).json()
    then = documents.get(w.user_id, doc)
    check("it succeeds: new files, and those before are gone", out["success"] and then.index != first.index and index_files.exists(then.index, w.user_id) and not index_files.exists(first.index, w.user_id), out)
    look = documents.get
    documents.get = lambda *a: __import__("dataclasses").replace(first, status="ready") if not stale.append(1) and len(stale) == 1 else look(*a)
    stale = []
    real_has, api.has_index = api.has_index, lambda *a: True
    out = send(w, "/rag/query", {"docId": doc, "filename": name, "query": "part 7?"}).json()
    documents.get, api.has_index = look, real_has
    check("a question that had looked up the earlier index just before is asked of the new one", out["success"] is True, out)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    if len(sys.argv) > 2:
        with open(sys.argv[2], encoding="utf-8") as f:
            {"--stopped": stopped, "--started": started}[sys.argv[1]](json.load(f))
    main()
