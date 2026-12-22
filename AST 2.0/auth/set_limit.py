"""
set_limit.py - sets how many AI calls one account may make a day, or puts it back to the default.

    python -m auth.set_limit you@example.com 3
    python -m auth.set_limit you@example.com default
    [--host localhost] [--port 5432] [--database analyst_assistant]

Run it from the "AST 2.0" folder. 0 switches AI calls off for that account. It takes effect with the next call; nothing has
to be restarted. It signs in as ast_owner and asks for that password on the screen: the app's own role may not change this,
so nothing in the web app can either. The password is not stored, printed or logged, and .env is not read.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from typing import Optional

OWNER = "ast_owner"
MOST = 1_000_000


def number(text: str) -> Optional[int]:
    if text.strip().lower() == "default":
        return None
    if not text.strip().isascii() or not text.strip().isdigit() or int(text) > MOST:
        raise argparse.ArgumentTypeError(f"give a whole number from 0 to {MOST}, or the word default")
    return int(text)


def set_limit(conn, email: str, limit: Optional[int]) -> bool:
    """False when no account has this email."""
    return conn.execute("UPDATE users SET daily_call_limit = %s WHERE email = %s", (limit, email.strip().lower())).rowcount == 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m auth.set_limit", description="Set how many AI calls one account may make a day.")
    ap.add_argument("email")
    ap.add_argument("number", type=number, help="calls a day; 0 for none; default for the usual limit")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--database", default="analyst_assistant")
    args = ap.parse_args(argv)
    import psycopg
    try:
        password = getpass.getpass(f"Password of {OWNER}: ")
        with psycopg.connect(host=args.host, port=args.port, dbname=args.database, user=OWNER, password=password,
                             connect_timeout=10) as conn:
            found = set_limit(conn, args.email, args.number)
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
    print("That account has the usual daily limit again." if args.number is None else
          f"That account may now make {args.number} AI call{'' if args.number == 1 else 's'} a day.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
