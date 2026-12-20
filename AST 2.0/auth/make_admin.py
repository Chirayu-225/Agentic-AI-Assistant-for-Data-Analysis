"""
make_admin.py - lets one account see /admin/stats (totals only, never anyone's data), or takes that back.

    python -m auth.make_admin you@example.com [--remove] [--host localhost] [--port 5432] [--database analyst_assistant]

Run it from the "AST 2.0" folder. It signs in as ast_owner and asks for that password on the screen: the app's own role may
not change this, so nothing in the web app can either. The password is not stored, printed or logged, and .env is not read.
"""
from __future__ import annotations

import argparse
import getpass
import sys

OWNER = "ast_owner"


def set_admin(conn, email: str, on: bool) -> bool:
    """False when no account has this email."""
    return conn.execute("UPDATE users SET is_admin = %s WHERE email = %s", (on, email.strip().lower())).rowcount == 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m auth.make_admin", description="Let one account see the service's totals.")
    ap.add_argument("email")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--database", default="analyst_assistant")
    args = ap.parse_args(argv)
    import psycopg
    try:
        password = getpass.getpass(f"Password of {OWNER}: ")
        with psycopg.connect(host=args.host, port=args.port, dbname=args.database, user=OWNER, password=password,
                             connect_timeout=10) as conn:
            found = set_admin(conn, args.email, not args.remove)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled. Nothing was changed.")
        return 1
    except psycopg.OperationalError:
        print("Could not connect. Check that PostgreSQL is running, that the database and the role exist, and the password.")
        return 1
    except psycopg.Error as e:
        print(f"The database refused this: {e.diag.message_primary or type(e).__name__}")
        return 1
    if not found:
        print("No account has that email address. Sign in once in the web app first.")
        return 1
    print("That account is no longer an administrator." if args.remove else "That account is now an administrator.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
