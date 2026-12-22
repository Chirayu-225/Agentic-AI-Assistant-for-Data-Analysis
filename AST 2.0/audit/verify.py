"""
verify.py - recomputes the audit chain and says whether anything in it was changed, removed or added.

    python -m audit.verify [--host localhost] [--port 5432] [--database analyst_assistant]

Run it from the "AST 2.0" folder. It signs in as ast_owner and asks for that password on the screen. The password is not
stored, printed or logged, and .env is not read. It also compares the old log files with the SHA-256 the first entry recorded.
Ends with 0 when all is well, 1 when something is wrong, 2 when it could not check.

What no chain can show is that the newest entries were cut off. Keep the last hash it prints and compare it next time: an
entry with that hash must still be there (--expect).
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys

from audit import audit_store

OWNER = "ast_owner"


def report(conn, expect: str = "") -> tuple[bool, list[str]]:
    """(whether all is well, what to print). `conn`: an open connection as the owner."""
    v = audit_store.verify(conn)
    if not v["ok"]:
        return False, [f"The audit chain is BROKEN at entry {v['first_bad']}: {v['reason']}."]
    if not v["entries"]:
        return not expect, ["There are no audit entries yet."]
    good, lines = True, [f"The audit chain is intact: {v['entries']:,} entries, {v['erased']:,} with erased details.", f"Last hash: {v['last_hash']}"]
    if expect and not conn.execute("SELECT 1 FROM audit_entries WHERE hash = %s", (expect,)).fetchone():
        good = False
        lines.append("The expected hash is NOT there: entries at the end were removed.")
    first = json.loads(conn.execute("SELECT body FROM audit_entries WHERE seq = 1").fetchone()[0])
    now = {f["name"]: f["sha256"] for f in audit_store.old_files()}
    for old in first.get("old_files") or []:
        if "name" not in old:
            lines.append("The old log files could not be read when this chain began.")
            continue
        same = now.get(old["name"]) == old["sha256"]
        good = good and (same or old["name"] not in now)
        lines.append(f"Old file {old['name']}: " + ("unchanged since this chain began" if same else "not there any more" if old["name"] not in now else "CHANGED since this chain began")
                     + ("" if old["chain_intact"] else f"; its own chain was already broken at line {old['chain_broken_at_line']}") + ".")
    return good, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m audit.verify", description="Check that the audit entries were not tampered with.")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--database", default="analyst_assistant")
    ap.add_argument("--expect", default="", help="the last hash of an earlier check")
    args = ap.parse_args(argv)
    import psycopg
    try:
        password = getpass.getpass(f"Password of {OWNER}: ")
        with psycopg.connect(host=args.host, port=args.port, dbname=args.database, user=OWNER, password=password, connect_timeout=10) as conn:
            good, lines = report(conn, args.expect.strip())
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled. Nothing was checked.")
        return 2
    except psycopg.OperationalError:
        print("Could not connect. Check that PostgreSQL is running, that the database and the role exist, and the password.")
        return 2
    except psycopg.Error as e:
        print(f"The database refused this: {e.diag.message_primary or type(e).__name__}. If the app was just updated, run python -m storage.migrate first.")
        return 2
    print("\n".join(lines))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
