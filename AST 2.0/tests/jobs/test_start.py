"""
test_start.py - the start command (start.py): one command starts the backend and a worker, and none of the two is left behind.

  * both run: the backend answers on its port, and a document put into the queue is indexed. The library of the real model
    loads in a worker that was started this way: Windows once kept it from loading
  * a worker that stops by itself is started again
  * told to end (Ctrl+C or Ctrl+Break): both end
  * the start command itself is killed: the worker notices and ends
  * without a database the worker says what is missing and is not started again and again

It uses port 8100. Run from the "AST 2.0" folder:   python -m tests.jobs.test_start
"""
import hashlib
import os
import signal
import socket
import subprocess
import sys
import urllib.request

import start
from tests import ROOT
from tests.jobs.test_worker import Process, check, until
from tests.support import signed

PORT = 8100
STARTED = []
FAIL = __import__("tests.jobs.test_worker", fromlist=["FAIL"]).FAIL


class Start(Process):
    def __init__(self, env=None):
        real, kept = subprocess.Popen, dict(os.environ)
        os.environ.update({"AST_TEST_LIBRARY": "1", **(env or {})})
        subprocess.Popen = lambda *a, **k: real(*a, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0), **k)
        try:
            super().__init__(module="tests.support.start_app", args=("--port", str(PORT)))
            STARTED.append(self.p)
        finally:
            subprocess.Popen = real
            os.environ.clear(), os.environ.update(kept)


def answers():
    try:
        return urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2).status == 200
    except OSError:
        return False


def port_is_free():
    try:
        start._open_port(PORT).close()
        return True
    except OSError:
        return False


def main():
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print(f"SKIPPED: something is using port {PORT}")
            raise SystemExit(77)
    signed.database()
    asha = signed.user_id("asha")
    from storage import documents, job_queue, local_store
    text = b"A leaflet about boats. " * 30

    def queue(name):
        folder, sha = local_store.upload_dir(asha), hashlib.sha256(text + name.encode()).hexdigest()
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, local_store.content_id(sha) + ".bin"), "wb") as f:
            f.write(text + name.encode())
        return documents.claim(asha, sha, name, False)[0].id
    # A new worker loads the library of the model first, which takes half a minute on a busy computer. One that hangs never ends.
    ready = lambda doc: until(lambda: documents.get(asha, doc).status == "ready", 120)

    # The backends and the worker end one after the other, in any order: all of them, and the port can be used again.
    all_gone = lambda: until(lambda: not job_queue.worker_is_running() and not answers() and port_is_free(), 20)

    print("== one command starts both ==")
    app = Start({"ALLOWED_EMAILS": ""})
    check("the backend answers", until(answers, 60), app.log[-10:])
    check("without a list of the people who may sign in, it says that nobody can", app.said("so nobody can sign in", 10), app.log[-10:])
    check("a worker runs, and indexes what is in the queue", until(job_queue.worker_is_running, 60) and ready(queue("one.txt")), app.log[-10:])

    print("\n== the worker stops by itself ==")
    number = next(int(line.split()[1]) for line in app.log if line.startswith("PROCESS "))
    os.kill(number, signal.SIGTERM)
    check("it is started again", app.said("started again in") and until(lambda: sum(line.startswith("PROCESS ") for line in app.log) == 2, 60), app.log[-10:])
    check("... while the backend answers", answers(), app.log[-10:])
    check("... and the new one indexes what is in the queue", ready(queue("two.txt")), app.log[-10:])

    print("\n== the end ==")
    app.p.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGINT))
    app.p.wait(40)
    check("told to end: both are gone", all_gone(), app.log[-10:])
    app = Start({"ALLOWED_EMAILS": "asha@example.com"})
    check("(started again)", until(lambda: answers() and job_queue.worker_is_running(), 60), app.log[-10:])
    check("with a list it does not say that", not any("ALLOWED_EMAILS" in line for line in app.log), app.log[-10:])
    app.kill()
    check("the start command is killed: the backends and the worker end too, and the port is free", all_gone(), app.log[-10:])

    print("\n== no database ==")
    app = Start({"AST_DATABASE_URL": ""})
    check("the backend starts, the worker says what is missing", until(answers, 60) and app.said("there is no queue to work on"), app.log[-10:])
    check("open to everybody with *, and it says so", app.said("ALLOWED_EMAILS is *", 10), app.log[-10:])
    app.kill()
    check("... once", sum("no queue to work on" in line for line in app.log) == 1 and not any("started again" in line for line in app.log), app.log[-10:])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    try:
        main()
    finally:                            # also after a failure: nothing may keep the port
        for p in STARTED:
            p.kill()
