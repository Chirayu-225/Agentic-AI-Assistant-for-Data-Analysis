"""
clean_old_data.py - finds, and on request removes, what the app kept before it had accounts.

    python -m storage.clean_old_data                                  list what is there; nothing is changed
    python -m storage.clean_old_data --old-database NAME              list the old database tables as well
    python -m storage.clean_old_data --old-database NAME --delete     remove, after the word DELETE has been typed
    [--include-audit-logs] [--old-user postgres] [--host localhost] [--port 5432]

Run it from the "AST 2.0" folder. NAME is the database that DATABASE_URL used to name. .env is not read. The password is
asked for on the screen, used for this one connection, and not stored, printed or logged.

It looks only in these places, and no option can point it anywhere else:
    <system temp>/ast_uploads                 uploads of the old app
    chroma_data/                              the old document index
    .cache/llm_cache.sqlite                   an old cache of AI replies
    logs/chart_redos.json                     an old count of redone charts, now on each saved report
    logs/audit.jsonl and .1 to .5             old audit files, only with --include-audit-logs
    answers, dataset_versions, datasets       the old tables, only in the database named with --old-database
The data folder of the accounts app and the accounts database are never touched. The document indexes in that folder are listed with
their count and size, so nobody takes them for old data: those in files are in use, and an old Chroma folder there is removed by the
app itself, once its indexes were copied (rag/old_chroma.py).
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass, field

from storage import local_store

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORD = "DELETE"
NEW_DATABASE = "analyst_assistant"
NEW_MARKS = ("schema_migrations", "audit_entries", "users")    # a database with any of these is the accounts database

# The columns of the old tables, exactly. A table with other columns is not the old one and stays.
OLD_TABLES = {
    "answers": {"answer_id", "version_id", "session_id", "question", "question_sha256", "method", "verification", "created_at"},
    "dataset_versions": {"version_id", "dataset_id", "version_no", "parent_version_id", "kind", "content_sha256", "row_count",
                         "col_count", "payload_format", "payload", "note", "created_at"},
    "datasets": {"dataset_id", "session_id", "name", "created_at"},
}


@dataclass
class Place:
    what: str
    path: str
    base: str                           # the folder the known place hangs off
    folder: bool
    names: str = ""                     # for a folder that only loses its own files: which names are its own
    files: list[str] = field(default_factory=list)
    bytes: int = 0
    others: int = 0                     # entries that are not ours and stay
    state: str = "gone"                 # gone | found | refused
    why: str = ""


def places(backend: str, temp: str, audit_logs: bool) -> list[Place]:
    out = [Place("uploads of the old app", os.path.join(temp, "ast_uploads"), temp, True, names=r"[0-9a-f]{32}\.bin|up_[^\\/]*\.part"),
           Place("old document index", os.path.join(backend, "chroma_data"), backend, True),
           Place("old cache of AI replies", os.path.join(backend, ".cache", "llm_cache.sqlite"), backend, False),
           Place("old count of redone charts", os.path.join(backend, "logs", "chart_redos.json"), backend, False)]
    if audit_logs:
        log = os.path.join(backend, "logs", "audit.jsonl")
        out += [Place("old audit file", p, backend, False) for p in [log] + [f"{log}.{n}" for n in range(1, 6)]]
    return out


def _same(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def _is_link(path: str) -> bool:
    """A symbolic link or a Windows junction: removing through one would reach a folder elsewhere."""
    info = os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _overlaps(a: str, b: str) -> bool:
    a, b = os.path.normcase(os.path.realpath(a)), os.path.normcase(os.path.realpath(b))
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def refusal(path: str, base: str) -> str:
    """Why this path must not be touched, or "". `base`: the folder the known location hangs off."""
    path, base = os.path.abspath(path), os.path.abspath(base)
    inside = os.path.relpath(path, base)
    if inside == os.curdir or inside.split(os.sep)[0] == os.pardir:
        return "it is not one of the known old places"
    expected = os.path.join(os.path.realpath(base), inside)
    if not _same(os.path.realpath(path), expected):
        return "it is a link to somewhere else"
    if _overlaps(path, local_store.data_dir()):
        return "it overlaps the data folder of the accounts app"
    return ""


def scan(place: Place) -> Place:
    place.files, place.bytes, place.others, place.state, place.why = [], 0, 0, "gone", ""
    if not os.path.lexists(place.path):
        return place
    why = refusal(place.path, place.base)
    if not why and os.path.isdir(place.path) != place.folder:
        why = "it is not what the old app made here"
    if why:
        place.state, place.why = "refused", why
        return place
    todo = [place.path]
    while todo:
        entry = todo.pop()
        if _is_link(entry):
            place.state, place.why = "refused", "there is a link inside it"
            return place
        if os.path.isdir(entry):
            if place.names and entry != place.path:
                place.others += 1
            else:
                todo += [os.path.join(entry, n) for n in os.listdir(entry)]
        elif place.names and not re.fullmatch(place.names, os.path.basename(entry)):
            place.others += 1
        else:
            place.files.append(entry)
            place.bytes += os.path.getsize(entry)
    if place.folder and not place.names and place.files and not os.path.isfile(os.path.join(place.path, "chroma.sqlite3")):
        place.state, place.why = "refused", "it does not look like a document index"
        return place
    if place.names and not place.files:
        return place                    # nothing of the old app in it: already gone
    place.state = "found"
    return place


def remove(path: str, backend: str, temp: str) -> str:
    """Removes what is at one of the known old places, after looking again. Returns "" or what stayed and why.
    Any other path is refused, whatever the caller says about it."""
    place = next((p for p in places(backend, temp, True) if _same(p.path, path)), None)
    if place is None:
        return f"{path} is not one of the known old places"
    scan(place)
    if place.state != "found":
        return place.why
    failed = 0
    for path in place.files:
        try:
            os.remove(path)
        except OSError:
            failed += 1
    if place.folder:
        for folder, _, _ in sorted(os.walk(place.path), key=lambda x: -len(x[0])):
            try:
                os.rmdir(folder)            # only ever an empty one
            except OSError:
                pass
    return f"{failed} file(s) could not be removed; close what has them open and run this again" if failed else ""


# ── the old database ─────────────────────────────────────────────────────────

class NotTheOldDatabase(RuntimeError):
    pass


def old_tables(conn) -> list[dict]:
    """One entry for each old table name: state gone, found or refused, with rows and bytes."""
    database = conn.execute("SELECT current_database()").fetchone()[0]
    marks = conn.execute("SELECT count(*) FROM pg_tables WHERE tablename = ANY(%s)", (list(NEW_MARKS),)).fetchone()[0]
    if database == NEW_DATABASE or marks:
        raise NotTheOldDatabase(f"{database} is the database of the accounts app, or looks like it. It was not touched.")
    out = []
    for name, columns in OLD_TABLES.items():
        there = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns "
                                            "WHERE table_schema = 'public' AND table_name = %s", (name,)).fetchall()}
        entry = {"name": name, "state": "gone", "rows": 0, "bytes": 0}
        if there == columns:
            rows, size = conn.execute(f"SELECT count(*), pg_total_relation_size('public.{name}') FROM public.{name}").fetchone()
            entry.update(state="found", rows=rows, bytes=size)
        elif there:
            entry["state"] = "refused"
        out.append(entry)
    return out


def drop_tables(conn) -> int:
    """Drops the old tables that are there, all or none. Looks again first. Returns how many."""
    with conn.transaction():
        found = [t["name"] for t in old_tables(conn) if t["state"] == "found"]
        if not found:
            return 0
        # no CASCADE: if anything else hangs on these tables, the database refuses and nothing is dropped
        conn.execute("DROP TABLE " + ", ".join(f"public.{n}" for n in found))
        used = conn.execute("SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
                            "WHERE p.proname = 'ast_refuse_change'").fetchone()[0]
        if not used:
            conn.execute("DROP FUNCTION IF EXISTS public.ast_refuse_change()")
    return len(found)


# ── the command ──────────────────────────────────────────────────────────────

def size(n: int) -> str:
    if n < 1024:
        return f"{n} bytes"
    return f"{n / 1024:,.1f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:,.1f} MB"


def _indexes_in_use() -> list[str]:
    """What the data folder has of document indexes, in words. Only looked at."""
    base, out = os.path.join(local_store.data_dir(), "users"), []
    for name, what, why in (("index", "document indexes", "in use: the app removes them with their document or account"),
                            ("chroma", "old document indexes not copied yet", "start the app: it copies them and then removes the folder")):
        folders = [os.path.join(base, user, name) for user in local_store.users_on_disk()]
        folders = [f for f in folders if os.path.isdir(f) and not _is_link(f)]
        files = [os.path.join(at, f) for folder in folders for at, _, names in os.walk(folder) for f in names]
        if folders:
            out.append(f"  {what} of {len(folders)} account(s): {len(files)} file(s), {size(sum(map(os.path.getsize, files)))}\n      KEPT, {why}")
    return out


def _show(place: Place) -> str:
    head = f"  {place.what}: {place.path}\n      "
    stay = f"; {place.others} other item(s) in it are not ours and stay" if place.others else ""
    if place.state == "gone":
        return head + "already gone" + stay
    if place.state == "refused":
        return head + f"LEFT ALONE: {place.why}"
    text = f"{len(place.files)} file(s), {size(place.bytes)}" if place.folder else size(place.bytes)
    return head + text + stay


def _show_table(t: dict) -> str:
    text = {"gone": "already gone", "refused": "LEFT ALONE: its columns are not those of the old app",
            "found": f"{t['rows']:,} row(s), {size(t['bytes'])}"}[t["state"]]
    return f"  old table {t['name']}: {text}"


def run(args, backend: str, temp: str, ask, ask_password, connect) -> int:
    found = places(backend, temp, args.include_audit_logs)
    conn = None
    try:
        tables = []
        if args.old_database:
            if args.old_database == NEW_DATABASE:
                print(f"{NEW_DATABASE} is the database of the accounts app. It is never cleaned.")
                return 2
            password = ask_password(f"Password of {args.old_user}: ")
            conn = connect(host=args.host, port=args.port, dbname=args.old_database, user=args.old_user,
                           password=password, connect_timeout=10, autocommit=True)
            tables = old_tables(conn)

        for p in found:
            scan(p)
        print("What is left from the time before accounts:")
        print("\n".join([_show(p) for p in found] + [_show_table(t) for t in tables]))
        if not args.old_database:
            print("  old database tables: not looked at (give --old-database NAME)")
        kept = _indexes_in_use()
        if kept:
            print("In the data folder of the accounts app, never touched by this command:")
            print("\n".join(kept))
        if not args.include_audit_logs:
            print("The old audit files in logs/ are kept: the audit chain records their SHA-256. (--include-audit-logs lists them.)")
        elif any(p.what == "old audit file" and p.state == "found" for p in found):
            print("If the old audit files are removed, audit.verify still passes and says they are not there any more.\n"
                  "If the app has not yet started its audit chain, the chain will have no record of them at all.")

        anything = any(p.state == "found" for p in found) or any(t["state"] == "found" for t in tables)
        left_alone = any(p.state == "refused" for p in found) or any(t["state"] == "refused" for t in tables)
        if not args.delete:
            print("Nothing was changed. Add --delete to remove what is listed." if anything else "There is nothing to remove.")
            return 1 if left_alone else 0
        if not anything:
            print("There is nothing to remove.")
            return 1 if left_alone else 0
        if ask(f"This cannot be undone. Type {WORD} to remove what is listed: ").strip() != WORD:
            print("Nothing was changed.")
            return 1

        problems = [why for p in found if p.state == "found" for why in [remove(p.path, backend, temp)] if why]
        dropped = drop_tables(conn) if conn is not None else 0
        for why in problems:
            print(f"Not finished: {why}.")
        print(f"Removed. Old database tables dropped: {dropped}.")
        return 1 if problems or left_alone else 0
    finally:
        if conn is not None:
            conn.close()


def main(argv=None, backend: str = BACKEND, temp: str = "", ask=input, ask_password=getpass.getpass, connect=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m storage.clean_old_data", allow_abbrev=False,
                                 description="List, and on request remove, data from before accounts.")
    ap.add_argument("--delete", action="store_true", help="remove what is listed, after you type the word")
    ap.add_argument("--old-database", default="", help="the database DATABASE_URL used to name")
    ap.add_argument("--old-user", default="postgres", help="the role that owns the old tables")
    ap.add_argument("--include-audit-logs", action="store_true")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    args = ap.parse_args(argv)
    import psycopg
    try:
        return run(args, backend, temp or tempfile.gettempdir(), ask, ask_password, connect or psycopg.connect)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 2
    except NotTheOldDatabase as e:
        print(str(e))
        return 2
    except psycopg.OperationalError:
        print("Could not connect. Check that PostgreSQL is running, the name of the old database, the role and the password.")
        return 2
    except psycopg.Error as e:
        print(f"The database refused this: {e.diag.message_primary or type(e).__name__}. No table was dropped.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
