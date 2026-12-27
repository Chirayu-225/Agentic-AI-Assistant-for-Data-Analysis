"""
accounts.py - which account a sign-in belongs to (docs/design/login-persistence.md, section 3).

A provider's permanent id identifies a sign-in. Email decides only once, when that id is seen for the first time:

  1. the provider id is known                     -> that account, whatever the emails say now
  2. no verified email                            -> refused, nothing is created
  3. one account has one of the verified emails   -> this sign-in is linked to it
  4. two accounts have them                       -> refused; accounts are never merged
  5. no account has them                          -> a new account, for GitHub only when the main email is verified

Before all of these: one of the verified emails has to be on the list ALLOWED_EMAILS, also for a known account. Without a list
nobody can sign in; "*" instead of a list lets everybody in.

The provider's answer is passed on as it is, verified or not, and judged here: the web app decides nothing.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from typing import Optional

from storage import database, in_use
from storage.space import Person, Place


def start_erasing(person: Person, teams: dict[str, str]) -> bool:
    """From now on every session and sign-in of this account is refused (sessions.check, sign_in). `teams` says for each team that would
    be left without an owner who takes over (a person's id) or "delete". False: a choice is missing, and nothing was changed."""
    teams = {k: v for k, v in teams.items() if (k + v).isprintable()}
    with database.transaction(person) as conn:
        return conn.execute("SELECT ast_begin_erase_user(%s::jsonb)", (json.dumps({str(k).lower(): v for k, v in teams.items()}),)).fetchone()[0] != "choose"


def teams_to_settle(person: Person) -> list[dict]:
    """Those teams, with the members who could take over."""
    with database.transaction(person) as conn:
        return [{"id": str(i), "name": name, "members": others} for i, name, others in conn.execute("SELECT team, name, others FROM ast_teams_to_settle()").fetchall()]


def exists(conn, user_id) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE id = %s", (user_id,)).fetchone() is not None


def audit_actor(conn, user_id) -> Optional[str]:
    row = conn.execute("SELECT audit_actor FROM users WHERE id = %s", (user_id,)).fetchone()
    return str(row[0]) if row else None


def count_sign_ins(conn, user_id) -> int:
    return conn.execute("SELECT count(*) FROM identities WHERE user_id = %s", (user_id,)).fetchone()[0]


def being_erased(conn) -> list[Place]:
    """Accounts (as the place of their personal workspace) and teams whose deletion has begun and whose rows are still there."""
    return [Place(r[0], team=False) for r in conn.execute("SELECT id FROM users WHERE erasing ORDER BY id").fetchall()] \
        + [Place(r[0], team=True) for r in conn.execute("SELECT ast_teams_being_erased()").fetchall()]


def is_there(key: str) -> bool:
    """Whether there is such a user, or such a team. False also while it is being deleted. A personal workspace has the id of its user."""
    with database.transaction() as conn:
        return conn.execute("SELECT coalesce((SELECT NOT erasing FROM users WHERE id = %s), ast_workspace_state(%s) = 'there', false)", (key, key)).fetchone()[0]


in_use.ask_who_is_there(is_there)


def is_known(place: Place) -> bool:
    """Whether this database has the workspace of a folder, also while it is being deleted."""
    with database.transaction() as conn:
        return conn.execute("SELECT ast_workspace_state(%s) IS NOT NULL", (str(place),)).fetchone()[0] if place.team else exists(conn, str(place))


PROVIDERS = {"google": "Google", "github": "GitHub"}
_NOREPLY = "@users.noreply.github.com"        # GitHub's own forwarding addresses: verified, but nobody's mailbox
_LOCK = 7_215_002                              # first sign-ins take turns, see sign_in()


PAUSED = "This account was paused by an administrator. Nothing was deleted. Ask them to resume it."


class SignInRefused(Exception):
    """str(e) is written for the user; `code` is for the web app and the audit log."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Email:
    address: str
    verified: bool
    primary: bool = False


@dataclass(frozen=True)
class SignIn:
    user_id: uuid.UUID
    audit_actor: uuid.UUID
    outcome: str            # "known", "linked" or "created"


def normal_address(address: str) -> Optional[str]:
    """Lower case and nothing else: dots and +tags are part of the address."""
    a = address.strip().lower()
    local, at, domain = a.rpartition("@")
    return a if at and local and "." in domain and len(a) <= 320 and a.isprintable() and not any(c.isspace() for c in a) else None


def verified_addresses(provider: str, emails: list[Email]) -> tuple[list[str], Optional[str]]:
    """(every usable verified address, the main one when it is among them)."""
    found, main = [], None
    for e in emails:
        a = normal_address(e.address)
        if e.verified is not True or a is None or (provider == "github" and a.endswith(_NOREPLY)):
            continue
        if a not in found:
            found.append(a)
        if e.primary is True:
            main = a
    return found, main


def allowed_emails() -> Optional[set[str]]:
    """Who may sign in (ALLOWED_EMAILS, separated by commas). None: it is "*", and everybody may. Not set, empty, or a list in
    which nothing is an address: the set is empty and nobody may."""
    given = os.environ.get("ALLOWED_EMAILS", "").strip()
    if given == "*":
        return None
    return {a for a in map(normal_address, given.split(",")) if a}


def _refuse(code: str, provider: str) -> SignInRefused:
    name = PROVIDERS[provider]
    where = "in GitHub's email settings" if provider == "github" else "with Google"
    return SignInRefused(code, {
        "no_verified_email": f"Your {name} account has no verified email address. Verify one {where}, then sign in again.",
        "main_email_not_verified": f"The main email address of your {name} account is not verified. Verify it {where}, then sign in again.",
        "two_accounts": "These email addresses belong to two different accounts here. Sign in the way you did before.",
        "not_allowed": "This app is open to invited people only, and your email address is not on the list. Ask the person who runs it.",
        "no_list": "Nobody can sign in yet. The person who runs this app has to add the email addresses that may sign in to its settings.",
        "paused": PAUSED,
        "being_deleted": "This account is being deleted. Please try again in a moment.",
    }[code])


def sign_in(conn, provider: str, account_id: str, display_name: str, emails: list[Email]) -> SignIn:
    """Runs in the caller's transaction. The lock makes two first sign-ins at the same moment take turns, so the second one
    finds the account the first one made. The unique index on users.email stands behind it."""
    if provider not in PROVIDERS or not account_id:
        raise ValueError("unknown provider or empty account id")
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
    addresses, main = verified_addresses(provider, emails)
    allowed = allowed_emails()
    if not os.environ.get("ALLOWED_EMAILS", "").strip():
        print("[auth] sign-in refused: ALLOWED_EMAILS is not set. Set it in the backend's settings; see .env.example.", flush=True)
        raise _refuse("no_list", provider)
    if allowed is not None and not allowed.intersection(addresses):
        raise _refuse("not_allowed" if addresses else "no_verified_email", provider)

    known = conn.execute("SELECT u.id, u.audit_actor, u.erasing, u.paused_at FROM identities i JOIN users u ON u.id = i.user_id "
                         "WHERE i.provider = %s AND i.provider_account_id = %s", (provider, account_id)).fetchone()
    if known:
        if known[2]:
            raise _refuse("being_deleted", provider)
        if known[3]:
            raise _refuse("paused", provider)
        conn.execute("UPDATE identities SET email = coalesce(%s, email), verified_emails = %s WHERE provider = %s AND provider_account_id = %s",
                     (main or (addresses[0] if addresses else None), addresses, provider, account_id))
        return SignIn(known[0], known[1], "known")

    if not addresses:
        raise _refuse("no_verified_email", provider)
    matches = conn.execute("SELECT u.id, u.audit_actor, u.erasing, u.paused_at FROM users u WHERE u.email = ANY(%s) OR EXISTS "
                           "(SELECT 1 FROM identities i WHERE i.user_id = u.id AND i.verified_emails && %s)",
                           (addresses, addresses)).fetchall()
    if len(matches) > 1:
        raise _refuse("two_accounts", provider)
    if matches:
        user_id, actor, erasing, paused = matches[0]
        if erasing:
            raise _refuse("being_deleted", provider)
        if paused:
            raise _refuse("paused", provider)
        outcome = "linked"
    else:
        # Google reports a single address, which is the main one.
        main = main or (addresses[0] if provider == "google" else None)
        if main is None:
            raise _refuse("main_email_not_verified", provider)
        user_id, actor = conn.execute("INSERT INTO users (email, display_name) VALUES (%s, %s) RETURNING id, audit_actor",
                                      (main, display_name.strip()[:200])).fetchone()
        outcome = "created"
    conn.execute("INSERT INTO identities (provider, provider_account_id, user_id, email, verified_emails) VALUES (%s, %s, %s, %s, %s)",
                 (provider, account_id, user_id, main or addresses[0], addresses))
    return SignIn(user_id, actor, outcome)
