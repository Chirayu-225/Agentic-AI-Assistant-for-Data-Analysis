"""
test_typed_question_privacy.py - personal data typed in a question reaches no AI provider, and the answers are still right.

Through the real API, with a throwaway database and stand-ins at the very place where the two providers are called, so every text
that would leave this computer is seen. Marker values stand in the questions AND in the data. For each AI feature, once with the main
provider and once with the backup answering:
  * no text for the AI holds a marker, also not in capitals, in small letters or as bare digits
  * the answer is the one for the real value
  * a second question about another person shares the cached reply and still gets its own answer
  * a failed first attempt, an earlier question and an earlier answer do not bring the value to the AI either
  * the history shows the question as it was typed, and opening it asks no AI
  * the entries of the audit log hold no marker

Run from the "AST 2.0" folder:   python -m tests.api.test_typed_question_privacy
"""
import contextlib
import io
import json
import os
import re
from types import SimpleNamespace

from tests.support import signed, signing

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
ANA = {"name": "Anahita Quillfeather", "email": "Ana.Marker@Example-Mail.com", "phone": "9876501234", "card": "4111111111111111"}
BOB = {"name": "Boris Vandermolen", "email": "bob.marker@example-mail.com", "phone": "9123456780", "card": "5500005555555559"}
ORDERS = "order_id,customer_name,email,phone,region,amount\n" + "".join(
    f"{n},{p['name']},{p['email']},{p['phone']},{r},{a}\n" for n, (p, r, a) in enumerate(
        [(ANA, "north", 100), (BOB, "south", 7), (ANA, "south", 25), (BOB, "north", 5), (ANA, "north", 1)], start=1))
CITIES = "email,city\n" + f"{ANA['email']},Pune\n{BOB['email']},Delhi\n"
NOTE = (f"Report on two accounts. Contact {ANA['email']} about pumps, phone {ANA['phone']}. She ordered 12 pumps.\n\n"
        f"Contact {BOB['email']} about valves. He ordered 9 valves.")
MARKERS = {v.lower() for p in (ANA, BOB) for v in p.values()} | {"quillfeather", "vandermolen", "anahita", "boris"}
sent, mode = [], {"backup": False, "first_fails": False, "bad_plan": False}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def leaks(text: str) -> list[str]:
    low = text.lower()
    digits = re.sub(r"(?<=\d)[ \-]+(?=\d)", "", low)
    return sorted(m for m in MARKERS if m in low or m in digits)


def reply(prompt: str) -> str:
    """What a model would write: it knows the names from the note, and nothing else."""
    named = re.findall(r"- (MASKED_[A-Z_]+_\d+): [^\n]*?(?:in column (?:\w+\.)?(\w+)|of a value in (?:\w+\.)?(\w+))", prompt)
    first = re.search(r"MASKED_[A-Z_]+_\d+", prompt)
    token = named[0][0] if named else first.group() if first else "nobody"
    col, part = (named[0][1] or named[0][2], bool(named[0][2])) if named else ("email", False)
    again = "FAILED" in prompt or "rejected by the validator" in prompt
    if "JSON QUERY PLAN" in prompt:
        if mode["bad_plan"] and not again:
            return json.dumps({"select": [{"agg": "sum", "column": "amount", "as": "total"}], "filters": [{"column": "amount", "op": "=", "value": token}]})
        return json.dumps({"select": [{"agg": "sum", "column": "amount", "as": "total"}],
                           "filters": [{"column": col, "op": "contains" if part else "=", "value": token}]})
    if "con.sql" in prompt:
        if mode["first_fails"] and not again:
            return f"REASONING: about {token}.\n```python\nresult = con.sql(\"\"\"SELECT CAST('{token}' AS INTEGER) AS n\"\"\").df()\n```"
        source = "data" if "TABLE 'data'" in prompt else "orders o JOIN cities c ON o.email = c.email"
        own = col if source == "data" else f"o.{col}"
        return f"REASONING: about {token}.\n```python\nresult = con.sql(\"\"\"SELECT sum(amount) AS total FROM {source} WHERE {own} = '{token}'\"\"\").df()\n```"
    if "deciding HOW to answer" in prompt:
        return f"ANGLE: total of {token}\n```python\nresult = df[df['{col}'] == '{token}'][['email', 'amount']]\n```"
    if "answering a follow-up question" in prompt or "expert document analyst" in prompt:
        return f"**{token}** is the one that was asked about [Passage 1]."
    if "generating ONE chart" in prompt or "expert Python data analyst" in prompt:
        if mode["first_fails"] and not again:
            return f"result = int('{token}')"
        if "ONE chart" in prompt:
            return f"d = df[df['{col}'] == '{token}']\nresult = px.bar(d, x='region', y='amount', title='Orders of {token}')"
        return f"result = df[df['{col}'] == '{token}']['amount'].sum()"
    return "[]"


def start():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import numpy as np
    from llm import llm_provider
    from rag import rag_engine
    api.SERVICE_SECRET = signing.SERVICE_SECRET

    def main_provider(prompt, *a, **k):
        sent.append(prompt)
        if mode["backup"]:
            raise RuntimeError("the main provider is down")
        return reply(prompt)

    def backup_provider(prompt, *a, **k):
        sent.append(prompt)
        return reply(prompt)

    class Model:
        def encode(self, texts, **k):
            return np.array([[len(t) % 7 + 1.0, t.lower().count("pump") + 0.1, t.lower().count("valve") + 0.1] for t in texts])
    llm_provider._call_groq, llm_provider._call_fallback = main_provider, backup_provider
    llm_provider.fallback_configured = lambda: True
    rag_engine.get_embed_model = lambda: Model()
    return api


def main():
    db = signed.database()
    api = start()
    from audit import audit_log
    from ingestion import file_reader
    from llm import llm_provider, resilience
    from rag import rag_service
    from jobs import privacy
    from storage import owner
    asha = signed.client(api)
    signed.send_everything()

    def send(path, body=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return asha.request("GET" if body is None else "POST", path, headers=H, **({} if body is None else {"json": body})).json()
    upload = lambda data, name: asha.post("/upload", content=data.encode(), headers={**H, "x-filename": name}).json()["url"]
    orders = {"fileUrl": upload(ORDERS, "orders.csv"), "filename": "orders.csv"}
    cities = {"fileUrl": upload(CITIES, "cities.csv"), "filename": "cities.csv"}
    tables = [{"alias": "orders", **orders}, {"alias": "cities", **cities}]
    indexed = rag_service.index_document(NOTE.encode(), "note.txt", asha.user_id)

    def number(out):
        data = out.get("resultData")
        if isinstance(data, list) and data:
            data = list(data[0].values())[0]
        return data

    def asked(label, call, right):
        """One feature: what was sent, and whether the answer is right."""
        for name, backup in (("main provider", False), ("backup provider", True)):
            llm_provider.cached_llm_call.clear()
            for b in ("primary", "fallback"):
                resilience.breaker(b).record_success()
            mode["backup"], before = backup, len(sent)
            out = call()
            texts = sent[before:]
            bad = sorted({x for t in texts for x in leaks(t)})
            check(f"{label}, {name}: {len(texts)} texts for the AI, none with a marker", texts and not bad, (len(texts), bad, out if not texts else ""))
            check(f"{label}, {name}: the right answer", right(out), out)
        mode["backup"] = False
        return out

    print("== questions about a table ==")
    ask = lambda q: send("/analyze", {**orders, "query": q})
    for what, typed in {"an email address": f"sum of amount for {ANA['email'].lower()}", "a phone number, written another way": "sum of amount for +91 98765 01234",
                        "a name": f"sum of amount for {ANA['name'].lower()}", "part of a name": "sum of amount for Quillfeather"}.items():
        out = asked(what, lambda: ask(typed), lambda r: r.get("success") and number(r) == 126)
        check(f"{what}: cross-checked", out.get("verification", {}).get("status") == "verified", out)
    os.environ["AST_QUERY_PLAN"] = "0"
    asked("written code", lambda: ask(f"peak for {ANA['email']}"), lambda r: number(r) == 126)
    mode["first_fails"] = True
    asked("written code, first attempt failed", lambda: ask(f"peak again for {ANA['email']}"), lambda r: number(r) == 126 and r["retried"])
    mode["first_fails"] = False
    del os.environ["AST_QUERY_PLAN"]
    mode["bad_plan"] = True
    asked("a plan that was refused first", lambda: ask(f"sum of the amount for {ANA['email']}"), lambda r: number(r) == 126 and r["retried"])
    mode["bad_plan"] = False
    asked("a card number that is not in the data", lambda: ask(f"sum of amount for card {ANA['card']}"), lambda r: r.get("success") and number(r) in (0, None))

    print("\n== the kept replies ==")
    # Each text for the AI carries a random tag, so replies are hardly ever reused. With a fixed tag they are.
    from security import prompt_injection_guard
    tags, prompt_injection_guard.secrets = prompt_injection_guard.secrets, type("Fixed", (), {"token_hex": staticmethod(lambda n: "0" * 8)})
    llm_provider.cached_llm_call.clear()
    before = len(sent)
    one, two = ask(f"add up amount for {ANA['email']}"), ask(f"add up amount for {BOB['email']}")
    check("two people, one question to the AI, two right answers", (number(one), number(two), len(sent) - before) == (126, 12, 1), (number(one), number(two), len(sent) - before))
    prompt_injection_guard.secrets = tags
    check("no kept reply holds a marker", llm_provider._cache and not leaks(repr(llm_provider._cache)))

    print("\n== a large file, and a join ==")
    limit, file_reader.LARGE_FILE_THRESHOLD_BYTES = file_reader.LARGE_FILE_THRESHOLD_BYTES, 60
    fresh = lambda: {"fileUrl": upload(ORDERS + f"{len(sent) + 100},Nobody,n@n.nn,1,west,0\n", f"big{len(sent)}.csv"), "filename": f"big{len(sent)}.csv"}     # never read before
    for what, typed in {"a large file, an email address": ANA["email"], "a large file, a name": ANA["name"].lower()}.items():
        asked(what, lambda: send("/analyze", {**fresh(), "query": f"sum of amount for {typed}"}), lambda r: r.get("method") == "generated_sql" and number(r) == 126)
    big_join = lambda: send("/multi-table/query", {"datasets": [{"alias": "orders", **fresh()}, tables[1]], "query": f"sum of amount for {ANA['name']} with the city"})
    asked("a join of large files", big_join, lambda r: number(r) == 126)
    file_reader.LARGE_FILE_THRESHOLD_BYTES = limit
    out = asked("a join", big_join, lambda r: number(r) == 126)
    check("the sentence above the join names the person again", ANA["name"] in out["reasoning"], out["reasoning"])
    mode["first_fails"] = True
    asked("a join, first attempt failed", lambda: send("/multi-table/query", {"datasets": tables, "query": f"sum of amount for {ANA['email']}, by city"}), lambda r: number(r) == 126)
    mode["first_fails"] = False

    print("\n== Auto-Analyze: follow-up questions and a chart drawn again ==")
    follow = lambda q, prior: send("/auto-analyze/follow-up", {**orders, "question": q, "priorQa": prior, "insights": [
        {"finding": f"{ANA['email']} buys most.", "action": f"Call {ANA['name']}."}]})
    asked("a follow-up", lambda: follow(f"why does {ANA['email']} buy so much?", []), lambda r: ANA["email"] in r["answer"])
    check("... the step that writes the answer got what was calculated for that person", re.search(r"MASKED_EMAIL_1\s+100", sent[-1]) is not None, sent[-1][-1500:])
    asked("a follow-up to an earlier question and answer", lambda: follow("and in the south?", [
        {"question": f"what about {BOB['name']}, {BOB['phone']}?", "answer": f"{BOB['name']} ({BOB['email']}) spent 12."}]), lambda r: r["success"])
    asked("a chart drawn again", lambda: send("/auto-analyze/chart", {**orders, "title": f"t{len(sent)}", "why": "", "spec": f"bar of amount by region for {ANA['name']}"}),
          lambda r: r["chart"]["resultType"] == "chart" and ANA["name"] in json.dumps(r["chart"]["resultData"]))
    asked("Auto-Analyze itself", lambda: send("/auto-analyze", orders), lambda r: "error" in r)

    print("\n== documents ==")
    def as_asha(fn, *a):
        with owner.acting_for(asha.user_id):
            with privacy.about_document(asha.user_id, SimpleNamespace(pii_report=indexed["piiReport"])):
                return fn(indexed["doc_id"], *a, asha.user_id)
    about = lambda q, name="note.txt": as_asha(rag_service.answer_question, q, name)
    asked("a document question", lambda: about(f"what did {ANA['email'].lower()} order?"), lambda r: ANA["email"].lower() in r["answer"])
    question = sent[-1].split("USER QUESTION:")[1].split("\n")[1]
    check("... the person has the same name in the question and in the passages", "MASKED_EMAIL_1" in question and "Contact MASKED_EMAIL_1 about pumps" in sent[-1], sent[-1][:1500])
    asked("a document whose file name holds an address", lambda: about("what is it about?", f"for {ANA['email']}.txt"), lambda r: r["success"])
    asked("document insights", lambda: as_asha(rag_service.get_insights, f"for {ANA['email']}.txt"), lambda r: r["success"])

    print("\n== history and audit log ==")
    before = len(sent)
    items = send("/history?kind=questions")["items"]
    mine = next(i for i in items if ANA["email"] in i["title"])
    opened = send(f"/history/{mine['id']}")
    check("the history shows the question as it was typed, to the person who typed it", ANA["email"] in opened["question"])
    check("no saved answer shows a name for a value", not any("MASKED_" in json.dumps(send(f"/{'history' if i['type'] == 'answer' else 'results'}/{i['id']}")) for i in items))
    check("opening them asked no AI", len(sent) == before)
    audit_log.flush()
    with db.connect("ast_owner") as c:
        rows = c.execute("SELECT body::text, coalesce(detail, '') FROM audit_entries").fetchall()
        kinds = [json.loads(b) for (b,) in c.execute("SELECT body::text FROM audit_entries WHERE body::text LIKE '%pii_redacted%'").fetchall()]
    bad = [r for r in rows if leaks(" ".join(r))]
    check(f"{len(rows)} audit entries, none with a marker", len(rows) > 50 and not bad, bad[:2])
    failed = [r for r in rows if "MASKED_EMAIL_1" in r[1]]
    check("... the error of a failed attempt is there, with the name in place of the value", bool(failed), [r[1] for r in rows if "error" in r[1]][:3])
    check("... and that a typed question was masked, by kind and count only", any("typed question" in json.dumps(k) for k in kinds) or any("typed question" in r[1] for r in rows), kinds[:2])

    print("\nRESULT:", "all checks passed" if not FAIL else f"{len(FAIL)} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
