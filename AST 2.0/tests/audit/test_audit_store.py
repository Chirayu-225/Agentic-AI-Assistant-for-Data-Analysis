"""
test_audit_store.py - the audit entries in Postgres: the chain, what can be erased, who may do what, and failing writes.

On a throwaway PostgreSQL. Run from the "AST 2.0" folder:   python -m tests.audit.test_audit_store
"""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import uuid

from tests.support import postgres as pg

FAIL = []
OLD = os.environ["AUDIT_LOG_PATH"]
PROCESSES, EACH = 5, 40
WRITER = """
import sys, tests
from audit import audit_log
print('ready', flush=True); sys.stdin.readline()
for i in range(int(sys.argv[2])):
    audit_log.record('sandbox_run', kind='sql', code_len=i, filename=f'{sys.argv[1]}.csv')
assert audit_log.flush(60)
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def refused(fn):
    import psycopg
    try:
        fn()
    except psycopg.Error as e:
        return type(e).__name__
    return None


def old_log():
    """A log file whose chain is broken at line 4, as several processes writing at once left the real one. Returns its SHA-256."""
    from audit import audit_log
    os.environ.pop("AST_DATABASE_URL", None)
    for i in range(6):
        audit_log.record("old", i=i)
    audit_log.reset_for_tests()
    lines = open(OLD, encoding="utf-8").read().splitlines()
    del lines[3]
    with open(OLD, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return hashlib.sha256(open(OLD, "rb").read()).hexdigest()


def main():
    pg.skip_without_postgres()
    from audit import audit_log, audit_store, verify
    from storage import database
    sha = old_log()
    with pg.database() as db:
        os.environ["AST_DATABASE_URL"] = db.url("ast_app")
        owner = db.connect("ast_owner", autocommit=True)
        one = lambda sql, *p: owner.execute(sql, p).fetchone()

        print(f"== {PROCESSES} processes write {EACH} entries each, all starting on an empty table ==")
        writers = [subprocess.Popen([sys.executable, "-c", WRITER, f"p{n}", str(EACH)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for n in range(PROCESSES)]
        for w in writers:
            w.stdout.readline()
        for w in writers:
            w.stdin.write("go\n"), w.stdin.flush()
        ended = [(w.communicate(timeout=120), w.returncode) for w in writers]
        check("every process wrote all of its entries", all(code == 0 for _, code in ended), ended)
        v = audit_store.verify()
        check("the chain holds and nothing is missing", v["ok"] and v["entries"] == PROCESSES * EACH + 1, v)
        order = [r[0] for r in owner.execute("SELECT detail::json ->> 'filename' FROM audit_entries WHERE seq > 1 ORDER BY seq")]
        check("(the processes really wrote at the same time)", sum(a != b for a, b in zip(order, order[1:])) > PROCESSES * 2, order[:60])
        check("each process's own entries are in its order", all([r[0] for r in owner.execute("SELECT (body::json ->> 'code_len')::int FROM audit_entries WHERE detail::json ->> 'filename' = %s ORDER BY seq", (f"p{n}.csv",))]
                                                                 == list(range(EACH)) for n in range(PROCESSES)))

        print("\n== the first entry ==")
        first = json.loads(one("SELECT body FROM audit_entries WHERE seq = 1")[0])
        check("it records the old file's SHA-256 and where its chain was already broken", first["event"] == "chain_started" and first["old_files"] == [
            {"name": "audit.jsonl", "bytes": os.path.getsize(OLD), "sha256": sha, "chain_intact": False, "chain_broken_at_line": 4}], first)
        check("there is only one, although five processes began at once", one("SELECT count(*) FROM audit_entries WHERE body::json ->> 'event' = 'chain_started'")[0] == 1)
        check("the old file was not touched", hashlib.sha256(open(OLD, "rb").read()).hexdigest() == sha)
        with database.transaction() as c:
            check("a second beginning is refused", c.execute("SELECT ast_audit_start(%s)", (json.dumps({"ts": 1, "event": "x"}),)).fetchone()[0] is None)

        print("\n== what goes where ==")
        from storage.space import personal
        person = personal(uuid.uuid4())                       # a real user and dataset: an entry about deleted ones is kept without its detail
        with database.transaction(person) as c:
            actor = str(c.execute("INSERT INTO users (id, email) VALUES (%s, 'p@example.com') RETURNING audit_actor", (person,)).fetchone()[0])
            ds = str(c.execute("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source) VALUES (%s, 'x', %s, 1, 'upload') RETURNING id", (person, "a" * 64)).fetchone()[0])
        audit_log.record("sandbox_blocked", request_id="r1", method="POST", path="/analyze", status=200, counts={"EMAIL": 2}, actor=actor, dataset_id=ds, ip="abc",
                         filename="Salaries of Ann.csv", error="Security block: Ann", code_preview="import os # Ann", source='document "Ann.pdf"', something_new="Ann")
        audit_log.flush()
        body, detail, salt, dsha, at, col_actor, col_ds, = one("SELECT body, detail, detail_salt, detail_sha256, created_at, actor, dataset_id FROM audit_entries ORDER BY seq DESC LIMIT 1")
        check("the body: what happened, by whom, on what", {k: json.loads(body).get(k) for k in ("event", "request_id", "method", "path", "status", "counts", "actor", "dataset_id")}
              == {"event": "sandbox_blocked", "request_id": "r1", "method": "POST", "path": "/analyze", "status": 200, "counts": {"EMAIL": 2}, "actor": actor, "dataset_id": ds} and (str(col_actor), str(col_ds)) == (actor, ds), body)
        check("names, errors, code, the address and anything unknown: in the detail only", "Ann" not in body and "abc" not in body
              and set(json.loads(detail)) == {"filename", "error", "code_preview", "source", "something_new", "ip"}, (body, detail))
        check("the hash of the detail is salted", dsha == hashlib.sha256(bytes(salt) + detail.encode()).hexdigest() and len(salt) == 32 and dsha != hashlib.sha256(detail.encode()).hexdigest())
        def by_id():
            with database.transaction() as c:
                c.execute("SELECT ast_audit_write(%s, NULL)", (json.dumps({"ts": 1, "event": "x", "actor": str(person)}),))
        check("an entry with a user's id instead of the random audit name is refused", refused(by_id) == "RaiseException")
        audit_log.record("odd", filename="a\x00b\ud800.csv", big="x" * 100_000)
        check("text the database cannot hold is cleaned, not lost", audit_log.flush() and "ab" in one("SELECT detail FROM audit_entries ORDER BY seq DESC LIMIT 1")[0])

        print("\n== erasing ==")
        n = one("SELECT count(*) FROM audit_entries")[0]
        owner.execute("UPDATE audit_entries SET detail = NULL, detail_salt = NULL WHERE seq % 2 = 0")
        v = audit_store.verify()
        check("half of the details are gone and the chain still holds", v["ok"] and v["entries"] == n and v["erased"] == n // 2, v)
        for label, sql in {"replacing a detail": "UPDATE audit_entries SET detail = 'x' WHERE seq = 3", "erasing the detail but not the salt": "UPDATE audit_entries SET detail = NULL WHERE seq = 3",
                           "putting a detail back": "UPDATE audit_entries SET detail = 'x', detail_salt = 'x' WHERE seq = 2", "changing the body along with it": "UPDATE audit_entries SET body = '{}', detail = NULL, detail_salt = NULL WHERE seq = 3",
                           "changing the user": "UPDATE audit_entries SET actor = NULL, detail = NULL, detail_salt = NULL WHERE seq = (SELECT max(seq) FROM audit_entries WHERE actor IS NOT NULL)",
                           "changing the detail's hash": "UPDATE audit_entries SET detail_sha256 = 'x', detail = NULL, detail_salt = NULL WHERE seq = 3",
                           "deleting an entry": "DELETE FROM audit_entries WHERE seq = 3", "emptying the table": "TRUNCATE audit_entries"}.items():
            check(f"even the owner is refused: {label}", refused(lambda s=sql: owner.execute(s)) == "RaiseException")

        print("\n== the app's own role ==")
        def app(sql):
            with database.transaction() as c:
                c.execute(sql)
        for label, sql in {"reading the table": "SELECT 1 FROM audit_entries", "changing an entry": "UPDATE audit_entries SET detail = NULL, detail_salt = NULL", "deleting one": "DELETE FROM audit_entries",
                           "adding a row by hand": "INSERT INTO audit_entries (seq, created_at, body, prev, hash) VALUES (0, now(), '', '', '')", "emptying the table": "TRUNCATE audit_entries",
                           "adding an entry around the check for the first one": "SELECT ast_audit_append('{}', NULL)", "turning the trigger off": "ALTER TABLE audit_entries DISABLE TRIGGER ALL"}.items():
            check(f"refused: {label}", refused(lambda s=sql: app(s)) == "InsufficientPrivilege", refused(lambda s=sql: app(s)))

        print("\n== tampering is found ==")
        good, lines = verify.report(owner)
        check("the command: intact, and the old file is as it was", good and "intact" in lines[0] and "unchanged" in lines[2] and "broken at line 4" in lines[2], lines)
        last = audit_store.verify()["last_hash"]
        check("... and an earlier last hash is still there", verify.report(owner, last)[0] and not verify.report(owner, "0" * 64)[0])
        for label, sql, at in (("a body", "UPDATE audit_entries SET body = replace(body, 'sql', 'py') WHERE seq = 5", 5), ("a detail", "UPDATE audit_entries SET detail = '{}' WHERE seq = 7", 7),
                               ("the user column", "UPDATE audit_entries SET actor = gen_random_uuid() WHERE seq = 9", 9), ("a removed entry", "DELETE FROM audit_entries WHERE seq = 11", 12),
                               ("two entries swapped", "UPDATE audit_entries SET seq = CASE seq WHEN 13 THEN -14 ELSE -13 END WHERE seq IN (13, 14); UPDATE audit_entries SET seq = -seq WHERE seq < 0", 13)):
            with contextlib.suppress(ZeroDivisionError), owner.transaction():
                owner.execute("ALTER TABLE audit_entries DISABLE TRIGGER USER")
                owner.execute(sql)
                good, lines = verify.report(owner)
                check(f"{label}: broken at entry {at}", not good and f"entry {at}:" in lines[0], lines)
                raise ZeroDivisionError
        check("(and all of that was undone)", verify.report(owner)[0])
        with open(OLD, "a", encoding="utf-8") as f:
            f.write("x\n")
        good, lines = verify.report(owner)
        check("an old file that was changed since is reported", not good and "CHANGED" in lines[2], lines)

        print("\n== a failing write ==")
        audit_log.reset_for_tests()
        before, real, out = audit_store.verify()["entries"], os.environ["AST_DATABASE_URL"], io.StringIO()
        with contextlib.redirect_stdout(out):
            database.close()
            os.environ["AST_DATABASE_URL"] = "postgresql://ast_app@127.0.0.1:1/none"
            t = time.time()
            for i in range(500):
                audit_log.record("while_down", i=i)
            took = time.time() - t
            audit_log.flush(30)
            database.close()
            for i in range(3):
                audit_log.record("while_down")
            audit_log.flush(30)
            database.close()
            os.environ["AST_DATABASE_URL"] = real
        check("the database is down: recording neither raises nor waits", took < 1, took)
        check("... and it is said once, in plain words", out.getvalue().count("[audit_log] WARNING") == 1, out.getvalue())
        audit_log.record("back_again")
        audit_log.flush(30)
        tail = [json.loads(r[0]) for r in owner.execute("SELECT body FROM audit_entries ORDER BY seq DESC LIMIT 2")]
        check("when it is back, an entry says how many are missing, then writing goes on", tail[0]["event"] == "back_again" and tail[1]["event"] == "entries_lost" and tail[1]["missing"] == 503
              and audit_store.verify()["entries"] == before + 2, tail)
        check("... and the chain holds", audit_store.verify()["ok"])

        print("\n== without a database ==")
        database.close()
        del os.environ["AST_DATABASE_URL"], os.environ["AUDIT_LOG_PATH"]
        here = os.getcwd()
        os.chdir(os.environ["AST_TEST_STATE"])
        with contextlib.redirect_stdout(io.StringIO()):
            got = audit_log.record("nowhere")
        check("and without a named file nothing is written: the old log stays as it is", got is None and not os.path.exists("logs"))
        os.chdir(here)
        owner.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
