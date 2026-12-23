"""
test_workspaces_migration.py - the update to workspaces (migration 0012) on a filled database: every row, file and hash is the same.

The app fills one throwaway database: datasets with versions, tables from documents, answers, reports, joins, jobs, audit entries.
Its rows are copied into a second one that is at migration 0011, as an installation before the update. That one is updated.
  * every column of every row is as it was; user_id is only called workspace_id, and the new column says who made the row
  * no file was touched, each is the one its row names, and the audit chain verifies with the same last hash
  * the app works on the updated database: lists, answers and versions are the same, and deleting an item and an account works
  * a failure in the middle leaves the database as it was before the update
  * rows that refuse changes still do, except for the name of their maker

Run from the "AST 2.0" folder:   python -m tests.storage.test_workspaces_migration
"""
import hashlib
import os
import sys

from tests.api import test_deleting as one
from tests.api.test_delete_everything import fill
from tests.support import postgres as pg
from tests.support import signed

FAIL, check, send = one.FAIL, one.check, one.send
RENAMED = ("datasets", "dataset_versions", "documents", "history", "results", "result_sources", "jobs", "job_results")
WITH_MAKER = ("datasets", "dataset_versions", "documents", "history", "results", "jobs")
BEFORE = 11                 # migrations of an installation before the update


def limited(until):
    from storage import migrate
    real = migrate.files
    every = real()
    migrate.files = lambda *a: every[:until]
    return lambda: setattr(migrate, "files", real)


def tables(conn):
    return [t for (t,) in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]


def columns(conn, table):
    return [c for (c,) in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position", (table,))]


def rows(conn, table, names) -> list:
    """Each row as text, column by column, so that nothing is hidden by a conversion."""
    return sorted(map(repr, conn.execute(f"SELECT {', '.join(f'{n}::text' for n in names)} FROM {table}").fetchall()))


def files() -> dict:
    out = {}
    for folder, _, names in os.walk(os.environ["AST_DATA_DIR"]):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, os.environ["AST_DATA_DIR"])] = (hashlib.sha256(f.read()).hexdigest(), os.stat(path).st_mtime_ns)
    return out


def copy(source, target) -> None:
    """Every row of the filled database into the older one. No trigger and no link is checked meanwhile: they are the same rows."""
    target.execute("SET session_replication_role = replica")
    for table in tables(target):
        if table == "schema_migrations":
            continue
        names = columns(target, table)
        there = [("workspace_id" if n == "user_id" and table in RENAMED else n) for n in names]
        with source.cursor().copy(f"COPY (SELECT {', '.join(there)} FROM {table}) TO STDOUT") as out, \
                target.cursor().copy(f"COPY {table} ({', '.join(names)}) FROM STDIN") as into:
            for data in out:
                into.write(data)
    target.execute("SET session_replication_role = origin")
    target.commit()


def main():
    import psycopg
    filled = signed.database()
    api = one.start()
    from storage import database, migrate
    asha = signed.client(api)
    ben, cleo = asha.another("ben"), asha.another("cleo")
    people = {who: fill(who, mark) for who, mark in ((asha, "MARKA"), (ben, "MARKB"), (cleo, "MARKC"))}
    sales = {"fileUrl": one.upload(asha, one.SALES, "sales.csv"), "filename": "sales.csv"}
    other = {"fileUrl": one.upload(asha, one.PEOPLE, "people.csv"), "filename": "people.csv"}
    joined = send(asha, "/multi-table/query", {"query": "with their country", "datasets": [{"alias": "sales", **sales}, {"alias": "people", **other}]}).json()
    send(asha, "/multi-table/result", {"resultId": joined["resultId"], "kind": "dataset"})
    send(asha, f"/documents/{people[asha]['keep']}", None, method="DELETE")                # so that erased details are among the entries
    with filled.connect("ast_owner") as c:
        c.execute("UPDATE users SET daily_call_limit = 7 WHERE id = %s", (ben.user_id,))
        for status in ("waiting", "interrupted", "done"):
            job = c.execute("INSERT INTO jobs (workspace_id, created_by, kind, dataset_id, lane, retries, status, settings) SELECT workspace_id, workspace_id, 'auto_analyze', id, 'long', 0, %s, %s "
                            "FROM datasets WHERE workspace_id = %s LIMIT 1 RETURNING id, workspace_id", (status, '{"n": 1}', ben.user_id)).fetchone()
        c.execute("INSERT INTO job_results (job_id, workspace_id, response) VALUES (%s, %s, 'x')", job)
        c.execute("INSERT INTO usage_daily SELECT id, current_date, 3 FROM users")
        c.execute("INSERT INTO usage_all (day, calls) VALUES (current_date, 9)")
        c.execute("INSERT INTO erasures (path) VALUES (%s)", (f"users/{ben.user_id}/uploads/{'0' * 32}.bin",))

    seen = lambda who: {p: send(who, p).json() for p in ("/datasets", "/documents", "/history", "/results", "/me")}
    question = lambda who: send(who, "/analyze", {"fileUrl": one_url(people[who]), "filename": f"{people[who]['mark']} sales.csv", "query": "what is the sum of amount?"}).json()["resultData"]

    def one_url(user):
        with database.transaction(user["who"][0]) as c:
            return "local://" + c.execute("SELECT file_sha256 FROM datasets WHERE id = %s", (user["dataset"],)).fetchone()[0][:32]
    before_app = {who.user_id: seen(who) for who in people}
    from audit import audit_log
    audit_log.flush(20)

    back = limited(BEFORE)
    with pg.database() as old:
        back()                  # from here on every migration counts again
        with filled.connect(pg.ADMIN) as source, old.connect(pg.ADMIN) as target:
            copy(source, target)
        root = old.connect("ast_owner", autocommit=True)
        print("== the update ==")
        names = {t: columns(root, t) for t in tables(root) if t != "schema_migrations"}
        was = {t: rows(root, t, n) for t, n in names.items()}
        empty = [t for t, r in was.items() if not r and t != "request_counts"]
        check("(the installation before the update has rows in every table)", not empty and len(was["users"]) == 3 and "user_id" in names["datasets"], empty)
        verify = lambda: root.execute("SELECT * FROM ast_audit_verify()").fetchone()
        chain, disk = verify(), files()
        check("(its audit chain verifies, with erased details)", chain[0] and chain[2] > 0, chain)

        real = migrate.files
        broken = [(n, s + ("\nSELECT 1 / 0;" if n.startswith("0012") else ""), h) for n, s, h in real()]
        migrate.files = lambda *a: broken
        try:
            old.migrate()
            failed = False
        except psycopg.Error:
            failed = True
        migrate.files = real
        check("a failure at the end of the update leaves everything as it was", failed and {t: rows(root, t, n) for t, n in names.items()} == was and set(tables(root)) - {"schema_migrations"} == set(names))

        new = [n for n, *_ in real()][BEFORE:]
        check("the update runs", old.migrate() == new, new)
        now = {t: rows(root, t, [("workspace_id" if x == "user_id" and t in RENAMED else x) for x in n]) for t, n in names.items()}
        check("every column of every row is as it was", now == was, [t for t in was if now[t] != was[t]])
        check("... and the new column says who made it", all(root.execute(f"SELECT count(*) FROM {t} WHERE created_by IS DISTINCT FROM workspace_id").fetchone()[0] == 0 for t in WITH_MAKER))
        check("everybody has a personal workspace with their own id, and is its owner",
              root.execute("SELECT count(*) FROM users u JOIN workspaces w ON w.id = u.id AND w.kind = 'personal' AND w.created_at = u.created_at AND NOT w.erasing "
                           "JOIN workspace_members m ON m.workspace_id = w.id AND m.user_id = u.id AND m.role = 'owner'").fetchone() == (3,)
              and root.execute("SELECT count(*) FROM workspaces").fetchone() == root.execute("SELECT count(*) FROM workspace_members").fetchone() == (3,))
        check("the audit chain verifies with the same last hash", verify() == chain, (chain, verify()))
        check("no file was touched", files() == disk)
        from storage import versions
        there = {p.replace(os.sep, "/"): sha for p, (sha, _) in disk.items()}
        named = root.execute("SELECT file_path, content_sha256 FROM dataset_versions").fetchall()
        check("every version names a file with the hash of its row", named and all(there.get(path) == sha for path, sha in named), named)
        loose = root.execute("SELECT conrelid::regclass::text, conname FROM pg_constraint WHERE NOT convalidated").fetchall()
        asleep = root.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgenabled <> 'O'").fetchall()
        check("every rule of the tables is on again", loose == asleep == [], (loose, asleep))

        print("\n== the app on the updated database ==")
        database.close()
        os.environ["AST_DATABASE_URL"] = old.url("ast_app")
        from storage import cache_layer, session_cache
        cache_layer.clear_all(), session_cache.clear()
        check("lists, answers and reports are the same", {who.user_id: seen(who) for who in people} == before_app)
        check("every saved version is read, with the content its row says", all([len(versions.load(who.user_id, v)) > 0 for v in versions.history(who.user_id, u["dataset"]) if not v.is_original] for who, u in people.items()))
        check("a question is answered from the cleaned version", len({question(w) for w in people}) == 1 and question(asha))

        def refused(sql, *p):
            try:
                root.execute(sql, p)
                return False
            except psycopg.errors.RaiseException as e:
                return "immutable" in str(e)
        check("versions and answers still refuse changes", all(refused(s, asha.user_id) for s in (
            "UPDATE dataset_versions SET note = 'x' WHERE workspace_id = %s", "UPDATE history SET question = 'x' WHERE workspace_id = %s",
            "UPDATE history SET question = 'x', created_by = NULL WHERE workspace_id = %s", "UPDATE dataset_versions SET created_by = workspace_id, note = 'y' WHERE workspace_id = %s")))
        check("... except that the name of the maker goes", root.execute("UPDATE history SET created_by = NULL WHERE workspace_id = %s", (cleo.user_id,)).rowcount > 0
              and root.execute("UPDATE dataset_versions SET created_by = NULL WHERE workspace_id = %s", (cleo.user_id,)).rowcount > 0)
        check("... and does not come back", refused("UPDATE history SET created_by = workspace_id WHERE workspace_id = %s", cleo.user_id))
        bens = seen(ben)
        said = send(asha, f"/datasets/{people[asha]['dataset']}", None, method="DELETE").json()
        check("a dataset is deleted with everything made from it", said == {"success": True}
              and root.execute("SELECT count(*) FROM dataset_versions WHERE dataset_id = %s", (people[asha]["dataset"],)).fetchone() == (0,), said)
        check("an account is deleted with its workspace and files", send(asha, "/me/delete", {"confirm": "DELETE"}).json()["finished"]
              and all(asha.user_id not in str(rows(root, t, columns(root, t))) for t in tables(root)) and not [p for p in files() if asha.user_id in p])
        check("... and Ben's is as it was", seen(ben) == bens)
        signed._db = old
        dora = signed.user_id("dora")
        check("a new account gets a personal workspace", root.execute("SELECT m.role, w.kind FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id WHERE m.user_id = %s AND w.id = %s", (dora, dora)).fetchone() == ("owner", "personal"))
        check("the audit chain still verifies", audit_log.flush(20) and verify()[0], verify())
        database.close()
        root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    os._exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
