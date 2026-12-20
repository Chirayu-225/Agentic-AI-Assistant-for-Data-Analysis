"""
postgres.py - a throwaway PostgreSQL for tests, started from the installed program files.

It lives in a temporary folder, listens on 127.0.0.1 only, on a free port of its own, asks for no password, and is stopped
and deleted afterwards. The installed server, its data and its passwords are never involved.

    cluster = Cluster.start()                one server; run_tests.py shares one between all tests
    with database() as db: ...               a fresh, empty database owned by ast_owner, like the one the setup guide creates
    skip_without_postgres()                  ends a test as SKIPPED (exit code 77) when the programs are not installed
"""
from __future__ import annotations

import atexit
import contextlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass

SKIPPED = 77                       # the exit code run_tests.py reports as SKIPPED, never as passed
DEFAULT_BIN = r"C:\Program Files\PostgreSQL\18\bin"
SHARED = "AST_TEST_PG"             # "port" of the server run_tests.py started
ADMIN = "ast_test_admin"


def bin_dir() -> str:
    return os.environ.get("AST_PG_BIN", DEFAULT_BIN)


def _program(name: str) -> str:
    return os.path.join(bin_dir(), name + (".exe" if os.name == "nt" else ""))


def available() -> bool:
    return all(os.path.isfile(_program(p)) for p in ("initdb", "pg_ctl", "postgres"))


def _clean_env() -> dict:
    """Without PG* settings: none of the developer's own connection defaults may leak in."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def url(port: int, user: str, name: str) -> str:
    return f"postgresql://{user}@127.0.0.1:{port}/{name}"


class Cluster:
    def __init__(self, folder: str, port: int):
        self.folder, self.port = folder, port

    @classmethod
    def start(cls) -> "Cluster":
        folder = tempfile.mkdtemp(prefix="ast_test_pg_")
        data, log = os.path.join(folder, "data"), os.path.join(folder, "server.log")
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env=_clean_env(), timeout=120)
        try:
            with open(os.path.join(folder, "initdb.log"), "w") as err:
                subprocess.run([_program("initdb"), "-D", data, "-U", ADMIN, "--auth=trust", "-E", "UTF8", "--locale=C", "--no-sync"],
                               check=True, stderr=err, **quiet)
            for attempt in range(3):              # another program may take the port between finding and using it
                port = _free_port()
                # Output goes to a file: the server keeps inherited pipes open, and a reader would wait for ever.
                options = f"-p {port} -c listen_addresses=127.0.0.1 -c fsync=off -c max_connections=100"
                done = subprocess.run([_program("pg_ctl"), "-D", data, "-o", options, "-l", log, "-w", "-t", "60", "start"],
                                      stderr=subprocess.DEVNULL, **quiet)
                if done.returncode == 0:
                    break
            else:
                raise RuntimeError("the throwaway PostgreSQL did not start; see its log: " + _tail(log))
            cluster = cls(folder, port)
            cluster._create_roles()
            return cluster
        except BaseException:
            cls(folder, 0).stop()
            raise

    def _create_roles(self) -> None:
        import psycopg
        with psycopg.connect(url(self.port, ADMIN, "postgres"), autocommit=True) as c:
            c.execute("CREATE ROLE ast_owner LOGIN")                                    # the same two roles as in the setup guide
            c.execute("CREATE ROLE ast_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")

    def stop(self) -> None:
        subprocess.run([_program("pg_ctl"), "-D", os.path.join(self.folder, "data"), "-m", "immediate", "-w", "stop"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_clean_env(), timeout=60)
        for _ in range(50):                        # Windows frees the files a moment after the server ends
            shutil.rmtree(self.folder, ignore_errors=True)
            if not os.path.exists(self.folder):
                return
            time.sleep(0.1)


def _tail(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()[-600:]
    except OSError:
        return "(no log)"


_own: Cluster | None = None


def port() -> int:
    """The shared server's port, or that of one started for this test alone."""
    global _own
    if os.environ.get(SHARED):
        return int(os.environ[SHARED])
    if _own is None:
        _own = Cluster.start()
        atexit.register(_own.stop)
    return _own.port


def skip_without_postgres() -> None:
    if not available():
        print(f"SKIPPED - PostgreSQL's program files were not found in {bin_dir()}; nothing below was tested")
        sys.exit(SKIPPED)


@dataclass
class Database:
    port: int
    name: str

    def url(self, user: str) -> str:
        return url(self.port, user, self.name)

    def connect(self, user: str, **kwargs):
        import psycopg
        return psycopg.connect(self.url(user), **kwargs)

    def migrate(self) -> list:
        from storage import migrate
        with self.connect("ast_owner") as conn:
            return migrate.apply(conn)


@contextlib.contextmanager
def database(migrated: bool = True):
    import psycopg
    db = Database(port(), "t_" + uuid.uuid4().hex[:16])
    with psycopg.connect(url(db.port, ADMIN, "postgres"), autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {db.name} OWNER ast_owner ENCODING 'UTF8' TEMPLATE template0")
        admin.execute(f"REVOKE ALL ON DATABASE {db.name} FROM PUBLIC")
        admin.execute(f"GRANT CONNECT ON DATABASE {db.name} TO ast_app")
        try:
            if migrated:
                db.migrate()
            yield db
        finally:
            admin.execute(f"DROP DATABASE IF EXISTS {db.name} WITH (FORCE)")
