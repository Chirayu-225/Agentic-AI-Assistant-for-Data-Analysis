"""
test_real_data_guard.py - no test can touch the real logs, document indexes, saved data or settings.

Each check starts a small program the way a test is started, does something forbidden, and expects it to fail.
Run from the "AST 2.0" folder:   python -m tests.architecture.test_real_data_guard
"""
import os
import subprocess
import sys
import tempfile

import tests

ROOT = tests.ROOT
FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def run(code, **extra):
    env = {k: v for k, v in os.environ.items() if k != "AST_TEST_STATE"}
    env.update(PYTHONIOENCODING="utf-8", **extra)
    r = subprocess.run([sys.executable, "-c", "import tests\n" + code], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=180)
    return r.returncode, r.stdout + r.stderr


def main():
    real = [os.path.join(ROOT, d) for d in ("logs", "chroma_data", "data")]
    check("the real folders are the protected ones", all(tests.is_protected(os.path.join(p, "x")) for p in real))
    check("a folder that only starts with the same letters is not", not tests.is_protected(os.path.join(ROOT, "logs_of_a_test")))

    names = ["AUDIT_LOG_PATH", "LLM_USAGE_PATH", "AST_DATA_DIR"]
    out = run("import os, tempfile\nfrom rag import index_files\nfrom storage.space import personal\nfrom audit import audit_log\nfrom llm import llm_provider\n"
              f"paths = [os.environ[n] for n in {names!r}] + [index_files.index_dir(personal('00000000-0000-0000-0000-000000000001')), audit_log.log_path(), llm_provider._usage_path]\n"
              "print(all(p.startswith(tests.STATE) and p.startswith(tests.REAL_TEMP) for p in paths))",
              AUDIT_LOG_PATH=os.path.join(ROOT, "logs", "audit.jsonl"), AST_DATA_DIR=os.path.join(ROOT, "data"))
    check("every path points into the test's own temporary folder, even when the shell names the real one",
          out[0] == 0 and out[1].strip().endswith("True"), out)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as stand_in:    # plays the real folder, so that one is not at risk
        with open(os.path.join(stand_in, "audit.jsonl"), "w") as f:
            f.write("x")
        also = dict(AST_TEST_ALSO_PROTECT=stand_in)
        where = f"p = {stand_in!r}\nimport os\n"
        for label, code in {
            "appending to a real file": "open(os.path.join(p, 'audit.jsonl'), 'a')",
            "reading one": "open(os.path.join(p, 'audit.jsonl'))",
            "creating a folder there": "os.mkdir(os.path.join(p, 'new'))",
            "deleting a file there": "os.remove(os.path.join(p, 'audit.jsonl'))",
            "opening a database there": "import sqlite3; sqlite3.connect(os.path.join(p, 'x.sqlite3'))",
        }.items():
            rc, text = run(where + code, **also)
            check(f"{label} fails the test", rc != 0 and "must not touch real data" in text, (rc, text[-200:]))
        rc, text = run(where + "try:\n    open(os.path.join(p, 'audit.jsonl'), 'a')\nexcept OSError:\n    print('caught')", **also)
        check("it still fails when the test catches the error", rc == 1 and "caught" in text and "touched real data" in text, (rc, text))
        rc, text = run(where + "from audit import audit_log\nos.environ['AUDIT_LOG_PATH'] = os.path.join(p, 'audit.jsonl')\naudit_log.record('x')", **also)
        check("the audit log pointed at a real file fails it, although the log swallows errors", rc == 1 and "touched real data" in text, (rc, text))
        rc, text = run(where + "from tests.support import old_index\nold_index.client(p)", **also)
        check("Chroma opened on a real folder fails it", rc == 1 and "touched real data" in text, (rc, text[-300:]))
        with open(os.path.join(stand_in, "audit.jsonl")) as f:
            check("the stand-in file is unchanged", f.read() == "x")

    rc, text = run("import os\nimport api\nfrom storage import database\n"
                   "print([n for n in ('DATABASE_URL', 'AST_DATABASE_URL', 'GROQ_API_KEY', 'GEMINI_API_KEY') if n in os.environ], "
                   "database.configured())", AST_DATABASE_URL="postgresql://someone@127.0.0.1:9/real",
                   GROQ_API_KEY="planted", GEMINI_API_KEY="planted")
    check("the .env file is not read, and a database or a key of an AI provider in the shell is dropped",
          rc == 0 and text.strip().splitlines()[-1] == "[] False", text[-300:])

    rc, text = run("print('fine')")
    check("an innocent test passes", rc == 0 and "touched" not in text, text)

    r = subprocess.run([sys.executable, "run_tests.py", "test_database_rules"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", timeout=180,
                       env={**os.environ, "AST_PG_BIN": os.path.join(ROOT, "no such folder"), "PYTHONIOENCODING": "utf-8"})
    check("without PostgreSQL's programs the database tests are SKIPPED, with a notice, and not counted as passed",
          "SKIP tests.storage.test_database_rules" in r.stdout and "NOTICE: 1 test module(s) were SKIPPED" in r.stdout
          and "0/1 passed, 1 skipped, 0 failed" in r.stdout, r.stdout + r.stderr[-300:])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
