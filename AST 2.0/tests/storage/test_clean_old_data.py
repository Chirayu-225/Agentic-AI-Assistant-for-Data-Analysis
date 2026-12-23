"""
test_clean_old_data.py - the command that removes data from before accounts.

Only temporary folders and a throwaway PostgreSQL are used. It checks that:
  * without --delete, or without the exact word, nothing at all changes
  * only the known old places are touched: other paths, links and the accounts app's data folder are refused
  * old audit files stay unless asked for, and audit.verify still passes after they are removed
  * the accounts database is never cleaned, a table with other columns stays, and the password is never shown

Run from the "AST 2.0" folder:   python -m tests.storage.test_clean_old_data
"""
import contextlib
import hashlib
import io
import os
import tempfile

from storage import clean_old_data as clean
from tests.support import postgres as pg

FAIL = []
SECRET = "old-db-password-4471"

OLD_DDL = """
CREATE TABLE datasets (dataset_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE dataset_versions (version_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id),
    version_no INTEGER NOT NULL, parent_version_id TEXT REFERENCES dataset_versions(version_id), kind TEXT NOT NULL,
    content_sha256 TEXT NOT NULL, row_count INTEGER, col_count INTEGER, payload_format TEXT NOT NULL, payload BYTEA,
    note TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE (dataset_id, version_no));
CREATE TABLE answers (answer_id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES dataset_versions(version_id),
    session_id TEXT NOT NULL, question TEXT NOT NULL, question_sha256 TEXT NOT NULL, method TEXT NOT NULL,
    verification TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE FUNCTION ast_refuse_change() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'immutable'; END; $$ LANGUAGE plpgsql;
CREATE TRIGGER datasets_immutable_row BEFORE UPDATE OR DELETE ON datasets FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();
INSERT INTO datasets VALUES ('d1', 's1', 'a.csv', 'now');
INSERT INTO dataset_versions VALUES ('v1', 'd1', 1, NULL, 'raw', 'x', 1, 1, 'csv', '\\x61', '', 'now');
INSERT INTO answers VALUES ('a1', 'v1', 's1', 'q', 'x', 'sql', 'none', 'now');
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def snapshot(*roots):
    """Every file under the roots with a hash of its content."""
    out = {}
    for root in roots:
        for folder, _, files in os.walk(root):
            for name in files:
                with open(os.path.join(folder, name), "rb") as f:
                    out[os.path.join(folder, name)] = hashlib.sha256(f.read()).hexdigest()
    return out


def link(target, at):
    """A junction on Windows, a symbolic link elsewhere."""
    os.makedirs(os.path.dirname(at), exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(target, at)
    else:
        os.symlink(target, at, target_is_directory=True)


@contextlib.contextmanager
def machine():
    """A pretend computer: the backend folder, the system temp folder, and a folder that is nobody's business."""
    with tempfile.TemporaryDirectory() as tmp:
        backend, temp, other = (os.path.join(tmp, n) for n in ("backend", "temp", "other"))
        data = os.path.join(backend, "data")
        write(os.path.join(temp, "ast_uploads", "a" * 32 + ".bin"), b"upload")
        write(os.path.join(temp, "ast_uploads", "up_abc.part"), b"half")
        write(os.path.join(temp, "ast_uploads", "my notes.txt"), b"not ours")
        write(os.path.join(temp, "ast_uploads", "sub", "b" * 32 + ".bin"), b"deeper")
        write(os.path.join(backend, "chroma_data", "chroma.sqlite3"), b"index")
        write(os.path.join(backend, "chroma_data", "1234", "data.bin"), b"vectors")
        write(os.path.join(backend, ".cache", "llm_cache.sqlite"), b"replies")
        write(os.path.join(backend, "logs", "audit.jsonl"), b'{"event":"x"}\n')
        write(os.path.join(backend, "logs", "audit.jsonl.1"), b'{"event":"y"}\n')
        write(os.path.join(backend, "logs", "llm_usage.json"), b"{}")
        write(os.path.join(backend, "logs", "chart_redos.json"), b"{}")
        write(os.path.join(data, "users", "u", "uploads", "keep.bin"), b"new app")
        user = os.path.join(data, "users", "00000000-0000-4000-8000-000000000001")
        write(os.path.join(user, "index", "d" * 32, "e" * 32 + ".npy"), b"new vectors")
        write(os.path.join(user, "index", "d" * 32, "e" * 32 + ".json"), b"new passages")
        write(os.path.join(user, "chroma", "chroma.sqlite3"), b"not copied yet")
        write(os.path.join(other, "precious.txt"), b"precious")
        before = os.environ.get("AST_DATA_DIR")
        os.environ["AST_DATA_DIR"] = data
        try:
            yield backend, temp, other, tmp
        finally:
            if before is None:
                os.environ.pop("AST_DATA_DIR", None)
            else:
                os.environ["AST_DATA_DIR"] = before


def command(argv, backend, temp, answer="", **kwargs):
    """(exit code, what it printed, the questions it asked)."""
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return answer

    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = clean.main(argv, backend=backend, temp=temp, ask=ask, **kwargs)
    return code, out.getvalue(), asked


def folders():
    print("== folders ==")
    with machine() as (backend, temp, other, tmp):
        before = snapshot(tmp)
        code, out, asked = command([], backend, temp)
        check("the list changes nothing and asks nothing", code == 0 and not asked and snapshot(tmp) == before, out)
        check("it gives counts and sizes", "2 file(s), 10 bytes" in out and "2 other item(s)" in out and "already gone" not in out, out)
        check("the indexes in the data folder are counted as kept, the new files and the old folders", "document indexes of 1 workspace(s): 2 file(s), 23 bytes" in out
              and "not copied yet of 1 workspace(s): 1 file(s), 14 bytes" in out and out.count("KEPT") == 2, out)
        check("the old audit files are not listed", "audit.jsonl" not in out, out)
        for answer in ("", "delete", "yes", "DELETE it"):
            code, out, asked = command(["--delete"], backend, temp, answer)
            check(f"the answer {answer!r} changes nothing", code == 1 and len(asked) == 1 and snapshot(tmp) == before, out)
        code, out, _ = command(["--delete"], backend, temp, "DELETE")
        gone = sorted(os.path.relpath(p, tmp).replace("\\", "/") for p in set(before) - set(snapshot(tmp)))
        check("exactly the old files go", code == 0 and gone == sorted([
            "temp/ast_uploads/" + "a" * 32 + ".bin", "temp/ast_uploads/up_abc.part", "backend/chroma_data/chroma.sqlite3",
            "backend/chroma_data/1234/data.bin", "backend/.cache/llm_cache.sqlite", "backend/logs/chart_redos.json"]), gone)
        check("the emptied index folder goes too", not os.path.exists(os.path.join(backend, "chroma_data")))
        code, out, asked = command(["--delete"], backend, temp, "DELETE")
        check("a second run says already gone and asks nothing", code == 0 and not asked and "already gone" in out, out)

        before = snapshot(tmp)
        code, out, _ = command(["--include-audit-logs"], backend, temp)
        check("with the option the audit files are listed, and said what follows", "audit.jsonl" in out and "not there any more" in out, out)
        check("... and listing them removes nothing", snapshot(tmp) == before)
        command(["--include-audit-logs", "--delete"], backend, temp, "DELETE")
        left = os.listdir(os.path.join(backend, "logs"))
        check("then they go, and the file the app still reads stays", left == ["llm_usage.json"], left)


def refusals():
    print("== refusals ==")
    with machine() as (backend, temp, other, tmp):
        before = snapshot(other, os.path.join(backend, "data"), os.path.join(backend, "logs"))
        for path in (other, os.path.join(other, "precious.txt"), os.path.join(backend, "data"),
                     os.path.join(backend, "logs", "llm_usage.json"), os.path.join(backend, "chroma_data", "..", "data"),
                     backend, temp):
            why = clean.remove(path, backend, temp)
            check(f"refused: {os.path.relpath(path, tmp)}", "not one of the known old places" in why, why)
        check("... and nothing there changed", snapshot(other, os.path.join(backend, "data"), os.path.join(backend, "logs")) == before)
        check("a path outside its base is refused", clean.refusal(other, backend) != "" and clean.refusal(backend, backend) != "")
        help_text = command_help()
        check("no option takes a folder or a file", not any(w in help_text for w in ("--path", "--dir", "--folder", "--file")), help_text)

    with machine() as (backend, temp, other, tmp):
        import shutil
        chroma = os.path.join(backend, "chroma_data")
        shutil.rmtree(chroma)
        write(os.path.join(other, "chroma.sqlite3"), b"someone else's")
        link(other, chroma)
        before = snapshot(other)
        code, out, _ = command(["--delete"], backend, temp, "DELETE")
        check("a link in place of an old folder is left alone", code == 1 and "link to somewhere else" in out and snapshot(other) == before, out)

    with machine() as (backend, temp, other, tmp):
        link(other, os.path.join(backend, "chroma_data", "inside"))
        before = snapshot(other, os.path.join(backend, "chroma_data", "1234"))
        code, out, _ = command(["--delete"], backend, temp, "DELETE")
        check("a folder with a link inside is left alone", "there is a link inside it" in out
              and snapshot(other, os.path.join(backend, "chroma_data", "1234")) == before, out)

    with machine() as (backend, temp, other, tmp):
        os.environ["AST_DATA_DIR"] = os.path.join(backend, "chroma_data")
        before = snapshot(os.path.join(backend, "chroma_data"))
        code, out, _ = command(["--delete"], backend, temp, "DELETE")
        check("the data folder of the accounts app is never removed, wherever it is",
              "overlaps the data folder" in out and snapshot(os.path.join(backend, "chroma_data")) == before, out)

    with machine() as (backend, temp, other, tmp):
        os.remove(os.path.join(backend, "chroma_data", "chroma.sqlite3"))
        before = snapshot(os.path.join(backend, "chroma_data"))
        code, out, _ = command(["--delete"], backend, temp, "DELETE")
        check("a folder that is not a document index is left alone",
              "does not look like a document index" in out and snapshot(os.path.join(backend, "chroma_data")) == before, out)


def command_help():
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        clean.main(["--help"])
    return out.getvalue()


def audit_after_removal():
    print("== the audit chain afterwards ==")
    from audit import audit_store, verify
    with machine() as (backend, temp, other, tmp), pg.database() as db:
        before = os.environ.get("AUDIT_LOG_PATH")
        os.environ["AUDIT_LOG_PATH"] = os.path.join(backend, "logs", "audit.jsonl")
        try:
            with db.connect("ast_app") as c:
                audit_store._append(c, '{"event":"request","ts":1.0}', None)   # the first entry records the old files
            command(["--include-audit-logs", "--delete"], backend, temp, "DELETE")
            with db.connect("ast_owner") as c:
                good, lines = verify.report(c)
        finally:
            if before is None:
                os.environ.pop("AUDIT_LOG_PATH", None)
            else:
                os.environ["AUDIT_LOG_PATH"] = before
        check("audit.verify still passes and says the old files are not there",
              good and any("audit.jsonl: not there any more" in line for line in lines), lines)


def old_database():
    print("== the old database ==")
    with machine() as (backend, temp, other, tmp), pg.database(migrated=False) as db:
        with db.connect(pg.ADMIN, autocommit=True) as c:
            c.execute(OLD_DDL)
        seen = []

        def connect(**kwargs):
            seen.append(kwargs)
            return db.connect(pg.ADMIN, autocommit=True)

        def run(argv, answer=""):
            return command(["--old-database", "old_ast", *argv], backend, temp, answer,
                           ask_password=lambda prompt: SECRET, connect=connect)

        def tables():
            with db.connect(pg.ADMIN) as c:
                return sorted(r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall())

        files = snapshot(tmp)
        code, out, asked = run([])
        check("the list shows rows and sizes and changes nothing", code == 0 and not asked and "1 row(s)" in out
              and tables() == ["answers", "dataset_versions", "datasets"] and snapshot(tmp) == files, out)
        check("it connects to the named database with the typed password, which is never shown",
              seen[0]["dbname"] == "old_ast" and seen[0]["password"] == SECRET and SECRET not in out, out)
        code, out, _ = run(["--delete"], "no")
        check("the wrong word drops nothing", code == 1 and len(tables()) == 3 and snapshot(tmp) == files, out)

        with db.connect(pg.ADMIN, autocommit=True) as c:
            c.execute("CREATE VIEW mine AS SELECT answer_id FROM answers")
        code, out, _ = run(["--delete"], "DELETE")
        check("if something else uses a table, no table is dropped", code == 2 and "No table was dropped" in out and len(tables()) == 3, out)
        with db.connect(pg.ADMIN, autocommit=True) as c:
            c.execute("DROP VIEW mine")
            c.execute("CREATE TABLE keep_me (id int)")
        code, out, _ = run(["--delete"], "DELETE")
        check("the three old tables are dropped and no other", code == 0 and tables() == ["keep_me"], (tables(), out))
        with db.connect(pg.ADMIN) as c:
            check("so is the function they used", c.execute("SELECT count(*) FROM pg_proc WHERE proname = 'ast_refuse_change'").fetchone()[0] == 0)
        code, out, _ = run(["--delete"], "DELETE")
        check("afterwards they are reported as already gone", "old table answers: already gone" in out and SECRET not in out, out)
        with db.connect(pg.ADMIN, autocommit=True) as c:
            c.execute("CREATE TABLE datasets (session_id text, something_else text)")
        code, out, _ = run(["--delete"], "DELETE")
        check("a table with other columns stays", code == 1 and "LEFT ALONE" in out and tables() == ["datasets", "keep_me"], out)

        code, out, _ = command(["--old-database", clean.NEW_DATABASE, "--delete"], backend, temp, "DELETE",
                               ask_password=lambda p: SECRET, connect=connect)
        check("the accounts database is refused by name, before connecting", code == 2 and "never cleaned" in out, out)

    with machine() as (backend, temp, other, tmp), pg.database() as db:
        files = snapshot(tmp)

        def tables():
            with db.connect(pg.ADMIN) as c:
                return sorted(r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall())

        before = tables()
        code, out, asked = command(["--old-database", "renamed", "--delete"], backend, temp, "DELETE",
                                   ask_password=lambda p: SECRET, connect=lambda **k: db.connect(pg.ADMIN, autocommit=True))
        check("an accounts database under another name is refused too, and nothing at all is removed",
              code == 2 and not asked and tables() == before and snapshot(tmp) == files, out)


def main():
    pg.skip_without_postgres()
    folders()
    refusals()
    audit_after_removal()
    old_database()
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
