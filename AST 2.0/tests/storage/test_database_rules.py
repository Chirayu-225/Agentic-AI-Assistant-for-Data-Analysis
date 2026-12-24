"""
test_database_rules.py - the accounts database keeps users apart by itself, whatever the app's code does.

On a throwaway PostgreSQL (tests/support/postgres.py), through the same role the app uses:
  * row rules: no user set, 0 rows; the wrong user, 0 rows; a row for another user is refused
  * rights: exactly the listed ones, no DELETE on user data, no way to become an administrator
  * versions, history and audit entries cannot be changed, not even by the owner of the tables
  * the erase functions act for the current user only, and take everything that belongs to the item with them
The migrations and the role check have their own test, test_database_setup.py.

Run from the "AST 2.0" folder:   python -m tests.storage.test_database_rules
"""
import os
import uuid

from tests.support import postgres as pg

FAIL = []
OWNED = ["datasets", "dataset_versions", "documents", "history", "results", "result_sources", "usage_daily", "jobs", "job_results", "feeds", "feed_files", "metrics", "metric_versions",
         "metric_runs", "metric_values", "kpis", "alert_rules", "alerts", "schedules", "dashboards", "dashboard_tiles", "briefs", "brief_sources", "brief_writers", "memory_entries", "cleaning_states", "cleaning_lists", "cleaning_proposals", "cleaning_decisions", "feed_recipes", "cleaning_work", "cleaning_help"]
SHA = "a" * 64


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def refused(fn):
    """The name of the database error fn() ends in, or None when it went through."""
    import psycopg
    try:
        fn()
    except psycopg.Error as e:
        return type(e).__name__
    return None


def fill(u):
    """One of everything for a user; returns the ids."""
    from storage import database
    i = {k: uuid.uuid4() for k in ("dataset", "version", "version2", "document", "question", "result", "derived", "feed", "metric", "definition", "kpi", "rule", "board", "tile", "brief", "entry")}
    with database.transaction(u) as c:
        c.execute("INSERT INTO datasets (id, workspace_id, name, file_sha256, bytes, source) VALUES (%s,%s,'orders.csv',%s,10,'upload')",
                  (i["dataset"], u, SHA))
        for n, v, parent in ((1, "version", None), (2, "version2", i["version"])):
            c.execute("INSERT INTO dataset_versions (id, dataset_id, workspace_id, version_no, parent_version_id, kind, content_sha256, file_path) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (i[v], i["dataset"], u, n, parent, "cleaning" if parent else "upload", SHA, f"users/{u}/versions/{i[v]}.parquet"))
        c.execute("UPDATE datasets SET current_version_id = %s WHERE id = %s", (i["version2"], i["dataset"]))
        c.execute("INSERT INTO documents (id, workspace_id, name, file_sha256, file_type, status) VALUES (%s,%s,'r.pdf',%s,'.pdf','ready')",
                  (i["document"], u, SHA))
        c.execute("INSERT INTO history (id, workspace_id, kind, dataset_id, version_id, question, response) VALUES (%s,%s,'question',%s,%s,'q','x')",
                  (i["question"], u, i["dataset"], i["version2"]))
        c.execute("INSERT INTO history (workspace_id, kind, document_id, question, response) VALUES (%s,'document_question',%s,'q','x')", (u, i["document"]))
        c.execute("INSERT INTO results (id, workspace_id, kind, response, file_path) VALUES (%s,%s,'join','x',%s)",
                  (i["result"], u, f"users/{u}/results/{i['result']}.parquet"))
        c.execute("INSERT INTO result_sources (result_id, dataset_id, version_id, workspace_id) VALUES (%s,%s,%s,%s)",
                  (i["result"], i["dataset"], i["version2"], u))
        c.execute("INSERT INTO datasets (id, workspace_id, name, file_sha256, bytes, source, origin_result_id) "
                  "VALUES (%s,%s,'join_result.csv',%s,5,'join',%s)", (i["derived"], u, SHA, i["result"]))
        c.execute("INSERT INTO feeds (id, workspace_id, name, date_column) VALUES (%s,%s,'Sales','day')", (i["feed"], u))
        for dataset, state in ((i["dataset"], "replaced"), (i["derived"], "current")):
            c.execute("INSERT INTO feed_files (feed_id, dataset_id, workspace_id, state, complete_to) VALUES (%s,%s,%s,%s,'2026-12-01')", (i["feed"], dataset, u, state))
        c.execute("INSERT INTO metrics (id, workspace_id, feed_id, name) VALUES (%s,%s,%s,'Revenue')", (i["metric"], u, i["feed"]))
        c.execute("INSERT INTO metric_versions (id, metric_id, workspace_id, version_no, definition, columns) VALUES (%s,%s,%s,1,'{}','{}')", (i["definition"], i["metric"], u))
        c.execute("INSERT INTO metric_runs (metric_version_id, dataset_version_id, dataset_id, workspace_id, period, complete_to) VALUES (%s,%s,%s,%s,'week','2026-12-01')", (i["definition"], i["version2"], i["dataset"], u))
        c.execute("INSERT INTO metric_values (metric_version_id, dataset_version_id, workspace_id, period, complete_to, period_start, value, rows_used) VALUES (%s,%s,%s,'week','2026-12-01','2026-11-23',5,2)", (i["definition"], i["version2"], u))
        c.execute("INSERT INTO kpis (id, workspace_id, metric_id, period) VALUES (%s,%s,%s,'week')", (i["kpi"], u, i["metric"]))
        c.execute("INSERT INTO alert_rules (id, workspace_id, feed_id, kpi_id, kind) VALUES (%s,%s,%s,%s,'unusual')", (i["rule"], u, i["feed"], i["kpi"]))
        c.execute("INSERT INTO alerts (workspace_id, rule_id, dataset_id, period_start, facts) VALUES (%s,%s,%s,'2026-11-23','{}')", (u, i["rule"], i["dataset"]))
        c.execute("INSERT INTO schedules (workspace_id, kind, feed_id, at_time, time_zone) VALUES (%s,'fetch',%s,'06:00','UTC')", (u, i["feed"]))
        c.execute("INSERT INTO dashboards (id, workspace_id, name) VALUES (%s,%s,'Monday')", (i["board"], u))
        c.execute("INSERT INTO dashboard_tiles (id, workspace_id, dashboard_id, metric_id, period, position) VALUES (%s,%s,%s,%s,'week',0)", (i["tile"], u, i["board"], i["metric"]))
        c.execute("INSERT INTO dashboard_tiles (workspace_id, dashboard_id, answer_id, position) VALUES (%s,%s,%s,1)", (u, i["board"], i["question"]))
        i["brief"] = c.execute("SELECT ast_add_brief('2026-12-14', '{}', '[]', '{}', json_build_array(json_build_object('feed_id', %s::text, 'dataset_id', %s::text, 'version_id', %s::text, 'complete_to', '2026-12-20')), false)",
                               (str(i["feed"]), str(i["dataset"]), str(i["version2"]))).fetchone()[0]
        c.execute("INSERT INTO brief_writers (brief_id, no, workspace_id) VALUES (%s,1,%s)", (i["brief"], u))
        c.execute("INSERT INTO memory_entries (id, workspace_id, kind, feed_id, content) VALUES (%s,%s,'note',%s,'n')", (i["entry"], u, i["feed"]))
        c.execute("INSERT INTO cleaning_states (workspace_id, dataset_id, version_id, engine, state) VALUES (%s,%s,%s,1,'{}')", (u, i["dataset"], i["version2"]))
        c.execute("INSERT INTO cleaning_lists (version_id, dataset_id, workspace_id, raw_sha256, engine, digest, ops, effects, checked) VALUES (%s,%s,%s,%s,1,%s,'[]','{}','verified')", (i["version2"], i["dataset"], u, SHA, SHA))
        c.execute("INSERT INTO cleaning_proposals (workspace_id, dataset_id, question, rule, column_name, touched, digest, engine) SELECT workspace_id, id, 'q', 'dash', 'a', 1, repeat('a', 64), 1 FROM datasets WHERE created_by = %s LIMIT 1", (u,))
        c.execute("INSERT INTO cleaning_decisions (workspace_id, dataset_id, question, choice, seen, right_of) SELECT workspace_id, id, 'q', 'keep', repeat('a', 64), 'uploader' FROM datasets WHERE created_by = %s LIMIT 1", (u,))
        c.execute("INSERT INTO feed_recipes (feed_id, workspace_id, version_no, engine, answers, expected) SELECT id, workspace_id, 1, 1, '[]', '{}' FROM feeds WHERE created_by = %s LIMIT 1", (u,))
        c.execute("INSERT INTO cleaning_work (workspace_id, dataset_id, about) SELECT workspace_id, id, repeat('a', 64) FROM datasets WHERE created_by = %s LIMIT 1", (u,))
        c.execute("INSERT INTO cleaning_help (workspace_id, layout, dataset_id) SELECT workspace_id, repeat('b', 64), id FROM datasets WHERE created_by = %s LIMIT 1", (u,))
        c.execute("INSERT INTO usage_daily (user_id, day, calls) VALUES (%s, current_date, 3)", (u,))
        c.execute("INSERT INTO jobs (workspace_id, kind, document_id) VALUES (%s, 'index_document', %s)", (u, i["document"]))
        for thing, answer in (("dataset", "'x', NULL"), ("derived", f"NULL, '{i['result']}'")):         # an answer, and a saved report
            job = c.execute("INSERT INTO jobs (workspace_id, kind, lane, retries, dataset_id) VALUES (%s, 'some_work', 'long', 0, %s) RETURNING id", (u, i[thing])).fetchone()[0]
            c.execute(f"INSERT INTO job_results (job_id, workspace_id, response, result_id) VALUES (%s, %s, {answer})", (job, u))
    return i


def counts(u):
    from storage import database
    with database.transaction(u) as c:
        return {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in OWNED}


def row_rules(a, b, mine, theirs, want):
    from storage import database
    from storage.space import personal
    print("== row rules ==")
    check("no user set: 0 rows in every table", set(counts(None).values()) == {0}, counts(None))
    check("a user nobody knows: 0 rows", set(counts(personal(uuid.uuid4())).values()) == {0})
    check("each user sees their own rows, not the sum", counts(a) == want and counts(b) == want, counts(a))
    ids = {"datasets": "dataset", "dataset_versions": "version", "documents": "document", "history": "question", "results": "result"}
    with database.transaction(a) as c:
        seen = {t: c.execute(f"SELECT count(*) FROM {t} WHERE id = %s", (theirs[k],)).fetchone()[0] for t, k in ids.items()}
    check("the wrong user asking for a row by its id: 0 rows", set(seen.values()) == {0}, seen)

    def insert_for(u, owner):
        with database.transaction(u) as c:
            c.execute("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source) VALUES (%s,'planted',%s,1,'upload')", (owner, SHA))
    check("writing a row for another user is refused", refused(lambda: insert_for(a, b)) == "InsufficientPrivilege", refused(lambda: insert_for(a, b)))
    check("... and without any user set too", refused(lambda: insert_for(None, b)) == "InsufficientPrivilege")
    with database.transaction(a) as c:
        n = c.execute("UPDATE datasets SET name = 'taken' WHERE id = %s", (theirs["dataset"],)).rowcount
    check("changing another user's row changes nothing", n == 0, n)
    with database.transaction(a) as c:
        spaces = c.execute("SELECT id, kind FROM workspaces").fetchall(), c.execute("SELECT workspace_id, user_id, role FROM workspace_members").fetchall()
        makers = {t: c.execute(f"SELECT array_agg(DISTINCT created_by) FROM {t}").fetchone()[0] for t in ("datasets", "dataset_versions", "documents", "history", "results", "jobs", "feeds", "feed_files", "metrics", "metric_versions", "kpis", "dashboards", "dashboard_tiles", "memory_entries")}
    check("a user sees the personal workspace only, which has the id of the user", spaces == ([(uuid.UUID(a), "personal")], [(uuid.UUID(a), uuid.UUID(a), "owner")]), spaces)
    check("every row says by itself who made it", all(m == [uuid.UUID(a)] for m in makers.values()), makers)

    def link(dataset):
        with database.transaction(a) as c:
            c.execute("INSERT INTO history (workspace_id, kind, dataset_id, question, response) VALUES (%s,'question',%s,'q','x')", (a, dataset))
    check("a row cannot point at another user's dataset, with the same error as for one that does not exist",
          refused(lambda: link(theirs["dataset"])) == refused(lambda: link(uuid.uuid4())) == "ForeignKeyViolation")

    def feed(feed_id, dataset):
        with database.transaction(a) as c:
            c.execute("INSERT INTO feed_files (feed_id, dataset_id, workspace_id, state, complete_to) VALUES (%s, %s, %s, 'held', '2026-12-01')", (feed_id, dataset, a))
    check("... nor a file of a regular table at another user's dataset, or at another user's regular table", refused(lambda: feed(mine["feed"], theirs["dataset"]))
          == refused(lambda: feed(theirs["feed"], mine["dataset"])) == "ForeignKeyViolation", (refused(lambda: feed(mine["feed"], theirs["dataset"])), refused(lambda: feed(theirs["feed"], mine["dataset"]))))

    def measure(**given):
        ids = {**mine, **given}
        with database.transaction(a) as c:
            c.execute("INSERT INTO metric_runs (metric_version_id, dataset_version_id, dataset_id, workspace_id, period, complete_to) VALUES (%s,%s,%s,%s,'day','2026-12-01')", (ids["definition"], ids["version2"], ids["dataset"], a))
    def note(**given):
        with database.transaction(a) as c:
            c.execute("INSERT INTO memory_entries (workspace_id, kind, feed_id, metric_id, content) VALUES (%s,%s,%s,%s,'x')", (a, "word" if given.get("metric") else "note", given.get("feed"), given.get("metric")))
    check("... nor something to remember", [refused(lambda k=k: note(**{k: theirs[k]})) for k in ("feed", "metric")] == ["ForeignKeyViolation"] * 2)
    def define(feed_id):
        with database.transaction(a) as c:
            c.execute("INSERT INTO metrics (workspace_id, feed_id, name) VALUES (%s,%s,'x')", (a, feed_id))
    def watch(**given):
        ids = {**mine, **given}
        with database.transaction(a) as c:
            c.execute("INSERT INTO kpis (workspace_id, metric_id, period) VALUES (%s,%s,'day')", (a, ids["metric"]))
            c.execute("INSERT INTO alert_rules (workspace_id, feed_id, kind) VALUES (%s,%s,'late')", (a, ids["feed"]))
            c.execute("INSERT INTO alerts (workspace_id, rule_id, dataset_id, period_start, facts) VALUES (%s,%s,%s,'2026-01-01','{}')", (a, ids["rule"], ids["dataset"]))
    check("... nor a watched figure, a rule or an alert at what another user has", [refused(lambda: watch(**{k: theirs[k]})) for k in ("metric", "feed", "rule", "dataset")] == ["ForeignKeyViolation"] * 4)
    check("... nor a metric or a value at another user's regular table, metric or file", [refused(lambda: define(theirs["feed"])), refused(lambda: measure(definition=theirs["definition"])),
          refused(lambda: measure(version2=theirs["version2"], dataset=theirs["dataset"]))] == ["ForeignKeyViolation"] * 3)

    def queue(document):
        with database.transaction(a) as c:
            c.execute("INSERT INTO jobs (workspace_id, kind, document_id) VALUES (%s, 'index_document', %s)", (a, document))
    def answer(job_of):
        with database.transaction(job_of) as c:
            job = c.execute("SELECT id FROM jobs WHERE workspace_id = %s AND document_id = %s", (job_of, theirs["document"])).fetchone()[0]
        with database.transaction(a) as c:
            c.execute("INSERT INTO job_results (job_id, workspace_id, response) VALUES (%s, %s, 'planted')", (job, a))
    check("... nor an answer at another user's job", refused(lambda: answer(b)) == "ForeignKeyViolation", refused(lambda: answer(b)))

    def about(dataset):
        with database.transaction(a) as c:
            c.execute("INSERT INTO jobs (workspace_id, kind, dataset_id) VALUES (%s, 'some_work', %s)", (a, dataset))
    check("... nor a job at another user's dataset", refused(lambda: about(theirs["dataset"])) == refused(lambda: about(uuid.uuid4())) == "ForeignKeyViolation")
    check("... nor a job at another user's document", refused(lambda: queue(theirs["document"])) == refused(lambda: queue(uuid.uuid4())), (refused(lambda: queue(theirs["document"])), refused(lambda: queue(uuid.uuid4()))))

    def path(p):
        with database.transaction(a) as c:
            c.execute("INSERT INTO results (workspace_id, kind, response, file_path) VALUES (%s,'join','x',%s)", (a, p))
    check("a file path outside the user's own folder is refused", all(refused(lambda p=p: path(p)) == "CheckViolation" for p in
          (f"users/{b}/results/x", f"users/{a}/../{b}/x", "C:/x", "/etc/x")))
    with database._get_pool().connection() as c:
        check("a pooled connection does not remember the last user", c.execute("SELECT ast_current_user()").fetchone()[0] is None)


def rights(db, a):
    from storage import database
    print("\n== rights of the app's role ==")
    with db.connect("ast_owner") as c:
        def right(table, what):
            return c.execute("SELECT has_table_privilege('ast_app', %s, %s)", (table, what)).fetchone()[0]
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
        check("no table of the design is missing", set(tables) == {*OWNED, "users", "identities", "sessions", "audit_entries", "erasures",
                                                                  "schema_migrations", "usage_all", "usage_models", "request_counts",
                                                                  "workspaces", "workspace_members", "workspace_invitations", "workspace_policy",
                                                                  "dataset_column_rules", "ai_confirmations", "processes", "service_daily", "outside_tokens", "usage_outside", "outside_first", "outside_columns", "dataset_sources", "family_files"}, tables)
        check("... and the app only reads workspaces, members and privacy settings, and has no right on invitations", [t for t in tables if t.startswith("workspace") and right(t, "SELECT")] == ["workspace_members", "workspace_policy", "workspaces"]
              and not [t for t in tables if t.startswith("workspace") for w in ("INSERT", "UPDATE", "DELETE") if right(t, w)]
              and not c.execute("SELECT count(*) FROM information_schema.column_privileges WHERE grantee = 'ast_app' AND table_name LIKE 'workspace%' AND privilege_type <> 'SELECT'").fetchone()[0])
        check("private columns and confirmations are only read, the administrator's tables not even that", [t for t in ("dataset_column_rules", "ai_confirmations", "processes", "service_daily") if right(t, "SELECT")] == ["dataset_column_rules", "ai_confirmations"]
              and not c.execute("SELECT count(*) FROM information_schema.column_privileges WHERE grantee = 'ast_app' AND table_name IN ('dataset_column_rules', 'ai_confirmations', 'processes', 'service_daily') AND privilege_type <> 'SELECT'").fetchone()[0])
        check("DELETE only on the list of files still to remove", [t for t in tables if right(t, "DELETE")] == ["erasures"])
        check("TRUNCATE, REFERENCES and TRIGGER nowhere", not [t for t in tables for w in ("TRUNCATE", "REFERENCES", "TRIGGER") if right(t, w)])
        check("whole-row UPDATE nowhere: only named columns", not [t for t in tables if right(t, "UPDATE")])
        check("nothing at all on audit entries and on counted requests: only through functions", not any(
            right(t, w) for t in ("audit_entries", "request_counts", "outside_tokens", "usage_outside", "outside_first", "outside_columns", "dataset_sources", "family_files") for w in ("SELECT", "INSERT", "UPDATE", "DELETE")))
        updatable = {(r[0], r[1]) for r in c.execute("SELECT table_name, column_name FROM information_schema.column_privileges "
                                                     "WHERE grantee = 'ast_app' AND privilege_type = 'UPDATE'")}
        check("the columns the app may change are the intended ones", updatable == {
            # 0048: an answer that changes no cell is added to the list of its version
            ("cleaning_lists", "answers"),
            ("users", "display_name"), ("identities", "email"), ("identities", "verified_emails"),
            ("sessions", "last_seen"), ("sessions", "ended_at"), ("datasets", "name"), ("datasets", "current_version_id"),
            ("results", "title"), ("results", "response"), ("results", "redo_counts"), ("documents", "name"), ("documents", "status"),
            ("documents", "chunk_count"), ("documents", "pii_report"), ("documents", "tables"), ("usage_daily", "calls"),
            # 0005: an indexing job's start and end, and what the finished index holds
            ("documents", "index_id"), ("documents", "started_at"), ("documents", "indexed_at"), ("documents", "word_count"), ("documents", "char_count"), ("documents", "error"),
            # 0008: the calls of all users together
            ("usage_all", "calls"), ("usage_all", "fallback_calls"), ("usage_all", "fallback_failures"), ("usage_models", "calls"),
            # 0010: how far a job is and how it ended, never whose it is or which attempt
            # 0031: regular tables
            ("feeds", "name"), ("feeds", "expected_every"), *(("feed_files", x) for x in ("state", "complete_to", "reasons", "added_at")),
            # 0032: metrics. What they calculate and what came out is never changed
            ("metrics", "name"), ("metrics", "description"),
            # 0033: watched figures, rules and alerts
            ("kpis", "target"), ("kpis", "changed_at"), ("alert_rules", "settings"), ("alert_rules", "enabled"), *(("alerts", x) for x in ("facts", "state", "note", "handled_by", "handled_at")),
            ("dashboards", "name"), ("dashboard_tiles", "forecast"), ("dashboard_tiles", "position"), ("briefs", "lines"), ("memory_entries", "enabled"),
            # 0046: what a job found out about a large file. Never for which file or which answers
            ("cleaning_work", "found"), ("cleaning_work", "problem"), ("cleaning_help", "state"), ("cleaning_help", "suggestion"), ("cleaning_help", "dataset_id"),
            # 0034: work that comes back by itself. Never for whom, and never when it is due: the database sets both
            *(("schedules", x) for x in ("weekday", "at_time", "time_zone", "enabled", "link", "last_try", "last_state", "last_said")),
            *(("jobs", x) for x in ("status", "not_before", "lease_until", "ended_at", "stage", "stage_done", "stage_total"))},
              sorted(updatable))
        check("USAGE on the schema, no CREATE", c.execute("SELECT has_schema_privilege('ast_app', 'public', 'USAGE'), "
                                                          "has_schema_privilege('ast_app', 'public', 'CREATE')").fetchone() == (True, False))
        check("nobody else has any right", c.execute("SELECT count(*) FROM information_schema.role_table_grants WHERE grantee = 'PUBLIC' "
                                                     "AND table_schema = 'public'").fetchone()[0] == 0
              and not c.execute("SELECT has_schema_privilege('public', 'public', 'USAGE')").fetchone()[0])
        loose = [r[0] for r in c.execute("SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace "
                                         "AND has_function_privilege('public', p.oid, 'EXECUTE')")]
        check("no function is open to everyone", not loose, loose)
        unruled = [r[0] for r in c.execute("SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace "
                                           "AND NOT relrowsecurity ORDER BY 1")]
        check("every table with a user's data has row rules", unruled == ["erasures", "identities", "schema_migrations", "sessions", "usage_all", "usage_models", "users"], unruled)

    def app(sql):
        def go():
            with database.transaction(a) as c:
                c.execute(sql)
        return refused(go)
    for label, sql in {
        "deleting rows directly": "DELETE FROM datasets",
        "saying that somebody else made a row": "INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source, created_by) "
                                                "SELECT id, 'x', repeat('b', 64), 1, 'upload', gen_random_uuid() FROM workspaces",
        "changing who made a row": "UPDATE datasets SET created_by = NULL",
        "making a workspace": "INSERT INTO workspaces (name, kind) VALUES ('x', 'team')",
        "adding oneself to one": "INSERT INTO workspace_members (workspace_id, user_id, role) SELECT id, id, 'owner' FROM workspaces",
        "reading the invitations": "SELECT * FROM workspace_invitations",
        "becoming an administrator": "UPDATE users SET is_admin = true",
        "being created as one": "INSERT INTO users (email, is_admin) VALUES ('x@y', true)",
        "raising one's own limit": "UPDATE users SET daily_call_limit = 9999",
        "reading the audit table": "SELECT * FROM audit_entries",
        "turning the rules off": "ALTER TABLE datasets DISABLE ROW LEVEL SECURITY",
        "taking the owner's role": "SET ROLE ast_owner",
        "creating a table": "CREATE TABLE mine (x int)",
        "changing the owner of a row": "UPDATE datasets SET workspace_id = gen_random_uuid()",
        "rewriting a version": "UPDATE dataset_versions SET note = 'x'",
        "rewriting an answer": "UPDATE history SET question = 'x'",
        "reading the order of everybody's jobs": "SELECT * FROM ast_waiting_jobs('long')",
        "giving a job another attempt number": "UPDATE jobs SET attempt = 9",
        "noting a file to remove by hand": "INSERT INTO erasures (path) VALUES ('users/x')",
    }.items():
        check(f"refused: {label}", app(sql) == "InsufficientPrivilege", app(sql))


def never_changed(db, a, b, mine, theirs):
    print("\n== never changed ==")
    with db.connect("ast_owner", autocommit=True) as c:
        for t, col in (("dataset_versions", "note"), ("history", "question"), ("metric_versions", "version_no"), ("metric_runs", "problem"), ("metric_values", "value")):
            check(f"{t}: even the owner cannot change a row", refused(lambda: c.execute(f"UPDATE {t} SET {col} = {9 if col in ('version_no', 'value') else repr('x')}")) == "RaiseException")
            check(f"{t}: or empty the table", refused(lambda: c.execute(f"TRUNCATE {t} CASCADE")) == "RaiseException")
        actors = [c.execute("SELECT audit_actor FROM users WHERE id = %s", (u,)).fetchone()[0] for u in (a, b)]
        for seq, who, ds in ((1, actors[0], mine["dataset"]), (2, actors[0], None), (3, actors[1], theirs["dataset"])):
            c.execute("INSERT INTO audit_entries VALUES (%s, now(), %s, %s, 'body', 'orders.csv', 's', 'd', 'p', 'h', NULL)", (seq, who, ds))
        for label, sql in {"the body cannot be changed": "UPDATE audit_entries SET body = 'x', detail = NULL, detail_salt = NULL",
                           "the detail cannot be replaced": "UPDATE audit_entries SET detail = 'x'",
                           "no entry can be deleted": "DELETE FROM audit_entries", "or all at once": "TRUNCATE audit_entries"}.items():
            check(f"audit: {label}", refused(lambda s=sql: c.execute(s)) == "RaiseException")
    return actors


def erasing(db, a, b, mine, theirs, want, actors):
    from storage import database
    print("\n== erasing ==")

    def erase(u, call, *params):
        with database.transaction(u) as c:
            return c.execute(f"SELECT {call}", params).fetchone()[0]
    calls = {"ast_erase_dataset(%s)": "dataset", "ast_erase_document(%s)": "document", "ast_erase_history(%s)": "question",
             "ast_erase_result(%s)": "result", "ast_erase_feed(%s)": "feed", "ast_erase_metric(%s)": "metric", "ast_erase_kpi(%s)": "kpi", "ast_erase_dashboard(%s)": "board", "ast_unpin(%s)": "tile", "ast_erase_brief(%s)": "brief", "ast_erase_memory(%s)": "entry"}
    check("another user's item: nothing happens, the same answer as for an unknown one",
          not any(erase(a, f, theirs[k]) or erase(a, f, uuid.uuid4()) for f, k in calls.items()) and counts(b) == want, counts(b))
    check("no call to the AI can be noted for another user's brief, or without a user", not any(erase(u, "ast_note_brief_call(%s, true)", theirs["brief"]) for u in (a, None)))
    check("with no user set: nothing happens", not any(erase(None, f, mine[k]) for f, k in calls.items()) and not erase(None, "ast_erase_user()"))
    check("a dataset goes with its versions, its answers and the join made from it", erase(a, "ast_erase_dataset(%s)", mine["dataset"]) is True)
    got = counts(a)
    check("... while the document and the dataset made from the join stay", got == {
        "datasets": 1, "dataset_versions": 0, "documents": 1, "history": 1, "results": 0, "result_sources": 0, "usage_daily": 1, "jobs": 2, "job_results": 0,
        "feeds": 1, "feed_files": 1, "metrics": 1, "metric_versions": 1, "metric_runs": 0, "metric_values": 0, "kpis": 1, "alert_rules": 1, "alerts": 0, "schedules": 1, "dashboards": 1, "dashboard_tiles": 1, "briefs": 0, "brief_sources": 0, "brief_writers": 0, "memory_entries": 1, "cleaning_states": 0, "cleaning_lists": 0, "cleaning_proposals": 0, "cleaning_decisions": 0, "feed_recipes": 1, "cleaning_work": 0, "cleaning_help": 0}, got)
    with database.transaction() as c:
        paths = {r[0] for r in c.execute("SELECT path FROM erasures")}
    check("... and its files are noted for removal", paths == {
        f"users/{a}/versions/{mine['version']}.parquet", f"users/{a}/versions/{mine['version2']}.parquet",
        f"users/{a}/results/{mine['result']}.parquet"}, paths)
    with db.connect("ast_owner") as c:
        left = [r[0] for r in c.execute("SELECT detail FROM audit_entries ORDER BY seq")]
    check("... and the file name is gone from that dataset's audit entries only", left == [None, "orders.csv", "orders.csv"], left)
    check("a regular table goes with its list of files, its metrics and their values, and the datasets stay", erase(b, "ast_erase_feed(%s)", theirs["feed"])
          and {t: n for t, n in counts(b).items() if t.startswith(("feed", "metric", "kpi", "alert", "schedule", "memory"))} == dict.fromkeys(("feeds", "feed_files", "feed_recipes", "metrics", "metric_versions", "metric_runs", "metric_values", "kpis", "alert_rules", "alerts", "schedules", "memory_entries"), 0) and counts(b)["datasets"] == 2, counts(b))
    check("a single answer, result and document of the other user", erase(b, "ast_erase_history(%s)", theirs["question"])
          and erase(b, "ast_erase_result(%s)", theirs["result"]) and erase(b, "ast_erase_document(%s)", theirs["document"])
          and counts(b)["history"] == counts(b)["results"] == counts(b)["documents"] == 0 and (counts(b)["jobs"], counts(b)["job_results"]) == (2, 1) and counts(b)["datasets"] == 2, counts(b))
    with database.transaction() as c:
        paths = {r[0] for r in c.execute("SELECT path FROM erasures WHERE starts_with(path, %s)", (f"users/{b}/",))}
    check("... the document's index folder is noted, and the old one of its user", {f"users/{b}/index/{str(theirs['document']).replace('-', '')}", f"users/{b}/chroma"} <= paths, paths)
    check("everything of one user", erase(a, "ast_erase_user()") is True and set(counts(a).values()) == {0})
    with db.connect("ast_owner") as c:
        gone = c.execute("SELECT (SELECT count(*) FROM users WHERE id = %s), (SELECT count(*) FROM erasures WHERE path = %s), "
                         "(SELECT count(*) FROM audit_entries WHERE actor = %s AND detail IS NULL AND body = 'body')",
                         (a, f"users/{a}", actors[0])).fetchone()
        kept = c.execute("SELECT detail FROM audit_entries WHERE actor = %s", (actors[1],)).fetchone()[0]
    check("... the account too, its folder noted, the audit bodies kept without detail", gone == (0, 1, 2), gone)
    check("the other user is untouched", counts(b)["datasets"] == 2 and kept == "orders.csv", counts(b))


def main():
    pg.skip_without_postgres()
    from storage import database
    from storage.space import personal
    with pg.database() as db:
        os.environ["AST_DATABASE_URL"] = db.url("ast_app")
        a, b = personal(uuid.uuid4()), personal(uuid.uuid4())
        with database.transaction() as c:
            for u, mail in ((a, "a@example.com"), (b, "b@example.com")):
                c.execute("INSERT INTO users (id, email) VALUES (%s, %s)", (u, mail))
        mine, theirs = fill(a), fill(b)
        want = {"datasets": 2, "dataset_versions": 2, "documents": 1, "history": 2, "results": 1, "result_sources": 1, "usage_daily": 1, "jobs": 3, "job_results": 2, "feeds": 1, "feed_files": 2, "metrics": 1, "metric_versions": 1, "metric_runs": 1, "metric_values": 1, "kpis": 1, "alert_rules": 1, "alerts": 1, "schedules": 1, "dashboards": 1, "dashboard_tiles": 2, "briefs": 1, "brief_sources": 1, "brief_writers": 1, "memory_entries": 1, "cleaning_states": 1, "cleaning_lists": 1, "cleaning_proposals": 1, "cleaning_decisions": 1, "feed_recipes": 1, "cleaning_work": 1, "cleaning_help": 1}
        row_rules(a, b, mine, theirs, want)
        rights(db, a)
        actors = never_changed(db, a, b, mine, theirs)
        erasing(db, a, b, mine, theirs, want, actors)
        database.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
