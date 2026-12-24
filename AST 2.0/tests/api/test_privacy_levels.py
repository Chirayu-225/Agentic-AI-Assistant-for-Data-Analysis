"""
test_privacy_levels.py - the private-data policy of a workspace through the real API (docs/design/scale-enterprise.md, section 6).

  * every level with every AI feature: what is sent, and what still works without the AI
  * the backup provider, a file whose report says high, private columns, and downloads of viewers
  * only an owner changes the policy, also in the database itself; a change counts for a job that is already waiting
  * the line before the first step is made from the text that is really sent

The providers are stand-ins, so every text that would leave this computer is seen.
Run from the "AST 2.0" folder:   python -m tests.api.test_privacy_levels
"""
import contextlib
import io
import os
import time

os.environ["RATE_LIMIT_ENABLED"] = "0"
from tests.support import fake_ai, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
SALES = "region,project,amount\n" + "".join(f"{'Northtown' if i % 2 else 'Southtown'},{'Falconmark' if i % 2 else 'Heronmark'},{i * 7}\n" for i in range(1, 13))
PEOPLE = "region,manager\nNorthtown,Lead one\nSouthtown,Lead two\n"
HIGH = "email,phone,amount\n" + "".join(f"pmark{i}@example.com,98765432{i:02d},{i}\n" for i in range(10, 30))
VALUES = ("northtown", "southtown", "falconmark", "heronmark")
sent, state = [], {"main_down": False}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def reply(prompt: str) -> str:
    if "JSON QUERY PLAN" in prompt:
        return '{"select": [{"agg": "sum", "column": "amount", "as": "total"}]}'
    if "con.sql" in prompt:
        return 'REASONING: r.\n```python\nresult = con.sql("""SELECT count(*) AS n FROM sales s JOIN people p ON s.region = p.region""").df()\n```'
    return fake_ai.reply(prompt)


def start():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import numpy as np
    from llm import llm_provider
    from rag import rag_engine
    api.SERVICE_SECRET = signing.SERVICE_SECRET

    def provider(name):
        def call(prompt, *a, **k):
            if name == "main" and state["main_down"]:
                raise llm_provider.requests.exceptions.ConnectionError("down") if hasattr(llm_provider, "requests") else ConnectionError("down")
            sent.append((name, prompt))
            return reply(prompt)
        return call
    llm_provider._call_groq, llm_provider._call_fallback = provider("main"), provider("backup")
    llm_provider.fallback_configured = lambda: True
    rag_engine.get_embed_model = lambda: type("Model", (), {"encode": lambda self, texts, **k: np.array([[len(t) % 7 + 1.0, 0.5] for t in texts])})()
    return api


def main():
    db = signed.database()
    api = start()
    from llm import llm_provider, resilience
    signed.worker()
    asha, vik, eve = (signed.client(api, name) for name in ("asha", "vik", "eve"))
    root = db.connect("ast_owner", autocommit=True)
    n = {"n": 0}

    def send(who, path, body=None, team=""):
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request("GET" if body is None else "POST", path, headers={**H, **({"x-workspace": team} if team else {})}, **({} if body is None else {"json": body}))
    ask = lambda *a, **k: send(asha, *a, **k).json()

    def upload(data, name, team=""):
        return {"fileUrl": asha.post("/upload", content=data.encode(), headers={**H, "x-filename": name, **({"x-workspace": team} if team else {})}).json()["url"], "filename": name}

    def texts(fn):
        llm_provider.cached_llm_call.clear()
        for provider in ("primary", "fallback"):        # one check with the main provider down must not stop it for the next
            resilience.breaker(provider).record_success()
        before = len(sent)
        out = fn()
        return out, sent[before:]

    def policy(who=asha, team="", **new):
        return send(who, "/privacy", {"level": "standard", "backup": "not_high", "highRisk": "ask", "viewersDownload": False, **new}, team).json()

    sales, people, high = upload(SALES, "sales.csv"), upload(PEOPLE, "people.csv"), upload(HIGH, "high.csv")
    with contextlib.redirect_stdout(io.StringIO()):
        doc = asha.post("/rag/index", headers=H, json=upload("The dmarkword pumps cost 900 euros. " * 6, "note.txt")).json()["documentId"]
    insights = [{"finding": "Northtown leads.", "action": "Look."}]

    def question(of=sales, team=""):
        n["n"] += 1
        return ask("/analyze", {**of, "query": f"how much was sold number {n['n']}"}, team=team)
    asked = upload(SALES.replace("amount", "amount,stock", 1).replace("\n", ",-\n").replace("stock,-", "stock"), "asked.csv")      # a dash: is it 0 or missing?

    def help_():
        root.execute("DELETE FROM cleaning_help")           # one call for a layout: here every call is the first
        one = next(d["id"] for d in asha.get("/datasets", headers=H).json()["datasets"] if d["name"] == "asked.csv")
        return ask(f"/datasets/{one}/cleaning/help", {})
    features = {
        "a question": question,
        "a join": lambda: ask("/multi-table/query", {"datasets": [{"alias": "sales", **sales}, {"alias": "people", **people}], "query": "how many rows"}),
        "Auto-Analyze": lambda: ask("/auto-analyze", sales),
        "a follow-up": lambda: ask("/auto-analyze/follow-up", {**sales, "question": "why?", "insights": insights}),
        "a chart drawn again": lambda: ask("/auto-analyze/chart", {**sales, "title": f"t{time.monotonic()}", "why": "", "spec": "bar of amount"}),
        "help with a cleaning": help_,
        "a document question": lambda: ask("/rag/query", {"docId": doc, "filename": "note.txt", "query": "what do pumps cost?"}),
        "document insights": lambda: ask("/rag/insights", {"docId": doc, "filename": "note.txt"}),
    }
    only_tables = ("a question", "a join", "a chart drawn again", "help with a cleaning")
    without_ai = {"the profile": ("/profile", sales), "rule cleaning": ("/clean", sales), "the data checks": ("/data-checks", sales), "the personal-data report": ("/pii/scan", sales)}

    print("\n== Standard ==")
    now = ask("/privacy")
    check("a new workspace starts with the values of the design", (now["level"], now["backup"], now["highRisk"], now["viewersDownload"], now["mayChange"]) == ("standard", "not_high", "ask", False, True), now)
    for name, go in features.items():
        out, went = texts(go)
        check(f"{name} is sent", went, out)
    kept = ask("/history")

    print("\n== Strict ==")
    check("an owner chooses it", policy(level="strict", backup="always")["success"])
    for name, go in features.items():
        out, went = texts(go)
        if name in only_tables:
            check(f"{name} still works, without one value from a cell", went and not [t for _, t in went if any(v in t.lower() for v in VALUES)], (out, [t for _, t in went][:1]))
        else:
            check(f"{name} is off, and the page says why", not went and "Strict" in str(out.get("error")), (out, len(went)))
    state["main_down"] = True
    out, went = texts(question)
    state["main_down"] = False
    check("the backup provider is never used at Strict, whatever the switch says", not went, went)

    print("\n== No AI ==")
    policy(level="no_ai")
    for name, go in features.items():
        out, went = texts(go)
        check(f"{name} sends nothing, and says why", not went and "No AI" in str(out.get("error")), (out, len(went)))
    for name, (path, body) in without_ai.items():
        check(f"{name} still works", ask(path, body).get("success"))
    check("saved answers can still be opened", kept["items"] and all(ask(f"/history/{i['id']}").get("success") for i in kept["items"][:3]), kept)
    shown = ask("/privacy/preview", sales)
    check("the line before the first step says that nothing goes", shown["sentence"] == "Nothing goes to the AI from this workspace." and not shown["text"] and not shown["allowed"], shown)

    print("\n== a change while a job waits ==")
    policy()
    root.execute("UPDATE workspace_policy SET level = 'no_ai'")
    before = len(sent)
    job = ask("/auto-analyze/start", sales)
    end = time.monotonic() + 40
    while (got := ask("/jobs/status", {"jobId": job["jobId"]}))["status"] in ("waiting", "running") and time.monotonic() < end:
        time.sleep(0.2)
    check("the job asks the policy when it runs, and sends nothing", len(sent) == before and "No AI" in str(got), got)
    root.execute("DELETE FROM workspace_policy")

    print("\n== the backup provider ==")
    for choice, used in (("always", True), ("not_high", True), ("never", False)):
        policy(backup=choice, highRisk="allow")
        state["main_down"] = True
        _, went = texts(question)
        _, risky = texts(lambda: question(high))
        state["main_down"] = False
        check(f"{choice}: an ordinary file {'goes' if used else 'does not go'} there", bool(went) == used and all(p == "backup" for p, _ in went), went)
        check(f"... a file with a high report {'goes' if choice == 'always' else 'does not'}", bool(risky) == (choice == "always"), risky)

    print("\n== a file whose report says high ==")
    policy(highRisk="refuse")
    out, went = texts(lambda: question(high))
    check("refuse: nothing is sent, and it says why", not went and "does not send such files" in out["error"], out)
    check("... a yes does not help", ask("/privacy/allow", high)["success"] and not texts(lambda: question(high))[1])
    policy(highRisk="ask")
    out, went = texts(lambda: question(high))
    shown = ask("/privacy/preview", high)
    check("ask first: nothing is sent before a yes, not even with one from before the change", not went and "Allow the AI for this file" in out["error"] and shown["canAllow"], (out, shown))
    ask("/privacy/allow", high)
    out, went = texts(lambda: question(high))
    check("... after the yes it is", went and ask("/privacy/preview", high)["allowed"], out)
    check("... without one value of the personal columns", not [t for _, t in went if "pmark" in t.lower() or "98765432" in t])
    policy(highRisk="allow")
    check("allow: it goes at once", texts(lambda: question(high))[1])

    print("\n== the line before the first step ==")
    policy()
    shown = ask("/privacy/preview", sales)
    _, went = texts(question)
    check("its text is the text that is sent", shown["text"] and shown["text"] in went[0][1], (shown["text"], went[0][1][:1500]))
    check("... and the sentence names the columns whose values go", "region" in shown["sentence"] and "project" in shown["sentence"], shown["sentence"])

    shown = ask("/privacy/preview", {**sales, "join": True})
    _, went = texts(features["a join"])
    check("the same for a join", shown["text"] and shown["text"] in went[0][1] and "3 sample rows" in shown["sentence"], (shown, went[0][1][:1200]))

    print("\n== private columns ==")
    check("an editor or owner marks a column", ask("/privacy/column", {**sales, "column": "project", "private": True})["success"] and ask("/privacy/column", {**asked, "column": "project", "private": True})["success"])
    for name in ("a question", "a join", "Auto-Analyze", "a chart drawn again", "help with a cleaning"):
        _, went = texts(features[name])
        check(f"{name}: no value of it", went and not [t for _, t in went if "falconmark" in t.lower() or "heronmark" in t.lower()],
              [t[max(0, t.lower().find("onmark") - 300):][:500] for _, t in went if "onmark" in t.lower()][:1])
    shown = ask("/privacy/preview", sales)
    check("the line says so", "without the values of project" in shown["sentence"], shown["sentence"])
    out, went = texts(lambda: ask("/analyze", {**sales, "query": "total amount for Falconmark"}))
    check("a value of it that is typed in a question is masked too", went and not [t for _, t in went if "falconmark" in t.lower()], [t[-600:] for _, t in went][:1])
    check("an owner says that a column is not private", ask("/privacy/column", {**high, "column": "email", "private": False})["success"]
          and "email" not in [c["name"] for c in ask("/privacy/preview", high)["columns"] if c["private"]])
    ask("/privacy/allow", high)
    check("... its patterns are masked all the same", not [t for _, t in texts(lambda: question(high))[1] if "pmark" in t.lower() and "@example.com" in t.lower()])

    print("\n== who may change it ==")
    team = ask("/workspaces", {"name": "Team"})
    team = team.get("id") or team["workspace"]["id"]
    for who, role in ((vik, "viewer"), (eve, "editor")):
        root.execute("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (%s, %s, %s)", (team, who.user_id, role))
    theirs = upload(SALES, "team.csv", team)
    for who, role in ((vik, "viewer"), (eve, "editor")):
        check(f"a {role} sees the policy", send(who, "/privacy", team=team).json()["mayChange"] is False)
        check(f"... and cannot change it", not policy(who, team, level="no_ai")["success"] and ask("/privacy", team=team)["level"] == "standard")
        with db.connect("ast_app") as conn:
            conn.execute("SELECT set_config('ast.user_id', %s, true), set_config('ast.workspace_id', %s, true)", (who.user_id, team))
            how = conn.execute("SELECT ast_set_policy('no_ai', 'never', 'allow', true)").fetchone()[0]
            check("... nor in the database", how == "not allowed", how)
    column = lambda who, private: send(who, "/privacy/column", {**theirs, "column": "project", "private": private}, team)
    check("a viewer cannot mark a column", column(vik, True).status_code == 403)
    check("an editor can, and cannot take it back", column(eve, True).json()["success"] and not column(eve, False).json()["success"])
    check("... an owner can", column(asha, False).json()["success"])
    check("another workspace's dataset cannot be marked", not send(eve, "/privacy/column", {**sales, "column": "region", "private": True}).json()["success"])
    hers = root.execute("SELECT id FROM datasets WHERE name = 'sales.csv' AND workspace_id = %s", (asha.user_id,)).fetchone()[0]
    with db.connect("ast_app") as conn:
        conn.execute("SELECT set_config('ast.user_id', %s, true), set_config('ast.workspace_id', %s, true)", (eve.user_id, team))
        how = conn.execute("SELECT ast_mark_column(%s, 'region', true)", (hers,)).fetchone()[0]
    check("... nor in the database", how == "no dataset" and root.execute("SELECT count(*) FROM dataset_column_rules WHERE dataset_id = %s AND name = 'region'", (hers,)).fetchone()[0] == 0, how)
    joined = root.execute("INSERT INTO results (workspace_id, kind, title, response, created_by) VALUES (%s, 'join', 'x', 'x'::bytea, %s) RETURNING id", (asha.user_id, asha.user_id)).fetchone()[0]
    root.execute("INSERT INTO result_sources (result_id, dataset_id, workspace_id) VALUES (%s, %s, %s)", (joined, hers, asha.user_id))
    made = root.execute("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source, origin_result_id, created_by) SELECT workspace_id, 'joined.csv', repeat('a', 64), 1, 'join', %s, created_by "
                        "FROM datasets WHERE id = %s RETURNING id", (joined, hers)).fetchone()[0]
    check("a dataset made from a join keeps the private columns", root.execute("SELECT name, private FROM dataset_column_rules WHERE dataset_id = %s", (made,)).fetchall() == [("project", True)])
    root.execute("DELETE FROM datasets WHERE id = %s", (made,))
    root.execute("DELETE FROM results WHERE id = %s", (joined,))
    export = lambda who: send(who, "/multi-table/result", {"resultId": "x" * 32, "kind": "csv"}, team).status_code
    check("viewers cannot download at the start", export(vik) == 403)
    policy(team=team, viewersDownload=True)
    check("... and can when an owner says so", export(vik) == 200)
    check("the choice of one workspace changes no other", ask("/privacy")["viewersDownload"] is False)

    print("\n== the whole thing goes with its data ==")
    did = root.execute("SELECT id FROM datasets WHERE name = 'high.csv'").fetchone()[0]
    asha.request("DELETE", f"/datasets/{did}", headers=H)
    left = root.execute("SELECT (SELECT count(*) FROM dataset_column_rules WHERE dataset_id = %s) + (SELECT count(*) FROM ai_confirmations WHERE dataset_id = %s)", (did, did)).fetchone()[0]
    check("marks and a yes are deleted with their dataset", left == 0, left)
    texts_seen = {i["text"] for p in (1, 2, 3) for i in ask(f"/my-activity?search=privacy%20level&page={p}")["items"]}
    check("My activity says who changed the level", "Changed the privacy level to No AI" in texts_seen, texts_seen)
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
