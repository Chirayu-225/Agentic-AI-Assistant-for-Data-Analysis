"""
migrate.py - creates and updates the tables of the accounts database.

    python -m storage.migrate [--host localhost] [--port 5432] [--database analyst_assistant]

Run it from the "AST 2.0" folder. It signs in as ast_owner, the role that owns the tables, and asks for that password on the
screen. The password is used for this one connection: it is not stored, printed or logged, and .env is not read.

The steps are the numbered files in storage/migrations. Each runs once, in its own transaction, and is recorded with its
SHA-256. An applied file that was edited afterwards stops everything: a change belongs in a new file.
A file with a lower number than the last applied one still runs: 0020 to 0029 may arrive after 0030.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import re
import sys

OWNER, APP = "ast_owner", "ast_app"
FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")
_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
_LOCK = 7_215_001          # two runs at once take turns
_GAP = (19, 30)            # 0020 to 0023 are the outside AI programs, 0030 and later the metrics, built at the same time in two branches; 0024 to 0029 were never used


class MigrationError(RuntimeError):
    """str(e) is written for the person running the command."""


def files(folder: str = FOLDER) -> list[tuple[str, str, str]]:
    """(file name, SQL, SHA-256), in order. Line endings do not count, since git may change them."""
    out, last = [], 0
    for name in sorted(os.listdir(folder)):
        m = _NAME.match(name)
        if not m:
            raise MigrationError(f"{name} is not a numbered migration (0001_name.sql).")
        number = int(m[1])
        if number != last + 1 and not (number == _GAP[1] and last >= _GAP[0]):
            raise MigrationError(f"Migration numbers must follow each other: {name} should be number {last + 1:04d}.")
        last = number
        with open(os.path.join(folder, name), encoding="utf-8", newline="") as f:
            sql = f.read().replace("\r\n", "\n")
        out.append((name, sql, hashlib.sha256(sql.encode("utf-8")).hexdigest()))
    return out


def _check_target(conn) -> None:
    user, owner, is_super = conn.execute(
        "SELECT current_user, pg_get_userbyid(d.datdba), r.rolsuper FROM pg_database d, pg_roles r "
        "WHERE d.datname = current_database() AND r.rolname = current_user").fetchone()
    if user != OWNER or owner != OWNER or is_super:
        raise MigrationError(f"This database must belong to {OWNER}, and the migration must run as {OWNER}. "
                             "Create both as described in docs/design/login-persistence.md, section 11.")
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP,)).fetchone():
        raise MigrationError(f"The role {APP} does not exist yet. Create it as described in docs/design/login-persistence.md, section 11.")
    known = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()[0]
    others = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0]
    if others and not known:
        raise MigrationError("This database already holds other tables, so nothing was changed. Use a new, empty database.")


def apply(conn, folder: str = FOLDER) -> list[str]:
    """Runs what has not run yet and returns the names. `conn`: an open connection as the owner."""
    steps = files(folder)
    conn.rollback()
    conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK,))
    try:
        _check_target(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS public.schema_migrations "
                     "(name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        conn.commit()
        done = dict(conn.execute("SELECT name, sha256 FROM public.schema_migrations").fetchall())
        conn.commit()
        for name in done:
            if name not in {s[0] for s in steps}:
                raise MigrationError(f"The database has {name}, which this copy of the app does not. Update the app first.")
        applied = []
        for name, sql, sha in steps:
            if name in done:
                if done[name] != sha:
                    raise MigrationError(f"{name} was changed after it was applied. Put the change in a new file instead.")
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO public.schema_migrations (name, sha256) VALUES (%s, %s)", (name, sha))
            conn.commit()
            applied.append(name)
        return applied
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m storage.migrate", description="Create or update the accounts database.")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--database", default="analyst_assistant")
    args = ap.parse_args(argv)
    import psycopg
    print(f"Database {args.database} on {args.host}:{args.port}, as {OWNER}.")
    try:
        password = getpass.getpass(f"Password of {OWNER}: ")
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled. Nothing was changed.")
        return 1
    try:
        with psycopg.connect(host=args.host, port=args.port, dbname=args.database, user=OWNER, password=password,
                             connect_timeout=10) as conn:
            del password
            applied = apply(conn)
    except MigrationError as e:
        print(e)
        return 1
    except psycopg.OperationalError:
        print("Could not connect. Check that PostgreSQL is running, that the database and the role exist, and the password.")
        return 1
    except psycopg.Error as e:
        print(f"The database refused a step, and that step was undone: {e.diag.message_primary or type(e).__name__}")
        return 1
    print("\n".join(f"applied {name}" for name in applied) or "Nothing to do: the database is up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
