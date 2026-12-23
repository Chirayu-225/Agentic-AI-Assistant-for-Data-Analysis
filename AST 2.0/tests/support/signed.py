"""
signed.py - a signed-in test client, for the tests that call the API.

Every route needs a user. This signs in a test user on a throwaway database and adds that user's signed assertion to each
request that carries the service secret, exactly as the web app does. A request without the secret, or with a wrong one, is
sent as it is, so the tests of those refusals still test them. The product has no switch that turns the sign-in off.

    client = signed.client(api)                  a FastAPI TestClient for one signed-in user
    other = client.another("ben")                the same app, somebody else
    signed.files(api, lambda url: CSV)           every user has the files the function knows
    signed.reset_limits()                        nobody has asked anything in the last hour
    signed.calls_so_far(calls=5)                 what all users together have used of today's AI calls
    signed.worker()                              indexing jobs are done, by a thread of this process, until .end()
    signed.document("asha", "n.txt")             the id of an indexed document of hers (recorded only: no index is built)
"""
from __future__ import annotations

import atexit
import os
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from tests.support import postgres as pg
from tests.support import signing

_db = None
_who: dict = {}


def database():
    """The throwaway database the app uses in this test, made on first use and dropped at the end."""
    global _db
    if _db is None:
        pg.skip_without_postgres()
        context = pg.database()
        _db = context.__enter__()
        os.environ["AST_DATABASE_URL"] = _db.url("ast_app")
        os.environ["AUTH_ASSERTION_SECRET"] = signing.KEY

        def finish():
            from storage import database as app_database
            app_database.close()
            context.__exit__(None, None, None)
        atexit.register(finish)
    return _db


def account(name: str, admin: bool = False) -> tuple[str, str]:
    """(user id, session id) of a test user; the same one each time for the same name. The id is that of the personal workspace too,
    and is handed out as one: str(...) of it is a plain id."""
    db = database()
    if name not in _who:
        from auth import accounts, sessions
        from storage.space import personal
        from storage import database as app_database
        email = f"{name}@example.com"
        with app_database.transaction() as conn:
            done = accounts.sign_in(conn, "google", "test-" + name, name, [accounts.Email(email, True, True)])
            _who[name] = personal(done.user_id), sessions.open_session(conn, done.user_id, "google")
    if admin:
        with db.connect("ast_owner") as conn:
            conn.execute("UPDATE users SET is_admin = true WHERE id = %s", (_who[name][0],))
    return _who[name]


def user_id(name: str = "asha") -> str:
    return account(name)[0]


def document(name: str = "asha", file_name: str = "n.txt") -> str:
    """The id of a ready document of this test user, recorded as the app records one, with an index of one passage.
    Tests that ask about it stand in for the part that reads the index."""
    import hashlib
    import uuid
    from rag import index_files
    from storage import documents
    owner, index_id = user_id(name), uuid.uuid4()
    doc, job = documents.claim(owner, hashlib.sha256(f"{name}/{file_name}".encode()).hexdigest(), file_name, True, here=True)
    index_files.write(f"{doc.id.hex}/{index_id.hex}", ["x"], [[1.0]], owner)
    documents.finish(job, {"chunk_count": 1, "word_count": 1, "char_count": 1, "piiReport": {"risk": "none"}}, [], index_id)
    return str(doc.id)


def worker():
    """A worker inside this process, for tests that start an indexing job and follow it. Real ones in processes of their own:
    tests/support/job_worker.py."""
    from jobs import worker as app_worker
    if not os.environ.get("AST_DATABASE_URL"):         # a program started by a test has its database already
        database()
    app_worker.LOOK_EVERY_S = 0.02
    w = app_worker.Worker()
    atexit.register(w.end)              # before the database goes
    w.start()
    return w


def team(name: str, **roles) -> str:
    """The id of a new team workspace: team("Sales", asha="owner", ben="viewer")."""
    from storage import database as app_database
    first = next(n for n, role in roles.items() if role == "owner")
    with app_database.transaction(user_id(first).person) as conn:
        made = str(conn.execute("SELECT ast_make_workspace(%s)", (name,)).fetchone()[0])
    for who, role in roles.items():
        if who != first:
            put_in(made, who, role)
    return made


def put_in(team_id: str, name: str, role: str | None) -> None:
    """Gives somebody this role in a team, or takes them out (None), past the app."""
    with database().connect("ast_owner") as conn:
        conn.execute("DELETE FROM workspace_members WHERE workspace_id = %s AND user_id = %s", (team_id, user_id(name)))
        if role:
            conn.execute("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (%s, %s, %s)", (team_id, user_id(name), role))


def space(team_id: str, name: str, role: str):
    """That team as the app sees it when this person asks. `role` is what the app believes."""
    from storage.space import Space
    return Space(team_id, user_id(name).person, role)


class SignedClient(TestClient):
    def __init__(self, app, who: tuple[str, str], workspace: str = "", **options):
        from storage.space import personal
        super().__init__(app, **options)
        self.who, self.workspace, self._options = (personal(who[0]), who[1]), workspace, options         # it may have come from another process as text

    def within(self, workspace: str) -> "SignedClient":
        """The same person with another workspace open."""
        return SignedClient(self.app, self.who, workspace, **self._options)

    @property
    def user_id(self) -> str:
        return self.who[0]

    def another(self, name: str, admin: bool = False) -> "SignedClient":
        return SignedClient(self.app, account(name, admin), **self._options)

    def request(self, method, url, *, headers=None, **kw):
        headers = {k.lower(): v for k, v in dict(headers or {}).items()}
        if headers.get("x-service-secret") == signing.SERVICE_SECRET and "x-user-assertion" not in headers:
            user, session = self.who
            if self.workspace:
                headers.setdefault("x-workspace", self.workspace)
            headers["x-user-assertion"] = signing.token(urlsplit(str(url)).path, sub=user, sid=session)
        return super().request(method, url, headers=headers, **kw)


def client(api, name: str = "asha", admin: bool = False, **options) -> SignedClient:
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    return SignedClient(api.app, account(name, admin), **options)


def reset_limits() -> None:
    from security import rate_limiter
    rate_limiter.limiter.reset()
    with database().connect("ast_owner") as conn:
        conn.execute("DELETE FROM request_counts")


def calls_so_far(calls: int = 0, backup: int = 0, failed: int = 0) -> None:
    from llm import llm_provider
    with database().connect("ast_owner") as conn:
        conn.execute("DELETE FROM usage_all")
        conn.execute("INSERT INTO usage_all VALUES (%s, %s, %s, %s)", (llm_provider._today(), calls, backup, failed))


def send_everything() -> None:
    """Every workspace allows the AI, also the backup provider, for files with a lot of personal data. For tests of the masking: what
    the privacy settings hold back would never get there. Those have tests of their own (tests/api/test_privacy_levels.py)."""
    with database().connect("ast_owner") as conn:
        conn.execute("INSERT INTO workspace_policy (workspace_id, backup, high_risk) SELECT id, 'always', 'allow' FROM workspaces "
                     "ON CONFLICT (workspace_id) DO UPDATE SET backup = 'always', high_risk = 'allow'")


def files(api, content_of) -> None:
    """Uploaded files without uploading: content_of(url) is the file's bytes, or None when there is no such file."""
    from jobs import privacy
    privacy._personal_data = lambda *a: "none"          # there is no dataset with a report behind these files
    api.local_store.load = lambda url, owner: content_of(url)
    api.local_store.exists = lambda url, owner: content_of(url) is not None


def audit_entries(db=None) -> list[dict]:
    """Every audit entry so far, as the owner of the tables reads it: body and detail in one dict, the oldest first."""
    import json
    from audit import audit_log
    assert audit_log.flush(20), "the audit entries were not written"
    with (db or database()).connect("ast_owner") as conn:
        rows = conn.execute("SELECT seq, body, detail FROM audit_entries ORDER BY seq").fetchall()
    return [{"seq": seq, **json.loads(body), **(json.loads(detail) if detail else {})} for seq, body, detail in rows]


def audit_text(db=None) -> str:
    """The same as text, one entry on a line, to look for what must not be in it."""
    import json
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in audit_entries(db))
