"""
test_two_processes.py - a deletion in one process of the app while another one works, and nothing of the text is left.

This process is A. A second real process of the app, B, has the same throwaway database and the same data folder, does what it is
told and can be held at a point in the middle of its work. A marker text is planted, and every file and table is searched after.
  * B answers, uploads or indexes while A deletes: A waits, B ends its work, and B forgets what it had in memory
  * B is killed: A goes on at once
  * the connection with the locks is cut: running work takes its lock again, or writes nothing when its user is gone by then
  * a deletion that did not take place, or whose process was killed, does not leave anything stopped
  * two processes finish deletions at the same moment: each is finished by one

Run from the "AST 2.0" folder:   python -m tests.api.test_two_processes
"""
import contextlib
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from tests.api import test_deleting as one
from tests.api.test_delete_everything import fill
from tests.support import signed

FAIL = one.FAIL
check, everywhere, H = one.check, one.everywhere, one.H


# ── what both processes can be told ──────────────────────────────────────────

class Holds:
    """Points in the code where a thread can be made to wait: hold(point), then reached(point), then go(point)."""

    def __init__(self):
        from erasure import erase
        from rag import rag_engine
        from storage import datasets, session_cache
        from analysis import query_engine
        self.at, self.seen = {}, {}
        for point, where, name in (("asked the model", rag_engine, "llm_chat_call"), ("embedding", rag_engine, "embed_chunks"), ("file in place", datasets, "record"),
                                   ("asked for a plan", query_engine, "llm_with_fallback"), ("keeping a table", session_cache, "put"), ("removing a folder", erase, "_remove_folder"), ("deleting rows", erase, "_delete")):
            setattr(where, name, self._wrap(point, getattr(where, name)))

    def _wrap(self, point, real):
        def held(*a, **k):
            self.seen[point] = self.seen.get(point, 0) + 1
            if point in self.at:
                reached, go = self.at[point]
                reached.set()
                go.wait(60)
            return real(*a, **k)
        return held

    def hold(self, point):
        self.at[point] = threading.Event(), threading.Event()

    def reached(self, point):
        return self.at[point][0].wait(30)

    def go(self, point):
        self.at.pop(point)[1].set()


def in_memory(word: str) -> list[str]:
    """Which caches of this process hold the word, in a key or a value."""
    from analysis import profiler
    from audit import audit_ledger
    from llm import llm_provider
    from rag import index_jobs
    from storage import cache_layer, result_store, session_cache
    out = []
    for name, kept in {"files": cache_layer.frame_cache._data, "reports": cache_layer.result_cache._data, "tables": session_cache._cache, "joins": result_store._items,
                       "profiles": profiler._PROFILE_CACHE, "replies": llm_provider._cache, "ledger": audit_ledger._store,
                       "jobs": {k: j.result for k, j in index_jobs._jobs.items()}}.items():
        def text(v, deep=0):
            if hasattr(v, "to_csv"):
                return v.to_csv()
            if isinstance(v, (list, tuple, set)) and deep < 4:
                return " ".join(text(x, deep + 1) for x in v)
            if isinstance(v, dict) and deep < 4:
                return " ".join(text(x, deep + 1) for kv in v.items() for x in kv)
            return " ".join(text(x, deep + 1) for x in vars(v).values()) if hasattr(v, "__dict__") and deep < 4 and not callable(v) else repr(v)
        if any(word in text(k) + " " + text(v) for k, v in list(kept.items())):
            out.append(name)
    return out


def b_main() -> None:
    """Process B: one command on each line of its input, one answer on each line that begins with '> '."""
    api = one.start()
    from erasure import erase
    from storage import work_locks
    holds, results, heard = Holds(), {}, []
    real_connect, blocked = work_locks.psycopg.connect, threading.Event()
    say = lambda x: print("> " + json.dumps(x), flush=True)

    def connect(*a, **k):
        if blocked.is_set() and k.get("application_name") == "ast locks":
            raise work_locks.psycopg.OperationalError("kept from connecting by the test")
        return real_connect(*a, **k)
    work_locks.psycopg = type("P", (), {**{n: getattr(work_locks.psycopg, n) for n in ("Error", "OperationalError", "InterfaceError")}, "connect": staticmethod(connect)})

    def ask(who, method, path, body, raw):
        client = signed.SignedClient(api.app, tuple(who))
        r = client.request(method, path, headers={**H, "x-filename": raw[0]}, content=raw[1].encode()) if raw else client.request(method, path, json=body, headers=H)
        return [r.status_code, r.json()]
    do = {"ask": lambda name, *a: results.__setitem__(name, pool.submit(ask, *a)), "result": lambda name: results[name].result(60), "hold": holds.hold, "reached": holds.reached,
          "go": holds.go, "seen": lambda point: holds.seen.get(point, 0), "in memory": in_memory, "block": blocked.set, "unblock": blocked.clear,
          "connected": lambda: work_locks._conn is not None, "resume": erase.resume, "wait": lambda s: setattr(erase, "WAIT_S", s), "deaf": lambda: heard.append(work_locks._handlers.pop("stop")), "hears": lambda: work_locks.on_signal("stop", heard.pop())}
    with ThreadPoolExecutor(8) as pool:
        say("ready")
        for line in sys.stdin:
            name, *given = json.loads(line)
            try:
                say(["ok", do[name](*given)])
            except Exception as e:
                say(["error", f"{type(e).__name__}: {e}"])


class B:
    def __init__(self):
        from tests import ROOT
        self.log = []
        self.p = subprocess.Popen([sys.executable, "-m", "tests.api.test_two_processes", "B"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
        self.answers = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.answers.get(timeout=90)

    def _read(self):
        for line in self.p.stdout:
            self.answers.put(json.loads(line[2:])) if line.startswith("> ") else self.log.append(line)

    def __call__(self, *command):
        self.p.stdin.write(json.dumps(command) + "\n")
        self.p.stdin.flush()
        kind, value = self.answers.get(timeout=90)
        if kind == "error":
            raise RuntimeError(f"B: {command[0]}: {value}\n" + "".join(self.log[-20:]))
        return value

    def ask(self, name, who, method, path, body=None, raw=None):
        self("ask", name, list(who.who), method, path, body, raw)

    def kill(self):
        self.p.kill()
        self.p.wait(20)


def until(what, seconds=15) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.05)
    return bool(what())


def main():
    db = signed.database()
    api = one.start()
    from erasure import erase
    from storage import database, in_use, local_store, work_locks
    holds = Holds()
    first = signed.client(api)
    root = db.connect("ast_owner", autocommit=True)
    app_role = db.connect("ast_app", autocommit=True)          # only the role itself may end its connections
    rows = lambda sql, *p: root.execute(sql, p).fetchall()
    ask = lambda who, method, path, body=None: who.request(method, path, json=body, headers=H).json()
    query = lambda user, which="document", name=None: {"docId": user[which], "filename": name or f"{user['mark']} plan.txt", "query": f"what of {user['mark']}?"}
    pool = ThreadPoolExecutor(8)
    folder = lambda who: local_store.user_dir(who.user_id)
    names = iter(range(100))

    def person(answers=False):
        n = next(names)
        who = first.another(f"p{n}")
        with contextlib.redirect_stdout(io.StringIO()):
            return who, fill(who, f"MARKP{n}x", answers=answers)

    def cut(which) -> int:
        """Ends the connections with the locks: of this process, or of the others."""
        mine = work_locks._conn.info.backend_pid
        return len(app_role.execute(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'ast locks' AND datname = current_database() AND pid {'=' if which == 'A' else '<>'} %s", (mine,)).fetchall())
    b, spare = pool.submit(B), pool.submit(B)
    b = b.result()
    out = lambda user, path=None: ask(*user, path)

    print("== B answers while A deletes the account ==")
    who, user = person(answers=True)
    b.ask("sum", who, "POST", "/analyze", {"fileUrl": rows_url(rows, user), "filename": f"{user['mark']} sales.csv", "query": "what is the sum of amount?"})
    b("result", "sum")
    check("(B has something of it in memory)", b("in memory", who.user_id) or b("in memory", user["mark"]))
    b("hold", "asked the model")
    b.ask("late", who, "POST", "/rag/query", query(user))
    b("reached", "asked the model")
    deleting = pool.submit(ask, who, "POST", "/me/delete", {"confirm": "DELETE"})
    until(lambda: rows("SELECT 1 FROM users WHERE id = %s AND erasing", who.user_id))
    b.ask("new", who, "GET", "/datasets")
    check("a new request is refused in B too", b("result", "new")[0] == 401)
    time.sleep(0.5)
    check("A waits for B", not deleting.done() and os.path.isdir(folder(who)))
    b("go", "asked the model")
    done = deleting.result(60)
    b("result", "late")
    check("then it is finished", done == {"success": True, "finished": True}, done)
    check("nothing of the text is left", everywhere(db, user["mark"]) == [] and not os.path.exists(folder(who)), everywhere(db, user["mark"]))
    check("... nor in the memory of B", until(lambda: b("in memory", user["mark"]) == b("in memory", who.user_id) == []), (b("in memory", user["mark"]), b("in memory", who.user_id)))

    print("\n== B indexes a document while A deletes it ==")
    who, user = person()
    b("hold", "embedding")
    b.ask("again", who, "POST", "/rag/index", {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True})
    b("reached", "embedding")
    deleting = pool.submit(ask, who, "DELETE", f"/documents/{user['document']}")
    time.sleep(0.5)
    check("A waits for B", not deleting.done())
    b("go", "embedding")
    done, late = deleting.result(60), b("result", "again")[1]
    check("B ends its work instead of finishing it", done["success"] and not late["success"], (done, late))
    check("nothing of the document is left", everywhere(db, user["mark"] + "DOC") == [], everywhere(db, user["mark"] + "DOC"))
    b.ask("kept", who, "POST", "/rag/query", query(user, "keep", "keep.txt"))
    check("the other document answers in both processes", b("result", "kept")[1]["success"] and ask(who, "POST", "/rag/query", query(user, "keep", "keep.txt"))["success"])
    check("... and B does not have the deleted one in memory", b("in memory", user["mark"] + "DOC") == [], b("in memory", user["mark"] + "DOC"))

    print("\n== B works on a dataset while A deletes it ==")
    who, user = person()
    file = {"fileUrl": rows_url(rows, user), "filename": f"{user['mark']} sales.csv"}
    b("hold", "asked for a plan")
    b.ask("late", who, "POST", "/analyze", {**file, "query": "which region is odd, and why?"})
    b("reached", "asked for a plan")
    done = ask(who, "DELETE", f"/datasets/{user['dataset']}")
    b("go", "asked for a plan")
    b("result", "late")
    left = lambda: everywhere(db, user["mark"] + " sales") + everywhere(db, f"{user['mark']},")
    check("nothing of it is left, and nothing was saved about it", done["success"] and left() == [], (done, left()))
    check("... nor in the memory of B, although B was still working with it", until(lambda: b("in memory", user["mark"]) == []), b("in memory", user["mark"]))

    who, user = person()
    file = {"fileUrl": rows_url(rows, user), "filename": f"{user['mark']} sales.csv"}
    b("hold", "keeping a table")
    b.ask("late", who, "POST", "/analyze", {**file, "query": "what is the sum of amount?"})
    b("reached", "keeping a table")
    done = ask(who, "DELETE", f"/datasets/{user['dataset']}")
    time.sleep(0.5)                 # the signal has come, and B has emptied its memory
    b("go", "keeping a table")
    b("result", "late")
    check("what B had read before and keeps after the signal goes when its work ends", done["success"] and b("in memory", user["mark"]) == [], b("in memory", user["mark"]))

    print("\n== the signal has not arrived yet ==")
    who, user = person()
    again = {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True}
    holds.hold("embedding"), b("deaf")
    own = pool.submit(ask, who, "POST", "/rag/index", again)
    holds.reached("embedding")
    deleting = pool.submit(ask, who, "DELETE", f"/documents/{user['document']}")
    until(lambda: in_use.is_stopped(user["document"]))
    time.sleep(0.3)
    embedded = b("seen", "embedding")
    b.ask("new", who, "POST", "/rag/index", again)
    late = b("result", "new")[1]
    check("while A waits for its own work, B does not begin any, by the lock alone", not deleting.done() and late["success"] is False and b("seen", "embedding") == embedded, late)
    b("hears"), holds.go("embedding")
    own.result(60)
    check("... and the document is deleted", deleting.result(60)["success"] and everywhere(db, user["mark"] + "DOC") == [])

    print("\n== B uploads while A deletes ==")
    who, user = person()
    text = "MARKSAME,b\n1,2\n"
    ask_up = lambda name: one.upload(who, text, name)
    url = ask_up("first.csv")
    b("hold", "file in place")
    b.ask("up", who, "POST", "/upload", None, ["second.csv", text])
    b("reached", "file in place")
    deleting = pool.submit(ask, who, "DELETE", f"/datasets/{one.id_of(who, 'first.csv')}")
    time.sleep(0.5)
    waited = not deleting.done()
    b("go", "file in place")
    done, up = deleting.result(60), b("result", "up")
    check("the same bytes under another name: the file B put in place is not taken away", waited and done["success"] and up[0] == 200 and local_store.load(url, who.user_id) == text.encode(), (waited, done, up))
    ask(who, "DELETE", f"/datasets/{one.id_of(who, 'second.csv')}")
    check("... and goes with the last dataset that uses it", everywhere(db, "MARKSAME") == [], everywhere(db, "MARKSAME"))
    b("hold", "file in place")
    b.ask("up", who, "POST", "/upload", None, ["third.csv", "MARKTHIRD,b\n1,2\n"])
    b("reached", "file in place")
    deleting = pool.submit(ask, who, "POST", "/me/delete", {"confirm": "DELETE"})
    time.sleep(0.5)
    waited = not deleting.done()
    b("go", "file in place")
    done = deleting.result(60)
    b("result", "up")
    check("an upload while the account is deleted leaves nothing", waited and done["finished"] and everywhere(db, "MARKTHIRD") == everywhere(db, user["mark"]) == [] and not os.path.exists(folder(who)), (waited, done))

    print("\n== the connection of B is cut ==")
    who, user = person()
    b.ask("sum", who, "POST", "/analyze", {"fileUrl": rows_url(rows, user), "filename": f"{user['mark']} sales.csv", "query": "what is the sum of amount?"})
    b("result", "sum")
    had = b("in memory", user["mark"])
    b("hold", "asked the model")
    b.ask("late", who, "POST", "/rag/query", query(user))
    b("reached", "asked the model")
    check("(it was cut)", cut("B") >= 1)
    check("B empties its memory, because it may have missed a signal", had and until(lambda: b("in memory", user["mark"]) == []), (had, b("in memory", user["mark"])))
    check("... and connects again by itself", until(lambda: b("connected")))
    deleting = pool.submit(ask, who, "DELETE", f"/documents/{user['keep']}")
    account = pool.submit(ask, who, "POST", "/me/delete", {"confirm": "DELETE"})
    time.sleep(1)
    check("its running work has its lock again: A waits", not account.done())
    b("go", "asked the model")
    b("result", "late")
    b_ended = time.monotonic()
    done = account.result(60)
    check("... and then deletes everything, without waiting for the deletion of a document that waits for it", done.get("finished") and time.monotonic() - b_ended < 10 and everywhere(db, user["mark"]) == [],
          (done, time.monotonic() - b_ended, everywhere(db, user["mark"])))

    who, user = person()
    b("hold", "file in place"), b("hold", "embedding")
    b.ask("index", who, "POST", "/rag/index", {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True})
    b("reached", "embedding")
    b("block")
    cut("B")
    until(lambda: not b("connected"))
    b.ask("new", who, "GET", "/datasets")
    check("without its connection B starts nothing new, and says why", b("result", "new") == [503, {"detail": database.UNAVAILABLE}], b("result", "new"))
    done = ask(who, "POST", "/me/delete", {"confirm": "DELETE"})
    check("A does not wait for a lock that is gone", done["success"] and not rows("SELECT 1 FROM users WHERE id = %s", who.user_id), done)
    b("unblock")
    b("go", "embedding"), b("go", "file in place")
    late = b("result", "index")
    check("the work B had begun writes nothing any more", not late[1].get("success") and until(lambda: not os.path.exists(folder(who)), 20) and everywhere(db, user["mark"]) == [], (late, everywhere(db, user["mark"])))
    check("(no note is left)", until(lambda: rows("SELECT path FROM erasures") == [], 30), rows("SELECT path FROM erasures"))

    print("\n== the connection of A is cut while it waits ==")
    who, user = person()
    b("hold", "asked the model"), holds.hold("deleting rows")
    deleting = pool.submit(ask, who, "DELETE", f"/documents/{user['document']}")
    holds.reached("deleting rows")
    b.ask("no", who, "POST", "/rag/index", {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True})
    refused = b("result", "no")[1]
    cut("A")
    holds.go("deleting rows")
    done = deleting.result(60)
    b("go", "asked the model")
    check("while A was at it, B could not begin", refused["success"] is False, refused)
    check("A has lost its locks, so it deletes nothing and says so", done.get("success") is False and done["error"] == database.UNAVAILABLE and rows("SELECT 1 FROM documents WHERE id = %s", user["document"]), done)

    def works_again():
        b.ask("yes", who, "POST", "/rag/index", {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True})
        return b("result", "yes")[1]["success"]
    check("... and B may work on the document again", until(works_again))
    check("the second try deletes it", ask(who, "DELETE", f"/documents/{user['document']}")["success"] and everywhere(db, user["mark"] + "DOC") == [])

    print("\n== a deletion that did not take place ==")
    who, user = person()
    keep_wait, erase.WAIT_S = erase.WAIT_S, 1
    b("hold", "embedding")
    again = {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True}
    b.ask("long", who, "POST", "/rag/index", again)
    b("reached", "embedding")
    done = ask(who, "DELETE", f"/documents/{user['document']}")
    erase.WAIT_S = keep_wait
    b("go", "embedding")
    long = b("result", "long")[1]
    check("B takes too long: A says to try again, and the document stays", done.get("success") is False and "Try again" in done["error"] and rows("SELECT 1 FROM documents WHERE id = %s", user["document"]), done)
    check("... and B finishes its work", long["success"], long)

    print("\n== a process is killed ==")
    b("hold", "embedding")
    b.ask("never", who, "POST", "/rag/index", again)
    b("reached", "embedding")
    deleting = pool.submit(ask, who, "DELETE", f"/documents/{user['document']}")
    time.sleep(0.5)
    waited, killed = not deleting.done(), time.monotonic()
    b.kill()
    done = deleting.result(60)
    took = time.monotonic() - killed
    check(f"B, while it indexes: A goes on at once ({took:.1f} s), and nothing of the document is left", waited and done["success"] and took < 5 and everywhere(db, user["mark"] + "DOC") == [], (waited, done, took))
    b = spare.result()
    who, user = person()
    b("hold", "deleting rows")
    b.ask("half", who, "DELETE", f"/documents/{user['document']}")
    b("reached", "deleting rows")
    again = {"fileUrl": rows_url(rows, user, "plan.txt"), "filename": f"{user['mark']} plan.txt", "again": True}
    stopped = ask(who, "POST", "/rag/index", again)
    heard = until(lambda: in_use.is_stopped(user["document"]))
    b.kill()
    check("B, just before it deletes: until then A does not work on the document, afterwards it does", not stopped["success"] and heard and ask(who, "POST", "/rag/index", again)["success"], (stopped, heard))

    print("\n== one finisher ==")
    b = B()
    who, user = person()
    root.execute("UPDATE users SET erasing = true WHERE id = %s", (who.user_id,))
    holds.hold("removing a folder")
    before = holds.seen.get("removing a folder", 0)
    mine = pool.submit(erase.resume)
    holds.reached("removing a folder")
    check("B skips what A is finishing, and says that something is left", b("resume") is False and b("seen", "removing a folder") == 0)
    holds.go("removing a folder")
    check("A finishes it", mine.result(60) is True and holds.seen["removing a folder"] - before == 1 and everywhere(db, user["mark"]) == [] and b("resume") is True)
    who, user = person()
    root.execute("UPDATE users SET erasing = true WHERE id = %s", (who.user_id,))
    b("hold", "removing a folder")
    b.ask("x", who, "GET", "/me")
    b.p.stdin.write(json.dumps(["resume"]) + "\n"), b.p.stdin.flush()
    until(lambda: rows("SELECT 1 FROM erasures"))
    time.sleep(0.5)
    skipped = erase.resume()
    b.kill()
    check("B is killed while it finishes one: A skipped it, and then finishes it", skipped is False and until(erase.resume) and everywhere(db, user["mark"]) == [] and not os.path.exists(folder(who)), (skipped, everywhere(db, user["mark"])))
    check("no note is left, and the audit chain verifies", rows("SELECT path FROM erasures") == [] and one.chain_holds())
    root.close(), app_role.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


def rows_url(rows, user, ending="sales.csv") -> str:
    """The address of the file with this name."""
    return "local://" + rows("SELECT file_sha256 FROM datasets WHERE user_id = %s AND name = %s", user["who"][0], f"{user['mark']} {ending}")[0][0][:32]


if __name__ == "__main__":
    b_main() if sys.argv[1:] == ["B"] else main()
