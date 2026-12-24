"""Run the test scripts under tests/ as modules.   python run_tests.py [name-fragment ...]"""
import concurrent.futures as cf
import contextlib
import os
import socket
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))


def discover(fragments):
    found = []
    for d, _, files in os.walk(os.path.join(ROOT, "tests")):
        for f in sorted(files):
            if f.startswith("test_") and f.endswith(".py"):
                rel = os.path.relpath(os.path.join(d, f), ROOT)[:-3].replace(os.sep, ".")
                if not fragments or any(x in rel for x in fragments):
                    found.append(rel)
    return sorted(found)


# Keys that would let a test reach a real second provider. The suite stubs every model call,
# so a key in the shell must never turn a mocked failure into a live request to Google.
OFFLINE_STRIP = ("GEMINI_API_KEY", "FALLBACK_LLM_API_KEY", "FALLBACK_LLM_BASE_URL")


SKIPPED = 77            # a test that could not run at all: shown as such, never counted as passed


def child_env(base=None):
    env = dict(os.environ if base is None else base, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env.pop("AST_TEST_STATE", None)      # each test makes its own temporary folder (tests/__init__.py)
    for k in OFFLINE_STRIP:
        env.pop(k, None)
    return env


USE_THE_PORTS = ("tests.jobs.test_start", "tests.api.test_several_backends", "tests.web.test_sign_in", "tests.web.test_two_workspaces", "tests.loadtest.test_load_rules", "tests.outside.test_bridge")      # 8100 and 3100: one after the other
_ports = threading.Lock()


def run(module):
    with _ports if module in USE_THE_PORTS else contextlib.nullcontext():
        return run_now(module)


def said_why(out, err):
    """The checks that failed, with what they found. When there are none, the last line: what stopped the test."""
    failed = [ln.strip() for ln in out.splitlines() if ln.lstrip().startswith(("[FAIL]", "FAIL"))]
    return failed or (err.strip() or out.strip()).splitlines()[-1:]


def run_now(module):
    t0 = time.time()
    try:
        # Piped output on Windows defaults to cp1252, which cannot print the rupee sign or check
        # marks the tests print. Force UTF-8 so a console encoding is never a test failure.
        env = child_env()
        r = subprocess.run([sys.executable, "-m", module], cwd=ROOT, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
        ok = None if r.returncode == SKIPPED else r.returncode == 0
        lines = (r.stdout + r.stderr).strip().splitlines()
        tail = [ln for ln in lines if ln.startswith("SKIPPED")][:1] if ok is None else said_why(r.stdout, r.stderr)
    except subprocess.TimeoutExpired:
        ok, tail = False, ["timed out after 300s"]
    return module, ok, time.time() - t0, tail


def real_data():
    """Size and time of every real runtime file. Opening one from a test fails that test at once (tests/__init__.py);
    this also catches native code, which Chroma uses and which that check cannot see."""
    out = {}
    for folder in ("logs", "chroma_data", "data"):
        for d, _, names in os.walk(os.path.join(ROOT, folder)):
            for n in names:
                try:
                    st = os.stat(os.path.join(d, n))
                    out[os.path.relpath(os.path.join(d, n), ROOT)] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
    return out


def app_is_running():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", 8000)) == 0


def leftovers(folder, patience=60):
    """What the tests left in their temporary folder. Each one's helper removes its folder a moment after the test has ended."""
    end = time.time() + patience
    while (names := os.listdir(folder)) and time.time() < end:
        time.sleep(0.2)
    return names


def main(argv):
    mods = discover(argv)
    before, running = real_data(), app_is_running()
    cluster = None
    import tempfile
    from tests.support import postgres      # from here on temporary files go to one folder, for the tests too
    if postgres.available():
        cluster = postgres.Cluster.start()
        os.environ[postgres.SHARED] = str(cluster.port)
    try:
        with cf.ThreadPoolExecutor(max_workers=int(os.environ.get("AST_TEST_WORKERS", "2"))) as pool:
            results = list(pool.map(run, mods))
    finally:
        if cluster:
            cluster.stop()
    word = {True: "PASS ", False: "FAIL ", None: "SKIP "}
    for m, ok, secs, tail in results:
        print(word[ok] + f"{m} ({secs:.1f}s)" + ("" if ok else "  " + (tail[0][:600] if tail else "")))
        for more in tail[1:10] if ok is False else ():
            print("     " + more[:600])
    failed = [m for m, ok, *_ in results if ok is False]
    skipped = [m for m, ok, *_ in results if ok is None]
    after = real_data()
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed and (running or app_is_running()):
        print("\nNOTE: the app is running on port 8000, so it could not be checked whether a test changed real data.")
    elif changed:
        failed.append("real data")
        print("\nFAIL real data changed while the tests ran: " + ", ".join(changed[:5]))
    left = leftovers(tempfile.gettempdir())
    if left:
        failed.append("temporary files")
        print(f"\nFAIL {len(left)} temporary folder(s) or file(s) were not removed: " + ", ".join(sorted(left)[:5]))
    if skipped:
        print(f"\nNOTICE: {len(skipped)} test module(s) were SKIPPED and prove nothing in this run: " + ", ".join(skipped))
    print(f"\n{sum(ok is True for _, ok, *_ in results)}/{len(results)} passed, {len(skipped)} skipped, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
