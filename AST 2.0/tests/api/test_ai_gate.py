"""
test_ai_gate.py - every AI feature through the real API: what each text says it contains is what it contains.

There is one marker for each kind of content: a word in the typed question, a column name, a value in a cell, a calculated number, and
a word in a document. Stand-ins sit where the providers are called, so every text that would leave this computer is seen.
  * a text with the marker of a kind has declared that kind, for each feature, also for the second attempt after an error
  * a value of a column with personal data is in no text at all, also when an error of the AI's own code quotes it
  * a workspace whose policy cannot be read sends nothing; neither does one with No AI, and Strict lets no value through
  * the audit entry names the kinds and the provider, and My activity says it in words

The second attempts after an error have a module of their own, test_ai_gate_retries.py, so that both run at the same time.

Run from the "AST 2.0" folder:   python -m tests.api.test_ai_gate
"""
import contextlib
import io
import json
import os
import time

os.environ["RATE_LIMIT_ENABLED"] = "0"
if __name__ != "__mp_main__":           # each sandbox process loads this file again (about 30 times) and needs nothing of the web tests
    from tests.support import fake_ai, signed, signing
    H = {"x-service-secret": signing.SERVICE_SECRET}

FAIL = []
MARKS = {"question": "zebrafish", "columns": "cmarkcol", "values": "vmarkcity", "results": "7,919", "document": "dmarkword"}
PERSON = "pmarkperson"
SALES = "region,cmarkcol,email,amount\n" + "".join(f"{'Vmarkcity' if i % 2 else 'Southtown'},{i},{PERSON}{i}@example.com,{a}\n" for i, a in enumerate([10, 7000, 20, 919, 30, 0, 41, 52], start=1))
PEOPLE = "cmarkcol,country\n" + "".join(f"{i},Vmarkcity {i}\n" for i in range(1, 9))
sent, mode = [], {"fails": False}
last = {"kinds": None}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def reply(prompt: str) -> str:
    """Code of the model that fails the first time quotes a person from the table in its error."""
    again = any(w in prompt for w in ("FAILED", "previous code", "rejected", "failed with", "PREVIOUS"))
    quote = "result = float(df['email'].iloc[0])"
    if "JSON QUERY PLAN" in prompt:
        return "{}" if mode["fails"] else json.dumps({"select": [{"agg": "sum", "column": "amount", "as": "total"}]})
    if mode["fails"] and not again:
        if "con.sql" in prompt:
            table = "data" if "TABLE 'data'" in prompt else "sales"
            return f'REASONING: r.\n```python\nresult = con.sql("""SELECT CAST(email AS INTEGER) AS n FROM {table}""").df()\n```'
        if "planning an analysis" in prompt:
            return json.dumps([{"question": "Which region sells most?", "metric": "amount", "code": quote}])
        if "ONE chart" in prompt or "expert Python data analyst" in prompt:
            return quote
    if "con.sql" in prompt:
        source = "data" if "TABLE 'data'" in prompt else "sales s JOIN people p ON s.cmarkcol = p.cmarkcol"
        return f'REASONING: r.\n```python\nresult = con.sql("""SELECT sum(amount) AS total FROM {source}""").df()\n```'
    if "deciding HOW to answer" in prompt:
        return "ANGLE: total\n```python\nresult = f\"{df[df['region'] == 'Southtown']['amount'].sum():,}\"\n```"
    if "writing for a finance" in prompt:
        return json.dumps([{"id": 1, "finding": "South sold 7,919 in total.".replace("South", "Southtown"), "action": "Look there first."}])
    if again and ("cannot be used" in prompt or "Fix ONLY the error" in prompt):
        return "result = df.groupby('region')['amount'].sum().reset_index()"
    if "expert Python data analyst" in prompt:
        return "result = df['amount'].sum()"
    return fake_ai.reply(prompt)


def start():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import numpy as np
    from llm import gate, llm_provider
    from rag import rag_engine
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    note = gate._note

    def noted(**about):
        last["kinds"] = set(about["kinds"])
        note(**about)
    gate._note = noted

    def provider(prompt, *a, **k):
        sent.append((prompt, last["kinds"]))
        last["kinds"] = None
        return reply(prompt)
    llm_provider._call_groq = llm_provider._call_fallback = provider
    llm_provider.fallback_configured = lambda: False
    rag_engine.get_embed_model = lambda: type("Model", (), {"encode": lambda self, texts, **k: np.array([[len(t) % 7 + 1.0, 0.5] for t in texts])})()
    return api


def main(rounds=(False,), policy=True):
    """`rounds`: False when everything works, True when the code of the AI fails first."""
    db = signed.database()
    api = start()
    from audit import audit_log
    from ingestion import file_reader
    from llm import llm_provider
    signed.worker()
    asha = signed.client(api)
    root = db.connect("ast_owner", autocommit=True)

    def send(path, body=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return asha.request("GET" if body is None else "POST", path, headers=H, **({} if body is None else {"json": body})).json()
    # The report of the table with the marker person says high: allowed here, so that every text is seen. Asking first: test_privacy_levels.
    root.execute("INSERT INTO workspace_policy (workspace_id, high_risk) VALUES (%s, 'allow')", (asha.user_id,))
    upload = lambda data, name: asha.post("/upload", content=data.encode(), headers={**H, "x-filename": name}).json()["url"]
    sales = {"fileUrl": upload(SALES, "sales.csv"), "filename": "sales.csv"}
    people = {"fileUrl": upload(PEOPLE, "people.csv"), "filename": "people.csv"}
    note = {"fileUrl": upload("A report. The dmarkword pumps cost 900 euros. " * 5, "note.txt"), "filename": "note.txt"}
    q = MARKS["question"]
    with contextlib.redirect_stdout(io.StringIO()):
        indexed = asha.post("/rag/index", headers=H, json=note).json()
    doc = indexed.get("documentId") or indexed.get("result", {}).get("documentId") or indexed.get("docId")
    insights = [{"finding": "Southtown sold 7,919 in total.", "action": "Look."}]
    n = {"n": 0}

    def big():
        n["n"] += 1
        limit, file_reader.LARGE_FILE_THRESHOLD_BYTES = file_reader.LARGE_FILE_THRESHOLD_BYTES, 60
        name = f"big{n['n']}.csv"
        try:
            return send("/analyze", {"fileUrl": upload(SALES + f"West,{100 + n['n']},x,1\n", name), "filename": name, "query": f"sum of the {q}"})
        finally:
            file_reader.LARGE_FILE_THRESHOLD_BYTES = limit

    def written():
        os.environ["AST_QUERY_PLAN"] = "0"
        try:
            return send("/analyze", {**sales, "query": f"how many {q}{n['n']} are there"})
        finally:
            del os.environ["AST_QUERY_PLAN"]
            n["n"] += 1
    asked = upload(SALES.replace("amount", "amount,stock", 1).replace("\n", ",-\n").replace("stock,-", "stock"), "asked.csv")      # a dash: is it 0 or missing?

    def help_():
        root.execute("DELETE FROM cleaning_help")           # one call for a layout: here every call is the first
        one = next(d["id"] for d in asha.get("/datasets", headers=H).json()["datasets"] if d["name"] == "asked.csv")
        return send(f"/datasets/{one}/cleaning/help", {})
    features = {        # what each must send at least, so that a prompt that changed is noticed here
        "a question": (lambda: send("/analyze", {**sales, "query": f"how much {q} was sold"}), {"question", "columns", "values"}),
        "a question, written code": (written, {"question", "columns", "values"}),
        "a large file": (big, {"question", "columns", "values"}),
        "a join": (lambda: send("/multi-table/query", {"datasets": [{"alias": "sales", **sales}, {"alias": "people", **people}], "query": f"sum of the {q}"}), {"question", "columns", "values"}),
        "Auto-Analyze": (lambda: send("/auto-analyze", sales), {"columns", "values", "results"}),
        "a follow-up": (lambda: send("/auto-analyze/follow-up", {**sales, "question": f"why the {q}?", "insights": insights}), {"question", "columns", "results"}),
        "a chart drawn again": (lambda: send("/auto-analyze/chart", {**sales, "title": f"t{len(sent)} {time.monotonic()}", "why": "", "spec": f"bar of amount by region, {q}"}), {"question", "columns"}),
        "help with a cleaning": (help_, {"columns", "values"}),
        "a document question": (lambda: send("/rag/query", {"docId": doc, "filename": "note.txt", "query": f"what of the {q}?"}), {"question", "document"}),
        "document insights": (lambda: send("/rag/insights", {"docId": doc, "filename": "note.txt"}), {"document"}),
    }
    seen_by = {}

    def go(name):
        llm_provider.cached_llm_call.clear()
        before = len(sent)
        out = features[name][0]()
        return out, sent[before:]

    for fails in rounds:
        mode["fails"] = fails
        print("\n== " + ("the code of the AI fails first" if fails else "everything works") + " ==")
        for name, (_, least) in features.items():
            if fails and name in ("help with a cleaning", "a follow-up", "a document question", "document insights"):
                continue
            out, texts = go(name)
            held = [({k for k, m in MARKS.items() if m in t.lower()}, kinds) for t, kinds in texts]
            wrong = [(sorted(h - (k or set())), sorted(k or ())) for h, k in held if k is None or not h <= k]
            check(f"{name}: {len(texts)} texts, and each declares every kind it holds", texts and not wrong, (wrong, out))
            check(f"{name}: no value of the personal column", not [t for t, _ in texts if PERSON in t.lower()], [t[max(0, t.lower().find(PERSON) - 300):][:600] for t, _ in texts if PERSON in t.lower()][:1])
            seen_by.setdefault(name, set()).update(*(h for h, _ in held))
            if not fails:
                check(f"... among them {', '.join(sorted(least))}", least <= seen_by[name], seen_by[name])
                counted = [k for _, k in texts]
            else:
                quoted = [t for t, _ in texts if "[a value]" in t]
                # A plan is not code, and SQL for a large file is not tried a second time: their errors go nowhere.
                check("... the second attempt says what was wrong, without the value", quoted or name in ("a question", "a large file"), [t[-500:] for t, _ in texts][-1:])
    mode["fails"] = False

    if policy:
        by_policy(root, features, go)
    written_down(root, send, documents=policy)
    root.close()
    audit_log.flush()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def by_policy(root, features, go):
    from llm import gate
    print("\n== the policy of the workspace ==")

    def blocked(names):
        out = {}
        for name in names:
            got, texts = go(name)
            out[name] = (len(texts), str(got.get("error") or got.get("detail") or ""))
        return out
    root.execute("UPDATE workspace_policy SET level = 'no_ai'")
    out = blocked(features)
    check("No AI: no feature sends anything", all(c == 0 for c, _ in out.values()), out)
    check("... and each says why", all("No AI" in e for _, e in out.values()), out)
    root.execute("UPDATE workspace_policy SET level = 'strict'")
    before = len(sent)
    out = blocked(features)
    kinds = [k for _, k in sent[before:]]
    check("Strict: only texts with the question and the column names go", kinds and all(k <= {"question", "columns"} for k in kinds), kinds)
    check("... and none holds a value, a result or a word of a document", not [t for t, _ in sent[before:] if any(MARKS[k] in t.lower() for k in ("values", "results", "document"))])
    check("... Auto-Analyze, follow-ups and documents send nothing", all(out[f][0] == 0 for f in ("Auto-Analyze", "a follow-up", "a document question", "document insights")), out)
    root.execute("DELETE FROM workspace_policy")
    out = blocked(["a question", "a document question"])
    check("a workspace without a policy has the starting one: a file with a high report waits for a yes, a document goes",
          out["a question"][0] == 0 and "Allow the AI for this file" in out["a question"][1] and out["a document question"][0] == 1, out)
    root.execute("REVOKE EXECUTE ON FUNCTION ast_policy() FROM ast_app")
    out = blocked(features)
    check("a policy that cannot be read: nothing is sent, and it says so", all(c == 0 and gate.UNREADABLE in e for c, e in out.values()), out)
    root.execute("GRANT EXECUTE ON FUNCTION ast_policy() TO ast_app")


def written_down(root, send, documents):
    print("\n== what is written down ==")
    entries = [e for e in signed.audit_entries() if e["event"] == "sent_to_ai"]
    check("one entry for each text, with the kinds and the provider", len(entries) == len(sent) and all(e["provider"] == "main" and e["kinds"] for e in entries), (len(entries), len(sent)))
    bodies = [json.loads(b) for (b,) in root.execute("SELECT body FROM audit_entries WHERE body LIKE '%%sent_to_ai%%'").fetchall()]
    check("... nothing of the texts, and it is in the part that is never erased", all(set(b) <= {"ts", "event", "actor", "kinds", "provider", "dataset_id", "dataset_ids", "request_id", "method", "path"} for b in bodies), bodies[:1])
    check("no audit entry has the person", PERSON not in signed.audit_text().lower())
    texts = {i["text"] for p in range(1, 4) for i in send(f"/my-activity?search=Sent%20to&page={p}")["items"]}
    check("My activity says it in words", (not documents or "Sent to the AI: the question and text of the document" in texts) and "Sent to the AI: the question, column names and values from the table" in texts, texts)


if __name__ == "__main__":
    main()
