"""
Importing this package keeps a test away from real data. `python -m tests.x.y` imports it before the test itself, whether
the test is run alone or by run_tests.py, and so do the worker processes a test starts.

  * the audit log, call counter and the folder with every user's files and indexes all point into a temporary folder
  * the developer's .env is not read, and a database or a key of an AI provider that is set in the shell is dropped: a test must
    never reach the real database or a real model
  * every temporary file and folder of the test, and of the programs it starts, is made inside that one folder, and the folder
    is removed when the test's process has ended, also after a failure or a kill (tests/support/tidy.py)
  * opening anything in the real folders raises PermissionError, and the test fails even if it caught that error

tests/architecture/test_real_data_guard.py proves each of these, test_no_leftovers.py the one about temporary folders.
"""
import atexit
import os
import sys
import tempfile

from tests.support import tidy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_TEMP = os.environ.setdefault("AST_TEST_REAL_TEMP", tempfile.gettempdir())     # a program started by a test sees another one
PROTECTED = [os.path.join(ROOT, "logs"), os.path.join(ROOT, "chroma_data"), os.path.join(ROOT, "data"),
             os.path.join(REAL_TEMP, "ast_uploads")]
PROTECTED += [p for p in os.environ.get("AST_TEST_ALSO_PROTECT", "").split(os.pathsep) if p]    # for the guard's own test
_PREFIXES = tuple(os.path.normcase(os.path.abspath(p)) for p in PROTECTED)
REAL_DATABASES = ("AST_DATABASE_URL", "DATABASE_URL")      # the second one is the store used before there were accounts
AI_KEYS = ("GROQ_API_KEY", "GEMINI_API_KEY", "FALLBACK_LLM_API_KEY", "FALLBACK_LLM_BASE_URL")      # one in the shell would let a test reach a real model

_owner = "AST_TEST_STATE" not in os.environ        # a worker or a nested test shares the folder of the test that started it
if _owner:
    STATE = os.environ["AST_TEST_STATE"] = tempfile.mkdtemp(prefix="ast_test_")
    _tidy = tidy.remove_after_me(STATE)            # kept: its pipe has to stay open as long as this process lives
    tempfile.tempdir = os.path.join(STATE, "t")
    os.mkdir(tempfile.tempdir)
    os.environ.update(TEMP=tempfile.tempdir, TMP=tempfile.tempdir, TMPDIR=tempfile.tempdir)
    os.environ.update(AUDIT_LOG_PATH=os.path.join(STATE, "audit.jsonl"), LLM_USAGE_PATH=os.path.join(STATE, "llm_usage.json"),
                      AST_DATA_DIR=os.path.join(STATE, "data"))
    for _name in (*REAL_DATABASES, *AI_KEYS):
        os.environ.pop(_name, None)
    # Without a list nobody can sign in. The tests make their own accounts, so they say that everybody may.
    os.environ["ALLOWED_EMAILS"] = "*"
STATE = os.environ["AST_TEST_STATE"]
_REPORT = os.path.join(STATE, "touched_real_data.txt")

try:
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False
except ImportError:
    pass


def is_protected(path) -> bool:
    try:
        full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
    except (TypeError, ValueError):
        return False                                # a file descriptor, not a path
    return any(full == p or full.startswith(p + os.sep) for p in _PREFIXES)


def _report(what: str) -> None:
    with open(_REPORT, "a", encoding="utf-8") as f:
        f.write(what + "\n")


def _hook(event, args):
    if event in ("open", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "shutil.rmtree", "sqlite3.connect") and args \
            and not isinstance(args[0], int) and is_protected(args[0]):
        _report(f"{event}: {args[0]}")
        raise PermissionError(f"a test must not touch real data: {args[0]}")


sys.addaudithook(_hook)


def _finish():
    # Chroma opens its files in native code, which raises no event here: look at which folders it was given instead.
    shared = sys.modules.get("chromadb.api.shared_system_client")
    for folder in list(getattr(getattr(shared, "SharedSystemClient", None), "_identifier_to_system", {}) or {}):
        if is_protected(folder):
            _report(f"chroma: {folder}")
    touched = ""
    if os.path.exists(_REPORT):
        with open(_REPORT, encoding="utf-8") as f:
            touched = f.read().strip()
    if touched:
        print("FAIL - this test touched real data:\n" + touched, flush=True)
        sys.stderr.flush()
        os._exit(1)


atexit.register(_finish)
