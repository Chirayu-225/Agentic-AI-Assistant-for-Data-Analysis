"""
test_backup_features.py - with the main provider out of quota, every feature is answered by the backup model.

Through the real HTTP routes, with the main provider stubbed to refuse with its daily quota and the backup played by a
local fake server:
  * a question, Auto-Analyze, a document question and insights, the cleaning agent and Join Datasets all get an answer,
    marked llmFallbackUsed
  * the main provider is asked once, skipped while its cool-down lasts, and used again afterwards
  * every backup call counts against the daily cap
  * when the backup fails too, the user gets one plain sentence naming both causes, whichever feature it was
  * the free-tier limit errors Gemini really sends end in that sentence, and a per-minute limit is not called a daily one
  * the notice and the sidebar label the web app shows for this

Run from the "AST 2.0" folder:   python -m tests.llm.test_backup_features     (no key, no network, no real model call)
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile

_TMP = tempfile.mkdtemp(prefix="backup_features_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(_TMP, "audit.jsonl")
os.environ["LLM_USAGE_PATH"] = os.path.join(_TMP, "llm_usage.json")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ["RATE_LIMIT_ENABLED"] = "0"

FAIL = []
HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))
H = {"x-service-secret": "s3cret-for-tests"}

GROQ_DAILY = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `m` in organization "
              "`org_SECRET123` service tier `on_demand` on tokens per day (TPD): Limit 200000, Used 199325, "
              "Requested 1200. Please try again in 14m22.5s. Need more tokens?'}}")


def gemini_limit(per: str, delay: str) -> list:
    """The shape Google's OpenAI-compatible endpoint uses for a free-tier refusal: a list holding one error, with the
    same "exceeded your current quota" sentence whichever limit it was."""
    return [{"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED",
        "message": "You exceeded your current quota, please check your plan and billing details. For more information on "
                   "this error, head to: https://ai.google.dev/gemini-api/docs/rate-limits.\n* Quota exceeded for metric: "
                   f"generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20\nPlease retry in {delay}.",
        "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                "quotaId": f"GenerateRequestsPer{per}PerProjectPerModel-FreeTier", "quotaValue": "20"}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


ORDERS = b"order_id,customer_id,region,amount\n" + b"".join(
    f"{i},{1 + i % 4},{'North' if i % 2 else 'South'},{i * 10}\n".encode() for i in range(1, 21))
CUSTOMERS = b"customer_id,name\n1,Asha\n2,Ben\n3,Chen\n4,Dev\n"
FILES = {"local://orders": ORDERS, "local://customers": CUSTOMERS}


def model_reply(prompt: str) -> str:
    """What a model would answer, by the kind of prompt."""
    if "JSON QUERY PLAN" in prompt:
        return json.dumps({"select": [{"column": "region"}, {"agg": "sum", "column": "amount", "as": "total_amount"}],
                           "group_by": ["region"]})
    if "planning an analysis" in prompt:
        return json.dumps([{"question": "Which region sells most?", "metric": "amount",
                            "code": "result = df.groupby('region')['amount'].sum().reset_index()"}])
    if "writing for a finance" in prompt:
        return json.dumps([{"id": 1, "finding": "South sold 1,100 in total.", "action": "Look at South first."}])
    if "Propose exactly 3 visualisations" in prompt:
        return "TITLE: Amount by region\nSUPPORTS: 1\nSPEC: bar chart of summed amount by region"
    if "generating ONE chart" in prompt:
        return "g = df.groupby('region')['amount'].sum().reset_index()\nresult = px.bar(g, x='region', y='amount')"
    if "joining multiple datasets" in re.sub(r"\W+", " ", prompt) or "likely joining" in prompt:
        return ('REASONING: Joining on customer_id.\n\n```python\nresult = con.sql("""SELECT c.name, SUM(o.amount) AS total '
                'FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.name""").df()\n```')
    if "expert document analyst" in prompt:
        return "The notice period is 30 days [Passage 1]."
    if "Extract the key insights" in prompt:
        return "- **Notice:** the notice period is 30 days [Passage 1]"
    return "No defects found."


class FakeCollection:
    def count(self):
        return 1

    def get(self, include=None):
        return {"documents": ["The notice period is 30 days."]}


CASES = [
    ("a question", "/analyze", {"fileUrl": "local://orders", "filename": "orders.csv", "query": "amount sold in each region"}),
    ("Auto-Analyze", "/auto-analyze", {"fileUrl": "local://orders", "filename": "orders.csv"}),
    ("a document question", "/rag/query", {"docId": "d", "filename": "n.txt", "query": "What is the notice period?"}),
    ("document insights", "/rag/insights", {"docId": "d", "filename": "n.txt"}),
    ("the cleaning agent", "/clean/agent", {"fileUrl": "local://orders", "filename": "orders.csv"}),
    ("Join Datasets", "/multi-table/query", {"datasets": [
        {"alias": "orders", "fileUrl": "local://orders", "filename": "orders.csv"},
        {"alias": "customers", "fileUrl": "local://customers", "filename": "customers.csv"}],
        "query": "total amount by customer name"}),
]
PLAIN = re.compile(r"^The AI service could not answer right now: the main model [a-z ,'-]+, and the backup model "
                   r"[a-z ,'-]+\. Please try again in a minute\.$")
LEAKS = ("http", "googleapis", "org_", "quotaId", "RESOURCE_EXHAUSTED", "Error code", "Traceback", "failed:", "{", "429", "test-key")

HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
function load(rel) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = { exports: {} };
  const req = (n) => n.startsWith("@/") ? load(n.slice(2) + (fs.existsSync(path.join(web, n.slice(2) + ".ts")) ? ".ts" : ".tsx")) : webRequire(n);
  new Function("require", "module", "exports", out)(req, mod, mod.exports);
  return mod.exports;
}
const Notice = load("components/FallbackNotice.tsx").default, { inferenceLabel } = load("components/Sidebar.tsx");
const show = (used) => renderToStaticMarkup(React.createElement(Notice, { used }));
process.stdout.write(JSON.stringify({ on: show(true), off: show(undefined), both: inferenceLabel({ online: true, fallbackConfigured: true }),
  one: inferenceLabel({ online: true, fallbackConfigured: false }), offline: inferenceLabel({ online: false }) }));
"""


def main():
    from tests.support import signed
    from tests.llm import fake_provider as fp
    import api
    from llm import llm_provider as lp
    from llm import resilience as rs
    from rag import rag_engine
    from storage import cache_layer

    api.SERVICE_SECRET = "s3cret-for-tests"
    for k in list(os.environ):       # api.py loads the developer's .env: nothing from it may reach a provider here
        if k.startswith(("GEMINI_", "FALLBACK_", "GROQ_")):
            os.environ.pop(k)
    for k in ("REQUEST_DEADLINE_S", "AUTO_ANALYZE_DEADLINE_S", "CLEANING_AGENT_DEADLINE_S"):
        os.environ.pop(k, None)
    os.environ["CACHE_ENABLED"] = "0"
    srv = fp.ScriptedServer()
    os.environ.update(GEMINI_API_KEY="test-key", GEMINI_BASE_URL=srv.url, GEMINI_MODEL="gemini-test")
    signed.files(api, FILES.get)
    rag_engine.retrieve_with_scores = lambda *a, **k: [("The notice period is 30 days.", 0.1)]
    rag_engine.open_collection = lambda doc_id, owner: contextlib.nullcontext(FakeCollection())

    groq = {"calls": 0, "ok": False}

    def stub_groq(prompt, temperature, model, max_tokens):
        groq["calls"] += 1
        if groq["ok"]:
            return model_reply(prompt)
        raise Exception(GROQ_DAILY)
    lp._call_groq = stub_groq
    lp.time.sleep = lambda s: None
    clock = {"t": 1000.0}
    rs.set_clock(lambda: clock["t"])

    def reset(limit="0"):
        rs.reset_breakers()
        cache_layer.clear_all()
        lp.cached_llm_call.clear()
        groq.update(calls=0, ok=False)
        os.environ["LLM_DAILY_CALL_LIMIT"] = limit
        lp._usage.update(day=lp._today(), calls=0, fallbackCalls=0, fallbackFailures=0)
        srv.reset()
        srv.responder = None

    client = signed.client(api, admin=True)
    doc = signed.document("asha", "n.txt")          # questions are asked about a document of one's own
    CASES[:] = [(name, path, {**body, "docId": doc} if "docId" in body else body) for name, path, body in CASES]
    good = lambda prompt: fp.ok(model_reply(prompt))

    print("\n== every feature is answered by the backup ==")
    reset(limit="400")
    srv.responder = good
    for name, path, body in CASES:
        before = srv.count
        r = client.post(path, json=body, headers=H).json()
        check(f"{name}: answered", r.get("success") is True, str(r)[:300])
        check(f"{name}: by the backup, and the response says so", srv.count > before and r.get("llmFallbackUsed") is True, srv.count - before)
        if path == "/auto-analyze":
            check("Auto-Analyze: a verified finding and a drawn chart", len(r.get("insights") or []) == 1
                  and [c["resultType"] for c in r.get("charts") or []] == ["chart"], str(r)[:300])
    check("the main provider was asked once, then skipped for every later call", groq["calls"] == 1, groq["calls"])
    stats = client.get("/admin/stats", headers=H).json()["llmUsage"]
    check("every backup call counts against the daily cap", stats["calls"] == srv.count == stats["fallbackCalls"], (stats, srv.count))
    check("/health says a backup is set up", client.get("/health").json()["fallbackConfigured"] is True)

    print("\n== the cool-down ==")
    clock["t"] += 600
    client.post(*CASES[2][1:2], json=CASES[2][2], headers=H)
    check("10 minutes later (it asked for 14) the main provider is still skipped", groq["calls"] == 1, groq["calls"])
    clock["t"] += 301
    groq["ok"] = True
    r = client.post(*CASES[2][1:2], json=CASES[2][2], headers=H).json()
    check("after the cool-down the main provider is used again", groq["calls"] == 2 and r["success"], groq["calls"])
    check("... and the backup notice is gone", "llmFallbackUsed" not in r, r)

    print("\n== the daily cap stops the backup too ==")
    reset(limit="1")
    srv.responder = good
    client.post(*CASES[2][1:2], json=CASES[2][2], headers=H)
    r = client.post(*CASES[2][1:2], json=CASES[2][2], headers=H).json()
    check("the call after the cap is refused with the cap's own sentence", r["success"] is False and r["error"].startswith("The daily AI usage limit"), r)
    check("... and reaches no provider", srv.count == 1, srv.count)

    print("\n== the backup fails too ==")
    for label, reply, words in [
        ("Gemini's free-tier daily limit", (429, {}, gemini_limit("Day", "41s")), "backup model has used up its daily quota"),
        ("Gemini's free-tier per-minute limit", (429, {}, gemini_limit("Minute", "36.9s")), "backup model is rate-limiting requests"),
        ("Gemini busy", fp.error(503, "The model is overloaded."), "backup model is busy or temporarily unavailable"),
    ]:
        for name, path, body in CASES:
            reset()
            srv.reset(reply)
            r = client.post(path, json=body, headers=H).json()
            err = str(r.get("error"))
            check(f"{label}, {name}: one plain sentence naming both causes", r.get("success") is False and bool(PLAIN.match(err))
                  and "main model has used up its daily quota" in err and words in err, err)
            check(f"{label}, {name}: nothing raw anywhere in the response", not [x for x in LEAKS[:7] if x in json.dumps(r)], str(r)[:300])
    print("   e.g.", err)
    for _ in range(4):
        r = client.post(*CASES[2][1:2], json=CASES[2][2], headers=H).json()
    check("later requests, with both skipped, still name the real causes",
          "main model has used up its daily quota" in r["error"] and "backup model is busy" in r["error"], r["error"])
    check("a short per-minute wait is retried once, then answered", _short_wait(srv, reset, fp, client))

    srv.stop()
    print("\n== what the web app shows ==")
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "typescript")):
        print("SKIP - needs Node and the web app's node_modules")
    else:
        harness = os.path.join(_TMP, "h.cjs")
        with open(harness, "w", encoding="utf-8") as f:
            f.write(HARNESS)
        p = subprocess.run([node, harness, WEB], capture_output=True, text=True, encoding="utf-8", timeout=120)
        out = json.loads(p.stdout) if p.returncode == 0 else {}
        check("the notice appears only for a backup answer", "Answered by the backup model" in out.get("on", "") and out.get("off") == "", p.stderr[-400:])
        check("the sidebar says GROQ + BACKUP only when there is one",
              (out.get("both"), out.get("one"), out.get("offline")) == ("GROQ + BACKUP", "GROQ API", "—"), out)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _short_wait(srv, reset, fp, client) -> bool:
    reset()
    srv.reset((429, {}, gemini_limit("Minute", "2s")), fp.ok("The notice period is 30 days [Passage 1]."))
    r = client.post(*CASES[2][1:2], json=CASES[2][2], headers=H).json()
    return r.get("success") is True and srv.count == 2


if __name__ == "__main__":
    main()
