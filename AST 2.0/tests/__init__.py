"""
Importing this package keeps a test away from real data. `python -m tests.x.y` imports it before the test itself, whether
the test is run alone or by run_tests.py, and so do the worker processes a test starts.

  * the audit log, call counter, chart counts, uploads and Chroma folder all point into a temporary folder
  * the developer's .env is not read: a test must never reach the real database or a real model key through it
  * opening anything in the real folders raises PermissionError, and the test fails even if it caught that error

tests/architecture/test_real_data_guard.py proves each of these.
"""
import atexit
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTECTED = [os.path.join(ROOT, "logs"), os.path.join(ROOT, "chroma_data"), os.path.join(ROOT, "data"),
             os.path.join(tempfile.gettempdir(), "ast_uploads")]
PROTECTED += [p for p in os.environ.get("AST_TEST_ALSO_PROTECT", "").split(os.pathsep) if p]    # for the guard's own test
_PREFIXES = tuple(os.path.normcase(os.path.abspath(p)) for p in PROTECTED)
REAL_DATABASES = ("DATABASE_URL", "AST_DATABASE_URL", "AST_DATASET_DB")

_owner = "AST_TEST_STATE" not in os.environ        # a worker or a nested test shares the folder of the test that started it
if _owner:
    STATE = os.environ["AST_TEST_STATE"] = tempfile.mkdtemp(prefix="ast_test_")
    os.environ.update(AUDIT_LOG_PATH=os.path.join(STATE, "audit.jsonl"), LLM_USAGE_PATH=os.path.join(STATE, "llm_usage.json"),
                      CHART_REDO_PATH=os.path.join(STATE, "chart_redos.json"), LOCAL_UPLOAD_DIR=os.path.join(STATE, "uploads"),
                      CHROMA_PERSIST_DIR=os.path.join(STATE, "chroma"))
    for _name in REAL_DATABASES:
        os.environ.pop(_name, None)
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
    if _owner:
        shutil.rmtree(STATE, ignore_errors=True)
    if touched:
        print("FAIL - this test touched real data:\n" + touched, flush=True)
        sys.stderr.flush()
        os._exit(1)


atexit.register(_finish)
