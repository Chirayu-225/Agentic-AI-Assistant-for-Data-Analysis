"""
database.py - the app's connection to the accounts database (AST_DATABASE_URL).

    open_at_startup()              refuses to start with a role the row rules would not hold back
    with transaction(space) ...    one transaction in which only the rows of that workspace exist, if the person is a member
    with transaction(person) ...   that person's limits and account, and no rows of any workspace
    with transaction() ...         no user: the account tables only, every other table looks empty

A superuser, an owner of the tables and a BYPASSRLS role all ignore row-level security. With one of them every isolation
rule in the database would be silently off, so the role is checked at start-up and again on every new connection.

It holds the records; the content of files and versions is on disk (local_store.py, versions.py). A backup needs both.
"""
from __future__ import annotations

import contextlib
import os
import threading
from typing import Iterator, Optional

from storage.space import Person, Space

TIMEOUT_S = 5
UNAVAILABLE = "Saved data cannot be reached right now. Check that PostgreSQL is running, then reload."


class UnsafeRole(RuntimeError):
    """The app must not run with this database role."""


class DatabaseUnavailable(RuntimeError):
    """str(e) is one plain sentence for the user."""

    def __init__(self, why: str = ""):
        super().__init__(UNAVAILABLE)
        if why:
            print(f"[database] {why}", flush=True)


def url() -> str:
    return os.environ.get("AST_DATABASE_URL", "").strip()


def configured() -> bool:
    return bool(url())


def check_role(conn) -> None:
    """Raises UnsafeRole unless row-level security applies to this connection and it cannot delete user data."""
    role, is_super, bypass, owns_db, owns_table, member, deletes = conn.execute(f"""
        SELECT r.rolname, r.rolsuper, r.rolbypassrls, d.datdba = r.oid,
               EXISTS (SELECT 1 FROM pg_class c WHERE c.relowner = r.oid AND c.relkind IN ('r', 'p')),
               pg_has_role(r.oid, d.datdba, 'MEMBER'),
               coalesce(has_table_privilege(r.oid, {_table("datasets")}, 'DELETE'), false)
        FROM pg_roles r, pg_database d WHERE r.rolname = current_user AND d.datname = current_database()""").fetchone()
    why = ("is a superuser" if is_super else "has BYPASSRLS" if bypass else
           "owns the database or its tables" if owns_db or owns_table or member else
           "may delete user data directly" if deletes else None)
    if why:
        raise UnsafeRole(f"The database role {role} {why}, so one user could see another user's data. "
                         "Use the role ast_app in AST_DATABASE_URL (docs/design/login-persistence.md, section 11).")


def _table(name: str) -> str:
    """A table's id from the catalog, which any role may read, even one with no rights on the schema."""
    return ("(SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = 'public' AND c.relname = '{name}')")


_pool = None
_lock = threading.Lock()
_before_close: list = []


def before_close(fn) -> None:
    """For work_locks.py, which has a connection of its own."""
    _before_close.append(fn)


def _on_connect(conn) -> None:
    check_role(conn)
    conn.commit()


def _get_pool():
    global _pool
    with _lock:
        if _pool is None:
            if not configured():
                raise DatabaseUnavailable("AST_DATABASE_URL is not set")
            from psycopg_pool import ConnectionPool
            _pool = ConnectionPool(url(), min_size=1, max_size=10, timeout=TIMEOUT_S, configure=_on_connect, name="ast",
                                   check=ConnectionPool.check_connection, kwargs={"connect_timeout": TIMEOUT_S}, open=True)
        return _pool


def open_at_startup() -> None:
    """Does nothing when the database is not configured. An unsafe role stops the app. A server that is down does not:
    it may come back, and until then requests that need it say so."""
    if not configured():
        return
    import psycopg
    from storage import migrate
    try:
        with psycopg.connect(url(), connect_timeout=TIMEOUT_S) as conn:
            check_role(conn)
            ready = conn.execute(f"SELECT {_table('schema_migrations')} IS NOT NULL").fetchone()[0]
            behind = ready and conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] < len(migrate.files())
    except psycopg.OperationalError as e:
        print(f"[database] not reachable at start-up ({type(e).__name__}); requests that need it will say so", flush=True)
        return
    print("[database] has no tables yet: run python -m storage.migrate" if not ready else
          "[database] needs an update: run python -m storage.migrate" if behind else "[database] ready", flush=True)


def close() -> None:
    global _pool
    for fn in _before_close:
        fn()
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def settings(who: Optional[Space | Person]) -> list[tuple[str, str]]:
    """What the row rules look at, for one transaction."""
    if who is None:
        return []
    if isinstance(who, Space):
        return [("ast.user_id", str(who.person)), ("ast.workspace_id", str(who))]
    if isinstance(who, Person):
        return [("ast.user_id", str(who))]
    raise TypeError("a transaction needs a person or a workspace, not a plain id")


@contextlib.contextmanager
def transaction(who: Optional[Space | Person] = None) -> Iterator:
    """Commits at the end, rolls back on an exception. The user is set for this transaction only, so a pooled connection
    never carries one user's identity into the next request. A plain id is refused: it does not say whose or what it is."""
    import psycopg
    from psycopg_pool import PoolTimeout
    try:
        with _get_pool().connection() as conn:
            for name, value in settings(who):
                conn.execute("SELECT set_config(%s, %s, true)", (name, value))
            yield conn
    except PoolTimeout:
        raise DatabaseUnavailable("no connection within the time limit") from None
    except (psycopg.OperationalError, psycopg.errors.UndefinedTable, psycopg.errors.UndefinedFunction) as e:
        raise DatabaseUnavailable(type(e).__name__) from None
