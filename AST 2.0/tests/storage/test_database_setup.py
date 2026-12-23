"""
test_database_setup.py - creating the accounts database, and which role the app may use for it.

On a throwaway PostgreSQL (tests/support/postgres.py):
  * migrations run once, in order, in a transaction each; they refuse a changed file, a wrong role and a database in use
  * the command asks for the owner's password and never shows it
  * the app refuses to start as a superuser, as an owner, with BYPASSRLS, or with more rights than it needs
  * a server that is down gives a plain sentence, and the app still starts

Run from the "AST 2.0" folder:   python -m tests.storage.test_database_setup
"""
import contextlib
import io
import os
import shutil
import tempfile

from tests.support import postgres as pg

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def migrations():
    import psycopg
    from storage import migrate
    print("== migrations ==")
    names = [n for n, *_ in migrate.files()]
    with pg.database(migrated=False) as db, tempfile.TemporaryDirectory() as tmp:
        check("the first run applies every file in order", db.migrate() == names, names)
        check("the second run has nothing to do", db.migrate() == [])
        copy = os.path.join(tmp, "m")
        shutil.copytree(migrate.FOLDER, copy)
        first = os.path.join(copy, names[0])

        def attempt():
            try:
                with db.connect("ast_owner") as c:
                    return migrate.apply(c, copy)
            except (migrate.MigrationError, psycopg.Error) as e:
                return str(e)

        def write(path, text):
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        with open(first, encoding="utf-8", newline="") as f:
            body = f.read().replace("\r\n", "\n")
        write(first, body.replace("\n", "\r\n"))
        check("other line endings are the same file", attempt() == [], attempt())
        write(first, body + "-- edited\n")
        check("a file changed after it ran stops everything", "was changed after it was applied" in str(attempt()), attempt())
        write(first, body)
        write(os.path.join(copy, f"{int(names[-1][:4]) + 1:04d}_broken.sql"), "CREATE TABLE half_done (id int); SELECT 1/0;")
        check("a failing step is undone as a whole", "division by zero" in str(attempt()), attempt())
        with db.connect("ast_owner") as c:
            check("... and leaves nothing behind", c.execute("SELECT to_regclass('half_done')").fetchone()[0] is None)
    with tempfile.TemporaryDirectory() as tmp:
        def numbered(*numbers):
            for old in os.listdir(tmp):
                os.remove(os.path.join(tmp, old))
            for n in numbers:
                open(os.path.join(tmp, f"{n:04d}_x.sql"), "w").close()
            try:
                return len(migrate.files(tmp))
            except migrate.MigrationError as e:
                return str(e)
        to19 = range(1, 20)
        check("0030 may follow 0019, also with some of 0020 to 0029 in between", numbered(*to19, 30, 31) == 21 and numbered(*to19, 20, 21, 30) == 22)
        check("... and no other number may be missing", all("must follow" in str(numbered(*n)) for n in ((*to19, 31), (*to19, 21, 30), (*to19, 30, 32), (*range(1, 19), 30), (1, 3), (2,))))
    with pg.database(migrated=False) as db:
        def as_role(role):
            try:
                with db.connect(role) as c:
                    return migrate.apply(c)
            except migrate.MigrationError as e:
                return str(e)
        check("it refuses to run as the app's role", "must run as ast_owner" in str(as_role("ast_app")), as_role("ast_app"))
        check("it refuses to run as a superuser", "must run as ast_owner" in str(as_role(pg.ADMIN)), as_role(pg.ADMIN))
        with db.connect("ast_owner") as c:
            c.execute("CREATE TABLE datasets (session_id text)")
        check("it leaves a database that holds other tables alone", "already holds other tables" in str(as_role("ast_owner")), as_role("ast_owner"))
    return names


def command(names):
    from storage import migrate
    print("\n== the command ==")
    with pg.database(migrated=False) as db:
        asked, secret = [], "pw-that-must-not-appear"
        real, migrate.getpass.getpass = migrate.getpass.getpass, lambda prompt: asked.append(prompt) or secret
        out = io.StringIO()
        where = ["--host", "127.0.0.1", "--port", str(db.port), "--database"]
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                done = migrate.main(where + [db.name])
                failed = migrate.main(where + ["missing_db"])
        finally:
            migrate.getpass.getpass = real
        text = out.getvalue()
        check("it asks for the owner's password and creates the tables", done == 0 and len(asked) == 2 and "ast_owner" in asked[0]
              and all(f"applied {n}" in text for n in names), text)
        check("a failed connection is one plain line", failed == 1 and "Could not connect" in text and "Traceback" not in text, text)
        check("the password appears nowhere", secret not in text)


def roles():
    from storage import database
    print("\n== the role the app may use ==")

    def start(url):
        os.environ["AST_DATABASE_URL"] = url
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                database.open_at_startup()
            return out.getvalue()
        except database.UnsafeRole as e:
            return e

    def through_pool():
        try:
            with database.transaction():
                return "in"
        except database.DatabaseUnavailable as e:
            return str(e)

    with pg.database() as db:
        extra = {f"{r}_{db.name}": o for r, o in {"t_bypass": "BYPASSRLS", "t_member": "IN ROLE ast_owner", "t_deleter": ""}.items()}
        with db.connect(pg.ADMIN, autocommit=True) as c:
            for role, options in extra.items():
                c.execute(f"CREATE ROLE {role} LOGIN {options}")
                c.execute(f"GRANT CONNECT ON DATABASE {db.name} TO {role}")
            c.execute(f"GRANT USAGE ON SCHEMA public TO t_deleter_{db.name}; GRANT DELETE ON datasets TO t_deleter_{db.name}")
        for role, why in {pg.ADMIN: "is a superuser", "ast_owner": "owns the database", f"t_bypass_{db.name}": "has BYPASSRLS",
                          f"t_member_{db.name}": "owns the database", f"t_deleter_{db.name}": "may delete user data"}.items():
            got = start(db.url(role))
            check(f"refuses to start when the role {why} ({role.split('_' + db.name)[0]})", isinstance(got, database.UnsafeRole) and why in str(got), got)
        check("starts as ast_app", "ready" in str(start(db.url("ast_app"))))

        os.environ["AST_DATABASE_URL"] = db.url(pg.ADMIN)
        import api
        from fastapi.testclient import TestClient
        api.start_warmup = lambda: None
        try:
            with TestClient(api.app):
                started = True
        except database.UnsafeRole:
            started = False
        check("the whole app does not start as a superuser", started is False)
        database.TIMEOUT_S = 1
        check("a connection made later is checked too", through_pool() == database.UNAVAILABLE, through_pool())
        database.close()
        with db.connect(pg.ADMIN, autocommit=True) as c:
            for role in extra:
                c.execute(f"DROP OWNED BY {role}; DROP ROLE {role}")

    with pg.database(migrated=False) as db:
        check("an empty database: the log names the command to run", "storage.migrate" in str(start(db.url("ast_app"))))

    print("\n== when the server is down ==")
    nobody = pg.url(pg._free_port(), "ast_app", "x")
    check("the app still starts, and says so in its log", "not reachable" in str(start(nobody)))
    check("a request gets one plain sentence", through_pool() == database.UNAVAILABLE, through_pool())
    database.close()
    os.environ.pop("AST_DATABASE_URL")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        database.open_at_startup()
    check("with no database configured the app starts as before", out.getvalue() == "", out.getvalue())


def main():
    pg.skip_without_postgres()
    command(migrations())
    roles()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
