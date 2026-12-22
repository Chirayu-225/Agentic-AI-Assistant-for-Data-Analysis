"""
test_no_leftovers.py - a test leaves nothing in the temporary folder, however it ends, and removing never follows a link.

Small programs play tests that pass, fail, end at once, are killed, or keep files open. Each makes folders and files the way
the real tests do. All of it happens inside this test's own temporary folder.

Run from the "AST 2.0" folder:   python -m tests.architecture.test_no_leftovers
"""
import os
import subprocess
import sys
import tempfile
import time

import tests
from tests.support import tidy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


MAKE = """import tests, os, sys, tempfile, sqlite3, subprocess
folder = tempfile.mkdtemp(prefix="ast_adv_")
keep = open(os.path.join(folder, "still_open.txt"), "w")                       # Windows refuses to delete an open file
base = sqlite3.connect(os.path.join(tempfile.mkdtemp(), "x.sqlite3")); base.execute("CREATE TABLE t (a)")
handle, name = tempfile.mkstemp()
from audit import audit_log
audit_log.record("x")
child = subprocess.run([sys.executable, "-c", "import tempfile; print(tempfile.mkdtemp())"], capture_output=True, text=True)
print("STATE", tests.STATE, flush=True)
print("IN", all(p.startswith(tests.STATE + os.sep) for p in (folder, name, child.stdout.strip())), flush=True)
"""


def start(ending, temp):
    env = {k: v for k, v in os.environ.items() if k != "AST_TEST_STATE"} | {"PYTHONIOENCODING": "utf-8", "TEMP": temp, "TMP": temp, "TMPDIR": temp}
    return subprocess.Popen([sys.executable, "-c", MAKE + ending], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def empty(folder, seconds=30):
    end = time.monotonic() + seconds
    while os.listdir(folder) and time.monotonic() < end:
        time.sleep(0.1)
    return not os.listdir(folder)


def endings():
    print("== however a test ends ==")
    cases = {"passes": ("", 0), "fails": ("sys.exit(1)", 1), "crashes with an exception": ("raise RuntimeError('x')", 1),
             "ends at once, without its own clean-up": ("os._exit(3)", 3), "is killed": ("import time; time.sleep(120)", None)}
    started = {}
    for label, (ending, code) in cases.items():
        temp = tempfile.mkdtemp()
        started[label] = (start(ending, temp), temp, code)
    for label, (process, temp, code) in started.items():
        state, inside = process.stdout.readline().strip(), process.stdout.readline().strip()
        check(f"a test that {label}: everything it made is in its one folder", state.startswith("STATE " + temp) and inside == "IN True", (state, inside))
        if code is None:
            check("... which is there while it runs", os.path.isdir(state[6:]))
            process.kill()
        process.communicate(timeout=60)
        check("... and gone afterwards", (code is None or process.returncode == code) and empty(temp), (process.returncode, os.listdir(temp)))


def link(target, at):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(target, at)
    else:
        os.symlink(target, at, target_is_directory=True)


def links():
    print("== links ==")
    outside, folder = tempfile.mkdtemp(), tempfile.mkdtemp()
    os.makedirs(os.path.join(outside, "deep"))
    kept = [os.path.join(outside, "keep.txt"), os.path.join(outside, "deep", "keep.txt")]
    for path in kept:
        with open(path, "w") as f:
            f.write("keep")
    os.makedirs(os.path.join(folder, "a", "b"))
    link(outside, os.path.join(folder, "a", "b", "node_modules"))
    link(os.path.join(folder, "nowhere_yet") if os.name != "nt" else outside, os.path.join(folder, "second"))
    read_only = os.path.join(folder, "a", "read_only.txt")
    with open(read_only, "w") as f:
        f.write("x")
    os.chmod(read_only, 0o444)
    check("a folder with links in it is removed", tidy.remove_tree(folder) and not os.path.lexists(folder))
    check("... and what they point to is untouched", all(os.path.isfile(p) for p in kept), os.listdir(outside))
    at = os.path.join(tempfile.mkdtemp(), "link")
    link(outside, at)
    check("a link given as the folder itself is removed as a link", tidy.remove_tree(at) and all(os.path.isfile(p) for p in kept))
    check("a folder that is not there is fine", tidy.remove_tree(at))


def main():
    endings()
    links()
    check("this test's own temporary folder is inside its one folder", tempfile.gettempdir().startswith(tests.STATE + os.sep))
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
