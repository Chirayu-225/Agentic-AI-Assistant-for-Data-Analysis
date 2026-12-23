"""
test_dataset_jobs.py - Auto-Analyze and the Data Quality Agent as jobs give the same as in a request, for the right person.

The API in this process, a real worker in another one, the real sandbox, and a stand-in at the place where the AI is called.
  * the report and the cleaned data are the same as those of /auto-analyze and /clean/agent, with as many AI calls
  * the page was closed: the result is there when the dataset is opened again, and gone once the data has changed
  * the backend uses the version the worker made, although it had the table before in memory, and so does the audit trail
  * no personal data in what the AI is given; the calls count for the user of the job, and stop at the limit
  * another user cannot see, follow or cancel a job
  * no result is lost by secrets, by a file that is gone or by an error, and what the page then says is plain

Run from the "AST 2.0" folder:   python -m tests.jobs.test_dataset_jobs
"""
import contextlib
import io
import json
import os
import sys
import tempfile

from tests.support import signed, signing

os.environ.update(RATE_LIMIT_ENABLED="0", AST_TEST_AI_LOG=os.path.join(tempfile.mkdtemp(prefix="ast_ai_"), "calls.jsonl"))
from tests.support import fake_ai  # noqa: E402

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
PEOPLE = [("Anahita Quillfeather", "ana.marker@example-mail.com", "9876501234"), ("Boris Vandermolen", "bob.marker@example-mail.com", "9123456780")]
MARKERS = [x for p in PEOPLE for x in p] + ["quillfeather", "vandermolen"]
REGIONS = ("North", "South", "Nrth", "East")


def table(shift=0) -> bytes:
    rows = [f"{n},{PEOPLE[n % 2][0]},{PEOPLE[n % 2][1]},{PEOPLE[n % 2][2]},{REGIONS[n % 4]},{n * 5 + shift}" for n in range(1, 41)]
    return ("order_id,customer_name,email,phone,region,amount\n" + "\n".join(rows) + "\n").encode()


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def send(who, path, body=None, method=None):
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method or ("GET" if body is None else "POST"), path, headers=H, **({} if body is None else {"json": body})).json()


def file_of(who, data: bytes, name: str) -> dict:
    return {"fileUrl": who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"], "filename": name}


def ended(who, job: str, seconds=90) -> dict:
    from tests.jobs.test_worker import until
    until(lambda: send(who, "/jobs/status", {"jobId": job}).get("status") not in ("waiting", "running"), seconds)
    return send(who, "/jobs/status", {"jobId": job})


def start_api():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    fake_ai.install()
    return api


def main():
    from tests.jobs.test_worker import Process
    db = signed.database()
    api = start_api()
    from storage import datasets, versions
    asha = signed.client(api)
    ben, cleo = asha.another("ben"), asha.another("cleo")
    signed.send_everything()
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *p: root.execute(sql, p).fetchall()
    used = lambda who: (rows("SELECT calls FROM usage_daily WHERE user_id = %s", who.user_id) or [(0,)])[0][0]
    worker = Process()

    print("== the same report ==")
    here = file_of(ben, table(), "orders.csv")
    there = file_of(asha, table(), "orders.csv")
    plain = send(ben, "/auto-analyze", here)
    asked_here = len(fake_ai.calls())
    check("(the route in the request works, with the stand-in)", plain["success"] and plain["insights"] and plain["charts"], plain)
    out = send(asha, "/auto-analyze/start", there)
    check("the start answers at once with an id only", set(out) == {"success", "jobId"} and out["success"], out)
    first = ended(asha, out["jobId"])
    check("(the worker has done it)", first["status"] == "done", (first, worker.log[-5:]))
    fields = ("success", "filename", "droppedUnverified", "insights", "charts")
    kept = send(ben, f"/results/{send(ben, '/results')['items'][0]['id']}")["response"]
    check("a worker's report is the same as the one in a request", {k: first["result"].get(k) for k in fields} == {k: kept.get(k) for k in fields}, (first["result"], kept))
    check("... with the same findings, charts and numbers as the page got there", [f["finding"] for f in plain["insights"]] == [f["finding"] for f in first["result"]["insights"]] and [c["resultData"] for c in plain["charts"]] == [c["resultData"] for c in first["result"]["charts"]])
    calls = fake_ai.calls()
    check("... with as many AI calls, made by the worker", len(calls) - asked_here == asked_here and {c["pid"] for c in calls[asked_here:]}.isdisjoint({os.getpid()}), (len(calls), asked_here))
    check("... which count for its user, and for nobody else", used(asha) == asked_here == used(ben) and used(cleo) == 0, (used(asha), used(ben), asked_here))
    listed = send(asha, "/results")["items"]
    check("the report is in the history once, and the job points to it", [i["id"] for i in listed] == [first["result"]["saved"]["id"]], listed)

    print("\n== the page was closed ==")
    again = send(asha, "/jobs/latest", there)["jobs"]
    check("the dataset is opened again: the report is there, with its time", again["auto_analyze"]["result"] == first["result"] and again["auto_analyze"]["endedAt"], again)
    check("... and the same for a follow-up asked since", send(asha, "/auto-analyze/follow-up", {**there, "reportId": first["result"]["saved"]["id"], "finding": "x", "question": "Why?", "evidence": "", "code": ""}) is not None)
    asked = len(fake_ai.calls())
    send(asha, "/jobs/latest", there), send(asha, "/jobs/status", {"jobId": out["jobId"]})
    check("asking for it calls no AI", len(fake_ai.calls()) == asked)

    print("\n== somebody else ==")
    unknown = send(ben, "/jobs/status", {"jobId": "0" * 32})
    check("Ben gets the answer for an id that never existed", send(ben, "/jobs/status", {"jobId": out["jobId"]}) == unknown == send(ben, "/jobs/status", {"jobId": "?"}) and unknown["success"] is False, unknown)
    hers = file_of(asha, table(2), "hers.csv")              # the same file would be his own: he has uploaded it too
    check("... also when he cancels it, or asks with her file", send(ben, "/jobs/cancel", {"jobId": out["jobId"]}) == send(ben, "/jobs/cancel", {"jobId": "0" * 32})
          and send(ben, "/jobs/latest", hers).get("jobs") is None and send(ben, "/auto-analyze/start", hers)["success"] is False and send(ben, "/clean/agent/start", hers)["success"] is False)

    print("\n== the same cleaned data ==")
    sums = {"query": "amount sold in each region"}
    send(asha, "/clean", there), send(asha, "/clean/audit", {**there, "scope": "agent"})                     # the backend has the tables of before in memory
    trail_before = send(asha, "/clean/audit", {**there, "scope": "agent"})
    plain = send(ben, "/clean/agent", here)
    job = send(asha, "/clean/agent/start", there)["jobId"]
    second = ended(asha, job)
    check("(both have applied a fix)", plain.get("applied") and second.get("result", {}).get("applied"), (plain, second, worker.log[-5:]))
    for answer in (plain, second["result"]):            # its lines about identifiers come in no fixed order
        answer["ruleLog"] = sorted(answer["ruleLog"])
    differ = [k for k in plain if k not in ("elapsed", "durationMs") and plain[k] != second["result"].get(k)]
    check("the agent's report is the same as in a request", not differ and set(plain) == set(second["result"]), (differ, {k: (plain[k], second["result"].get(k)) for k in differ}))
    of = lambda who: next(d for d in datasets.list_all(who.user_id)[0] if d.name == "orders.csv")
    now = [versions.current(w.user_id, of(w).id) for w in (asha, ben)]
    check("... and so is the data, as the same version", now[0].number == now[1].number > 1 and versions.load(asha.user_id, now[0]).equals(versions.load(ben.user_id, now[1])), now)
    from storage import working_table
    held = working_table.get(asha.user_id, working_table.key(there["fileUrl"], of(asha).id))
    check("the backend goes on with the version the worker made", held is not None and "is_large" in held.cleaned_df.columns , held and list(held.cleaned_df.columns))
    trail = [send(w, "/clean/audit", {**f, "scope": "agent"}) for w, f in ((asha, there), (ben, here))]
    for t in (*trail, trail_before):
        t["summary"].pop("builtAt")             # the second in which it was put together, which can be another one for each
    check("... and so does the audit trail", trail[0] == trail[1] and trail[0] != trail_before, trail[0])
    latest = send(asha, "/jobs/latest", there)["jobs"]
    latest["clean_agent"]["result"]["ruleLog"].sort()
    check("opened again: the agent's report is there; the older analysis is not, because the data has changed", set(latest) == {"clean_agent"} and latest["clean_agent"]["result"] == second["result"], latest.keys())
    check("... it stays in the history", len(send(asha, "/results")["items"]) == 1)
    table_now = held.cleaned_df.copy()
    working_table.put(asha.user_id, working_table.key(there["fileUrl"], of(asha).id), "orders.csv", b"", table_now.head(30), "fill")
    check("changed once more: the agent's report is not shown for other data", send(asha, "/jobs/latest", there)["jobs"] == {})
    old, name = held.cleaned_df.copy(), working_table.key(there["fileUrl"], of(asha).id)
    newer = versions.add(asha.user_id, of(asha).id, old.head(7), "agent")               # as the worker does it: this process is not told
    check("a worker makes a version while the backend has an older one in memory: the newer one counts", len(working_table.get(asha.user_id, name).cleaned_df) == 7 and working_table.get(asha.user_id, name).version == str(newer))

    print("\n== personal data, and the limit ==")
    check("(there were calls of both kinds)", any("Defects to fix" in c["prompt"] for c in fake_ai.calls()) and any("planning an analysis" in c["prompt"] for c in fake_ai.calls()))
    check("no name, address or number reached the AI", fake_ai.leaks(MARKERS) == [], fake_ai.leaks(MARKERS))
    said = "".join(worker.log)
    check("... nor the worker's own log, and no file name either", not [m for m in MARKERS + ["orders.csv"] if m in said], said[-500:])
    from auth import usage
    limited = file_of(cleo, table(3), "limited.csv")
    root.execute("UPDATE users SET daily_call_limit = 1 WHERE id = %s", (cleo.user_id,))
    asked = len(fake_ai.calls())
    out = ended(cleo, send(cleo, "/auto-analyze/start", limited)["jobId"])
    check("a limit of one call: one is made, and the page says why there is no more", len(fake_ai.calls()) == asked + 1 and used(cleo) == 1 and "today's 1 AI call" in json.dumps(out), out)
    root.execute("UPDATE users SET daily_call_limit = NULL WHERE id = %s", (cleo.user_id,))

    print("\n== when it cannot be done ==")
    from storage import job_queue, local_store
    gone = file_of(cleo, table(9), "gone.csv")
    worker.end()
    job = send(cleo, "/auto-analyze/start", gone)["jobId"]
    st = send(cleo, "/jobs/status", {"jobId": job})
    check("no worker runs: the page is told", (st["status"], st["before"], st["worker"]) == ("waiting", 0, False), st)
    os.remove(local_store._path_for(gone["fileUrl"], cleo.user_id))
    worker = Process()
    out = ended(cleo, job)
    check("its file is gone: a plain sentence, no AI call", out["result"]["success"] is False and "upload it again" in out["result"]["error"], out)
    from jobs import dataset_jobs
    third = file_of(cleo, table(11), "third.csv")
    worker.end()
    real = dataset_jobs.run_auto_analyze

    def breaks(*a, **k):
        raise RuntimeError(r"boom in C:\secret\place.py")
    dataset_jobs.run_auto_analyze = breaks
    from jobs import worker as app_worker
    job = send(cleo, "/auto-analyze/start", third)["jobId"]
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        app_worker.do(job_queue.take(job_queue.LONG))
    out = send(cleo, "/jobs/status", {"jobId": job})
    check("an error of ours: a plain sentence without a trace, and the job is over", out["result"] == {"success": False, "error": dataset_jobs.FAILED} and "boom" not in printed.getvalue(), (out, printed.getvalue()))
    key = "gsk_" + "a1B2c3D4" * 5
    dataset_jobs.run_auto_analyze = real
    kept = dataset_jobs.run_cleaning_agent
    dataset_jobs.run_cleaning_agent = lambda *a, **k: {"success": True, "message": f"used {key}", "applied": False}
    job = send(cleo, "/clean/agent/start", third)["jobId"]
    with contextlib.redirect_stdout(io.StringIO()):
        app_worker.do(job_queue.take(job_queue.LONG))
    out = send(cleo, "/jobs/status", {"jobId": job})
    check("a secret in an answer is not kept", out["result"]["success"] and key not in json.dumps(out), out)
    dataset_jobs.run_cleaning_agent = kept
    words = send(asha, "/my-activity")
    check("My activity says it in plain words", "Started Auto-Analyze" in json.dumps(words) and "Started the Data Quality Agent" in json.dumps(words) and "/jobs/" not in json.dumps(words), words)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.stdout.flush()
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
