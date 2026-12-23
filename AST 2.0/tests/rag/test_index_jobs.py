"""
test_index_jobs.py - indexing runs as a background job with a stage and an elapsed time, and no request waits for it.

  * starting returns at once; the status shows the stages in order, the passage count and the time; the result is the
    same as /rag/index gives, personal-data report and its audit record included
  * another user and an unknown id get the same answer
  * the same file asked for twice while it runs is one job; a failing job and the time limit end in a plain message
  * asking for the status fills neither the audit log nor the per-address limit
  * the page's own loop (lib/indexProgress.ts): progress, a hiccup, a lost connection, giving up, a changed file

Run from the "AST 2.0" folder:   python -m tests.rag.test_index_jobs     (no model calls, no network)
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time

_TMP = tempfile.mkdtemp(prefix="index_jobs_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(_TMP, "audit.jsonl")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ["RATE_LIMIT_ENABLED"] = "1"

FAIL = []
H = {"x-service-secret": "s3cret-for-tests"}
WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))
TEXT = "\n\n".join(f"Section {i}. Write to asha@example.com. " + "word " * 390 for i in range(3)).encode()

HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
function load(rel) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = { exports: {} };
  new Function("require", "module", "exports", out)((n) => n.startsWith("@/") ? load(n.slice(2) + ".ts") : webRequire(n), mod, mod.exports);
  return mod.exports;
}
const { followIndexing } = load("lib/indexProgress.ts"), View = load("components/IndexProgress.tsx").default;
async function play(answers, opts = {}) {
  let t = 0, n = 0; const seen = [];
  const result = await followIndexing({
    start: async () => opts.start ?? { success: true, jobId: "j" },
    poll: async () => { const a = answers[Math.min(n++, answers.length - 1)]; if (a === "down") throw new Error("down"); return a; },
    onProgress: (p) => seen.push(p.stage), stopped: () => opts.stopAfter !== undefined && n >= opts.stopAfter,
    sleep: async (ms) => { t += ms; }, now: () => t });
  return { result, seen, polls: n };
}
const run = (stage, extra) => ({ success: true, status: "running", stage, elapsed: 1, ...extra });
const wait = (before, worker = true) => ({ success: true, status: "waiting", before, worker, elapsed: 1 });
const html = (progress) => renderToStaticMarkup(React.createElement(View, { progress, elapsed: 3, onCancel: () => {} })).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const done = { success: true, status: "done", stage: "checking", elapsed: 4, result: { success: true, doc_id: "d" } };
(async () => process.stdout.write(JSON.stringify({
  normal: await play([run("reading"), run("embedding", { done: 64, total: 128 }), done]),
  hiccup: await play([run("reading"), "down", { error: "busy" }, run("saving"), done]),
  dead: await play([run("reading"), "down"]),
  lost: await play([{ success: false, status: "lost", error: "Indexing was interrupted." }]),
  interrupted: await play([run("reading"), { success: false, status: "interrupted", documentId: "d1", canIndexAgain: true, error: "Index it again." }]),
  refused: await play([], { start: { success: false, error: "gone" } }),
  endless: await play([run("embedding")]),
  queued: await play([wait(2), wait(1), wait(0), run("reading"), done]),
  noWorker: await play([wait(0, false)]),
  workerBack: await play([...Array(20).fill(wait(0, false)), wait(0), ...Array(20).fill(wait(0, false)), run("saving"), done]),
  longQueue: await play([...Array(500).fill(wait(2)), ...Array(500).fill(wait(1)), ...Array(170).fill(run("embedding")), done]),
  stuck: await play([wait(3)]),
  ready: await play([], { start: { success: true, jobId: "j", result: { success: true, doc_id: "d", reused: true } } }),
  waitingView: html({ stage: "waiting", waiting: { before: 2, worker: true }, elapsed: 3 }),
  nextView: html({ stage: "waiting", waiting: { before: 0, worker: true }, elapsed: 3 }),
  noWorkerView: html({ stage: "waiting", waiting: { before: 0, worker: false }, elapsed: 3 }),
  moved: await play([run("reading")], { stopAfter: 2 }),
  view: renderToStaticMarkup(React.createElement(View, { progress: { stage: "embedding", done: 64, total: 128, elapsed: 3 }, elapsed: 3 })).replace(/<[^>]+>/g, " ").replace(/\s+/g, " "),
})))();
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    import api
    from tests.support import signed
    from jobs import indexing
    from rag import index_deadline, rag_engine as engine
    api.SERVICE_SECRET = "s3cret-for-tests"
    files = {"local://x": TEXT, "local://bad": TEXT + b"bad", "local://slow": TEXT + b"slow"}
    files.update({"local://" + hashlib.sha256(b).hexdigest()[:32]: b for b in list(files.values())})    # as the worker asks for them
    signed.files(api, files.get)
    signed.worker()
    gate = threading.Event()

    class Model:
        def encode(self, batch, **k):
            import numpy as np
            gate.wait(20)
            return np.ones((len(batch), 4)) / 2
    engine.get_embed_model = lambda: Model()
    client = signed.client(api)
    post = lambda path, body, who=client: who.post(path, json=body, headers=H)
    body = {"fileUrl": "local://x", "filename": "a.txt"}
    ask = lambda job, who=client: post("/rag/index/status", {"jobId": job}, who).json()

    def wait_for(job, want, limit=20):
        end = time.time() + limit
        while time.time() < end:
            st = ask(job)
            if want(st):
                return st
            time.sleep(0.02)
        return ask(job)

    print("== one job ==")
    t0 = time.time()
    started = post("/rag/index/start", body).json()
    check("starting returns at once, while the work is still going", started["success"] and time.time() - t0 < 5 and not gate.is_set(), started)
    job = started["jobId"]
    st = wait_for(job, lambda s: s.get("stage") == "embedding")
    check("the status names the stage, the passages and the time", st["status"] == "running" and st["stage"] == "embedding"
          and st["done"] == 0 and st["total"] >= 3 and st["elapsed"] >= 0, st)
    check("the same file asked for again is the same job", post("/rag/index/start", body).json()["jobId"] == job)
    other = ask(job, client.another("ben"))
    check("another user: the same answer as for an unknown id", other == ask("0" * 32) and other["status"] == "lost" and "stage" not in other, other)
    check("no service secret: refused", client.post("/rag/index/status", json={"jobId": job}).status_code == 401)
    gate.set()
    st = wait_for(job, lambda s: s["status"] == "done")
    result = st.get("result") or {}
    check("the finished job carries the whole result", result.get("success") and result["chunk_count"] >= 3 and result["piiReport"]["totalFound"] == 3, str(result)[:300])
    again = post("/rag/index/start", body).json()
    check("started again, it is answered at once from its index", again["result"] == {**result, "reused": True}, again)
    direct = post("/rag/index", body).json()
    check("... the same one /rag/index gives", {k: v for k, v in direct.items() if k != "reused"} == result, str(direct)[:200])
    time.sleep(0.2)
    check("the time stops when the job does", ask(job)["elapsed"] == st["elapsed"])

    print("\n== every stage, in order ==")
    seen = []
    engine.index_document.__globals__["_indexed"].clear()
    index_deadline.run_with_index_deadline(lambda: engine.index_document(TEXT, "b.txt", client.another("ben").user_id), on_stage=lambda s, *_: seen.append(s))
    check("reading, splitting, embedding, saving, checking", list(dict.fromkeys(seen)) == ["reading", "splitting", "embedding", "saving", "checking"], seen)

    print("\n== when it goes wrong ==")
    real, limit = indexing.index_document, index_deadline.INDEX_DEADLINE_S
    indexing.index_document = lambda *a, **k: 1 / 0
    st = wait_for(post("/rag/index/start", {"fileUrl": "local://bad", "filename": "bad.txt"}).json()["jobId"], lambda s: s["status"] == "done")
    check("a failure is a plain message", st["result"]["success"] is False and st["result"]["error"] == "This document could not be indexed. Please try again.", st)
    indexing.index_document, index_deadline.INDEX_DEADLINE_S = (lambda *a, **k: time.sleep(3)), 0.3
    st = wait_for(post("/rag/index/start", {"fileUrl": "local://slow", "filename": "slow.txt"}).json()["jobId"], lambda s: s["status"] == "done", 2.5)
    check("the time limit still ends it, with the same message", {k: v for k, v in (st.get("result") or {}).items() if k not in ("documentId", "canIndexAgain")}
          == {"success": False, "error": index_deadline.TOO_SLOW_MESSAGE} and st["result"]["canIndexAgain"] is True, st)
    indexing.index_document, index_deadline.INDEX_DEADLINE_S = real, limit

    print("\n== limits and records ==")
    log = signed.audit_entries()
    text = json.dumps(log)
    check("the personal-data scan of the job is on record", any(e.get("event") == "pii_scan" for e in log) or "pii_scan" in text)
    check("asking for the status is not", "/rag/index/status" not in json.dumps([e for e in log if "request" == e.get("event")]))
    signed.reset_limits()
    codes = [post("/rag/index/status", {"jobId": "x"}).status_code for _ in range(125)]
    check("a user may ask 120 times a minute, not more", codes.count(200) == 120 and codes[-1] == 429, codes.count(200))

    print("\n== the page ==")
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules")
    else:
        r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=120)
        o = json.loads(r.stdout) if r.returncode == 0 else {}
        check("the page's code runs", bool(o), r.stderr[-800:])
        if o:
            check("progress, then the result", o["normal"]["seen"] == ["reading", "embedding"] and o["normal"]["result"]["doc_id"] == "d", o["normal"])
            check("a short hiccup does not lose the job", o["hiccup"]["result"]["success"] is True, o["hiccup"])
            check("a dead connection ends in a plain message", "connection was lost" in o["dead"]["result"]["error"] and o["dead"]["polls"] == 6, o["dead"])
            check("a job lost in a restart says so", o["lost"]["result"]["error"] == "Indexing was interrupted.", o["lost"])
            check("a job interrupted by a restart: its sentence, its document and a way to index it again", o["interrupted"]["result"]
                  == {"success": False, "error": "Index it again.", "documentId": "d1", "canIndexAgain": True}, o["interrupted"])
            check("a refused start shows its reason", o["refused"]["result"]["error"] == "gone" and o["refused"]["polls"] == 0, o["refused"])
            check("it never waits for ever", o["endless"]["result"]["error"] == index_deadline.TOO_SLOW_MESSAGE and o["endless"]["polls"] == 181, o["endless"]["polls"])
            check("in the queue, then running, then the result", o["queued"]["seen"] == ["waiting"] * 3 + ["reading"] and o["queued"]["result"]["success"], o["queued"])
            check("no worker: it stops asking after 30 s, says so, and offers to look again", o["noWorker"]["polls"] == 31 and "is not running" in o["noWorker"]["result"]["error"]
                  and "stays in the queue" in o["noWorker"]["result"]["error"] and o["noWorker"]["result"]["inQueue"] is True, o["noWorker"])
            check("... unless one is started meanwhile", o["workerBack"]["result"]["success"] is True, o["workerBack"]["result"])
            check("a long queue that moves is waited for: the 180 s begin when the job does", o["longQueue"]["result"]["success"] is True, (o["longQueue"]["result"], o["longQueue"]["polls"]))
            check("a queue that does not move ends after 10 minutes", o["stuck"]["polls"] == 601 and o["stuck"]["result"]["inQueue"] is True, o["stuck"])
            check("a document that is ready is not asked about at all", o["ready"]["polls"] == 0 and o["ready"]["result"]["reused"] is True, o["ready"])
            check("the view in the queue: the place, that the page may be left, and Cancel", all(x in o["waitingView"] for x in ("2 jobs before yours", "You can leave this page", "Cancel")) and "Embedding" not in o["waitingView"]
                  and "Yours is next" in o["nextView"], (o["waitingView"], o["nextView"]))
            check("... and that no worker runs", "is not running" in o["noWorkerView"] and "next" not in o["noWorkerView"], o["noWorkerView"])
            check("choosing another file stops the asking", o["moved"]["result"] is None and o["moved"]["polls"] == 2, o["moved"])
            check("the view: stages, count and time", all(x in o["view"] for x in ("✓ Reading", "✓ Splitting", "● Embedding 64 of 128 passages", "○ Saving", "3 s")), o["view"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
