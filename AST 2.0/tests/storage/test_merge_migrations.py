"""
test_merge_migrations.py - the migrations of two branches that were built at the same time come together: 0020 to 0023 (outside AI programs) and 0030 and later (metrics).

  * a new database gets all of them in order
  * a database at 0023 that holds saved results of every kind an outside program can make or read gets the rest: every row is the same afterwards
  * both end with the same tables, columns, rules, functions, triggers and rights
  * a database that has regular tables already gets their files put together by the last migration
  * every kind of saved result can still be saved, and the app reads the old ones

Run from the "AST 2.0" folder:   python -m tests.storage.test_merge_migrations
"""
import contextlib
import io
import json
import os

from tests.support import postgres as pg
from tests.support import signed, signing
from tests.storage.test_workspaces_migration import columns, copy, limited, rows, tables

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
AT = 23
SALES = b"region,amount\n" + b"".join(b"%s,%d\n" % (r, i) for i in range(1, 31) for r in (b"North", b"South"))
LANDS = b"region,land\nNorth,Norway\nSouth,Spain\n"


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def shape(conn) -> dict:
    """Everything a migration can make, without the numbers the database gives by itself."""
    q = lambda sql: sorted(map(str, conn.execute(sql).fetchall()))
    return {
        "columns": q("SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_schema = 'public'"),
        "constraints": q("SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), convalidated FROM pg_constraint WHERE connamespace = 'public'::regnamespace"),
        "indexes": q("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'"),
        "functions": q("SELECT p.oid::regprocedure::text, prosecdef, md5(prosrc), proconfig, (SELECT array_agg(a::text ORDER BY a::text) FROM unnest(proacl) a) FROM pg_proc p WHERE pronamespace = 'public'::regnamespace"),
        "triggers": q("SELECT pg_get_triggerdef(oid), tgenabled FROM pg_trigger WHERE NOT tgisinternal"),
        "policies": q("SELECT tablename, policyname, cmd, roles::text, qual, with_check FROM pg_policies"),
        "rights": q("SELECT relname, relrowsecurity, relforcerowsecurity, (SELECT array_agg(a::text ORDER BY a::text) FROM unnest(relacl) a) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'v')"),
        "column rights": q("SELECT attrelid::regclass::text, attname, attacl::text FROM pg_attribute WHERE attacl IS NOT NULL AND attrelid IN (SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace)"),
    }


def main():
    from storage import migrate
    every = [n for n, *_ in migrate.files()]
    back = limited(AT)
    numbers = [n[:4] for n in every]
    check("the files are 0001 to 0023, then 0030 and later without a gap", numbers[:AT] == [f"{i:04d}" for i in range(1, AT + 1)] and numbers[AT:] == [f"{i:04d}" for i in range(30, 30 + len(every) - AT)], numbers)
    back()

    with pg.database(migrated=False) as new:
        check("a new database gets all of them", new.migrate() == every)
        with new.connect("ast_owner") as c:
            wanted = shape(c)

    filled = signed.database()
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from fastapi.testclient import TestClient
    from llm import llm_provider
    from storage import database, saved
    llm_provider._call_groq, llm_provider.fallback_configured = lambda *a, **k: "", lambda: False
    asha, plain = signed.client(api, "asha"), TestClient(api.app)

    def send(path, body=None, method="POST", data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return asha.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def outside(token, path, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return plain.post("/outside/" + path, content=json.dumps(body), headers={"authorization": f"Bearer {token}", "content-type": "application/json"}).json()
    send("/privacy", {"level": "standard", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    send("/privacy/outside", {"outside": "figures_and_text"})
    files = {}
    for name, data in (("sales.csv", SALES), ("lands.csv", LANDS)):
        files[name] = {"fileUrl": send("/upload", data=data, headers={"x-filename": name})["url"], "filename": name}
        send("/profile", files[name])
    sales = next(d["id"] for d in send("/datasets", method="GET")["datasets"] if d["name"] == "sales.csv")
    token = send("/outside-tokens", {"name": "Desk Helper", "rights": ["read", "compute", "documents"], "days": 30})["token"]
    send("/analyze", {**files["sales.csv"], "query": "what is the sum of amount?"})
    mine = outside(token, "calculate", dataset_id=sales, plan={"select": [{"column": "region"}, {"agg": "sum", "column": "amount", "as": "total"}], "group_by": ["region"]})
    space = asha.user_id
    source = saved.Source(sales, None)
    import uuid
    for kind, body in ((saved.REPORT, {"success": True, "narrative": "All fine", "charts": []}), (saved.JOIN, {"success": True, "resultType": "table", "resultData": [{"region": "North", "land": "Norway"}], "totalRowCount": 1})):
        saved.save_result(space, uuid.uuid4(), kind, f"Of kind {kind}", json.dumps(body), [source])
    root = filled.connect("ast_owner", autocommit=True)
    kinds = {k for (k,) in root.execute("SELECT DISTINCT kind FROM results")}
    check("(results of every kind of 0023 are there, one with its access token)", mine["success"] and kinds == {saved.REPORT, saved.JOIN, saved.OUTSIDE} and root.execute("SELECT count(*) FROM results WHERE outside_token IS NOT NULL").fetchone() == (1,), (mine, kinds))
    from audit import audit_log
    audit_log.flush(20)
    listed = lambda: (send("/history", method="GET"), send("/results", method="GET"), send("/datasets", method="GET"), send("/outside-tokens", method="GET"))
    ids = [str(i) for (i,) in root.execute("SELECT id FROM results ORDER BY id")]
    opened = lambda: [send(f"/results/{i}", method="GET") for i in ids]
    before = listed(), opened()
    without_dates = lambda x: [{k: v for k, v in i.items() if "used" not in k.lower()} for i in x[0][3]["items"]]
    root.close()

    back = limited(AT)
    with pg.database() as old:
        back()
        with filled.connect(pg.ADMIN) as source_db, old.connect(pg.ADMIN) as target:
            copy(source_db, target)
        with old.connect("ast_owner", autocommit=True) as c:
            check("(it is at 0023)", [n for (n,) in c.execute("SELECT name FROM schema_migrations ORDER BY 1")] == every[:AT])
            names = {t: columns(c, t) for t in tables(c) if t != "schema_migrations"}
            was = {t: rows(c, t, n) for t, n in names.items()}
            chain = c.execute("SELECT * FROM ast_audit_verify()").fetchone()
            check("a database at 0023 gets the rest", old.migrate() == every[AT:], every[AT:])
            check("every row of every table is as it was", {t: rows(c, t, n) for t, n in names.items()} == was)
            check("... the kinds too, and the audit chain", {k for (k,) in c.execute("SELECT DISTINCT kind FROM results")} == kinds and c.execute("SELECT * FROM ast_audit_verify()").fetchone() == chain and chain[0])
            got = shape(c)
            check("it has the same tables, rules, functions and rights as a new one", got == wanted, {k: sorted(set(got[k]) ^ set(wanted[k]))[:4] for k in wanted if got[k] != wanted[k]})
            for kind in (saved.REPORT, saved.JOIN, saved.OUTSIDE, saved.EXPLANATION, saved.INVESTIGATION):
                c.execute("INSERT INTO results (workspace_id, created_by, kind, title, response) VALUES (%s, %s, %s, 'x', '{}')", (str(space), str(space), kind))
            check("every kind can be saved", True)
            c.execute("DELETE FROM results WHERE title = 'x'")
        check("a second run has nothing to do", old.migrate() == [])
        database.close()
        os.environ["AST_DATABASE_URL"] = old.url("ast_app")
        from storage import cache_layer, session_cache
        cache_layer.clear_all(), session_cache.clear()
        after = listed(), opened()
        check("the app shows the same lists and opens the same results", after[0][:3] == before[0][:3] and after[1] == before[1] and without_dates(after) == without_dates(before))
        again = outside(token, "get-answer", type="result", id=mine["page"].rsplit("/", 1)[1])
        check("the access token still works, and a new calculation is saved", again["success"] and outside(token, "calculate", dataset_id=sales, plan={"select": [{"agg": "count", "as": "n"}]})["rows"] == [[60]], again)
        database.close()
    print("\n== a database that has regular tables already, at the migration before the last one ==")
    back = limited(len(every) - 1)
    with pg.database() as old:
        back()
        with filled.connect(pg.ADMIN) as source_db, old.connect(pg.ADMIN) as target:
            copy(source_db, target)
        with old.connect("ast_owner", autocommit=True) as c:
            ids = dict(c.execute("SELECT name, id FROM datasets").fetchall())
            feed = c.execute("INSERT INTO feeds (workspace_id, name, date_column) VALUES (%s, 'Orders', 'day') RETURNING id", (str(space),)).fetchone()[0]
            for name, state in (("sales.csv", "replaced"), ("lands.csv", "current")):
                c.execute("INSERT INTO feed_files (feed_id, dataset_id, workspace_id, state, complete_to, reasons) VALUES (%s, %s, %s, %s, '2026-11-29', '[]')", (feed, ids[name], str(space), state))
            c.execute("INSERT INTO dataset_column_rules (dataset_id, name, private) VALUES (%s, 'amount', true)", (ids["sales.csv"],))
            old.migrate()
            got = c.execute("SELECT count(*), count(DISTINCT family), bool_and(in_table), count(DISTINCT known_private), min(cardinality(known_private)) FROM datasets").fetchone()
            check("its files belong together, and a private column of one counts for both", got == (2, 1, True, 1, 1), got)
            check("... and typed questions are not given any more", c.execute("SELECT own_words FROM workspaces WHERE id = %s", (str(space),)).fetchone() == (True,))
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
