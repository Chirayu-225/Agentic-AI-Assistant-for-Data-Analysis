"""
test_long_job_page.py - what the page does and says while the worker runs Auto-Analyze or the Data Quality Agent.

The page's own code (lib/jobProgress.ts, components/LongJobProgress.tsx) in Node, with answers of the server played to it.
Run from the "AST 2.0" folder:   python -m tests.frontend.test_long_job_page
"""
import json
import os
import re
import shutil
import subprocess

FAIL = []
WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))
HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
function load(rel) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = { exports: {} };
  const find = (n) => load(n.slice(2) + (fs.existsSync(path.join(web, n.slice(2) + ".ts")) ? ".ts" : ".tsx"));
  new Function("require", "module", "exports", out)((n) => n.startsWith("@/") ? find(n) : webRequire(n), mod, mod.exports);
  return mod.exports;
}
const { followJob } = load("lib/jobProgress.ts"), { default: View, LongJobTrouble } = load("components/LongJobProgress.tsx");
async function play(answers, opts = {}) {
  let t = 0, n = 0; const seen = [];
  const end = await followJob({
    start: async () => opts.start ?? { success: true, jobId: "j" },
    poll: async () => { const a = answers[Math.min(n++, answers.length - 1)]; if (a === "down") throw new Error("down"); return a; },
    onProgress: (p) => seen.push(p.stage + p.aiCalls), stopped: () => opts.stopAfter !== undefined && n >= opts.stopAfter,
    sleep: async (ms) => { t += ms; }, now: () => t });
  return { end, seen, polls: n, seconds: t / 1000 };
}
const run = (stage, aiCalls) => ({ success: true, status: "running", stage, elapsed: 1, ...(aiCalls ? { aiCalls } : {}) });
const wait = (before, worker = true) => ({ success: true, status: "waiting", before, worker, elapsed: 1 });
const done = { success: true, status: "done", result: { success: true, n: 7 } };
const words = (el) => renderToStaticMarkup(el).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const view = (progress) => words(React.createElement(View, { title: "Auto-Analyze", progress, onCancel: () => {} }));
(async () => process.stdout.write(JSON.stringify({
  normal: await play([wait(1), run("reading"), run("working", 1), run("working", 2), run("finishing"), done]),
  failed: await play([{ success: true, status: "done", result: { success: false, error: "plain" } }]),
  interrupted: await play([run("working", 2), { success: false, status: "interrupted", canRunAgain: true, error: "It was interrupted." }]),
  refused: await play([], { start: { success: false, error: "Too many." } }),
  noWorker: await play([wait(0, false)]),
  hiccup: await play([run("reading"), "down", { error: "busy" }, done]),
  dead: await play(["down"]),
  endless: await play([run("working", 3)]),
  longQueue: await play([...Array(250).fill(wait(2)), ...Array(250).fill(wait(1)), ...Array(150).fill(run("working", 1)), done]),
  moved: await play([run("reading")], { stopAfter: 2 }),
  views: { starting: view(null), waiting: view({ stage: "waiting", waiting: { before: 1, worker: true }, aiCalls: 0, elapsed: 2 }),
    noWorker: view({ stage: "waiting", waiting: { before: 0, worker: false }, aiCalls: 0, elapsed: 2 }), one: view({ stage: "working", aiCalls: 1, elapsed: 9.4 }),
    working: view({ stage: "working", aiCalls: 4, elapsed: 12.6 }), finishing: view({ stage: "finishing", aiCalls: 0, elapsed: 20 }) },
  again: words(React.createElement(LongJobTrouble, { trouble: { message: "It was interrupted.", next: "run" }, onRun: () => {} })),
  check: words(React.createElement(LongJobTrouble, { trouble: { message: "In the queue.", next: "check" }, onRun: () => {} })),
})))();
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules")
        return
    r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=120)
    o = json.loads(r.stdout) if r.returncode == 0 else {}
    check("the page's code runs", bool(o), r.stderr[-800:])
    if o:
        check("queue, stages, number of AI calls, result", o["normal"]["seen"] == ["waiting0", "reading0", "working1", "working2", "finishing0"] and o["normal"]["end"] == {"result": {"success": True, "n": 7}}, o["normal"])
        check("what could not be done is a result with its sentence", o["failed"]["end"]["result"]["error"] == "plain", o["failed"])
        check("interrupted: its sentence, and it is not run again by itself", o["interrupted"]["end"] == {"message": "It was interrupted.", "next": "run"} and o["interrupted"]["polls"] == 2, o["interrupted"])
        check("a refused start shows its reason", o["refused"]["end"]["message"] == "Too many." and o["refused"]["polls"] == 0, o["refused"])
        check("no worker: after 30 s it stops asking, says so, and offers to look again", o["noWorker"]["seconds"] == 30 and o["noWorker"]["end"]["next"] == "check" and "is not running" in o["noWorker"]["end"]["message"], o["noWorker"])
        check("a short hiccup does not lose it", "result" in o["hiccup"]["end"], o["hiccup"])
        check("a dead connection ends in a plain message", "connection was lost" in o["dead"]["end"]["message"] and o["dead"]["polls"] == 5, o["dead"])
        check("it never waits for ever", o["endless"]["seconds"] == 330 and o["endless"]["end"]["next"] == "check", o["endless"]["seconds"])
        check("a long queue that moves is waited for", "result" in o["longQueue"]["end"], o["longQueue"]["end"])
        check("another file: the asking stops", o["moved"]["end"] is None and o["moved"]["polls"] == 2, o["moved"])
        v = o["views"]
        check("waiting: the place, that the page may be closed, Cancel", all(x in v["waiting"] for x in ("1 job before yours", "You can close this page", "Cancel")), v["waiting"])
        check("no worker: said at once, without the promise", "is not running" in v["noWorker"] and "You can close" not in v["noWorker"], v["noWorker"])
        check("running: the number of AI calls and the time", "1 AI call so far" in v["one"] and "4 AI calls so far" in v["working"] and "13 s" in v["working"], v)
        check("saving: no Cancel any more", "Saving the result" in v["finishing"] and "Cancel" not in v["finishing"], v["finishing"])
        check("the buttons: Run again, or Check again", "Run again" in o["again"] and "Check again" in o["check"], (o["again"], o["check"]))
    with open(os.path.join(WEB, "components", "CsvAnalysisTab.tsx"), encoding="utf-8") as f:
        tab = f.read()
    check("the page asks what ran before when a file is opened, for both", '"/api/jobs/latest"' in tab and re.search(r"agentFound\(jobs\?\.clean_agent\)", tab) and re.search(r"analysisFound\(jobs\?\.auto_analyze\)", tab))
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
