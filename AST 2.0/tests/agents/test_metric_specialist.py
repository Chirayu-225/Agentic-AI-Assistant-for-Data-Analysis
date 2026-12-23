"""
test_metric_specialist.py - metrics by typing, suggestions, and a saved metric that is named in a question (step M3 of docs/design/phase-2.md).

  * a reply that is no JSON, names a column that is not there, adds a formula: refused, asked once more, then an honest sentence
  * nothing is saved before a person saves it; at most 2 calls for words and 1 for suggestions
  * personal data of the table and of what was typed is in no text for the AI; at Strict no value of a filter is
  * a question that names a metric uses its saved definition, says so with the version, and is checked twice as before
  * a ratio is divided after the check, sorted and cut by its own value; a part of 0 gives no value
  * a question without a metric is sent exactly as before

Run from the "AST 2.0" folder:   python -m tests.agents.test_metric_specialist
"""
import contextlib
import io
import json

import pandas as pd

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
sent, replies = [], []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from analysis import plan_verify
    from llm import llm_provider

    def provider(prompt, *a, **k):
        sent.append(prompt)
        return replies.pop(0) if replies else '{"unsupported": true}'
    llm_provider._call_groq, llm_provider.fallback_configured = provider, lambda: False
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)

    def send(method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        llm_provider.cached_llm_call.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            return asha.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def asked(body, *answers, path="/metrics/from-words"):
        sent.clear()
        replies[:] = [a if isinstance(a, str) else json.dumps(a) for a in answers]
        out = send("POST", path, body)
        replies.clear()
        return out

    table = pd.DataFrame({"day": pd.date_range("2026-11-02", periods=40).strftime("%Y-%m-%d"), "amount": [float(10 + i) for i in range(40)], "cost": [0.0 if i % 4 == 3 else 5.0 for i in range(40)],
                          "region": ["North", "South", "East", "West"] * 10, "status": ["paid", "paid", "paid", "cancelled", "paid"] * 8, "customer_name": [f"Quillon Person{chr(97 + i)}" for i in range(20)] * 2})
    file = {"fileUrl": send("POST", "/upload", data=table.to_csv(index=False).encode(), headers={"x-filename": "sales.csv"})["url"], "filename": "sales.csv"}
    send("POST", "/profile", file)
    dataset = send("GET", "/datasets")["datasets"][0]["id"]
    feed = send("POST", "/feeds", {"name": "Sales", "datasetId": dataset, "dateColumn": "day", "completeTo": "2026-12-11"})["feed"]["id"]
    good = {"name": "Net revenue", "calculation": {"agg": "sum", "column": "amount"}, "dividedBy": None, "filters": [{"column": "status", "op": "!=", "value": "cancelled"}], "splits": ["region"], "unit": "₹", "better": "higher"}
    words = lambda text="revenue without cancelled orders": {"feedId": feed, "text": text}
    count = lambda t: root.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    print("== a file with much personal data ==")
    outs = asked(words(), good), asked({"feedId": feed}, [good], path="/metrics/suggestions")
    check("nothing is sent before somebody allowed the AI for it", not sent and all("Nothing was sent" in o["error"] for o in outs), outs)
    level = lambda name: send("POST", "/privacy", {"level": name, "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    level("standard")

    print("\n== words to a definition ==")
    out = asked(words(), "Here it is: " + json.dumps(good))
    check("one call gives the definition, and code writes it in words", len(sent) == 1 and out["written"]["name"] == "Net revenue" and out["written"]["sentence"] == "Sum of amount, only rows where status is filled and is not “cancelled”, by day.", out)
    check("nothing is saved", count("metrics") == 0)
    wrong = {"no JSON": "sum the amount", "a column that is not there": {**good, "calculation": {"agg": "sum", "column": "profit"}}, "a formula": {**good, "formula": "amount*2"}, "code": "```python\nimport os\n```",
             "text to add up": {**good, "calculation": {"agg": "sum", "column": "region"}}, "personal data to split by": {**good, "splits": ["customer_name"]}, "another date column": {**good, "date": "region"},
             "an aggregate nobody knows": {**good, "calculation": {"agg": "stddev", "column": "amount"}}}
    for label, reply in wrong.items():
        out = asked(words(), reply, good)
        check(f"refused, and the second reply is used: {label}", len(sent) == 2 and out.get("written", {}).get("name") == "Net revenue" and "was refused" in sent[1], (out, len(sent)))
        out = asked(words(), reply, reply, good)
        check("... twice: an honest sentence, and no third call", len(sent) == 2 and out["success"] is False and "use the form" in out["error"], (out, len(sent)))
    out = asked(words("the mood of customers"), {"unsupported": True}, good)
    check("what cannot be a metric: one call and the same sentence", len(sent) == 1 and "use the form" in out["error"], out)
    out = asked(words(), {**good, "filters": [{"column": "status", "op": "=", "value": "Cancelled"}]})
    check("a value that no row has is pointed out", "No row has “Cancelled” in status" in out["written"]["note"], out)
    check("empty words cost no call", asked(words("  "))["success"] is False and not sent)

    print("\n== personal data ==")
    out = asked(words("revenue of quillon persona, mail to typed@example.com"), {**good, "name": "Revenue of MASKED_NAME_1", "filters": [{"column": "customer_name", "op": "=", "value": "MASKED_NAME_1"}]})
    everything = " ".join(sent).lower()
    check("neither the names in the table nor what was typed goes to the AI", sent and "quillon" not in everything and "typed@" not in everything, sent[:1])
    check("... and here the filter has the real value again", out["success"] and out["written"]["definition"]["filters"][0]["value"] == "Quillon Persona", out)
    asked(words(), {**good, "splits": ["customer_name"]}, good)
    check("the repair text has no value of the table either", "quillon" not in " ".join(sent).lower())

    print("\n== suggestions ==")
    many = [good, {**good, "name": "Copy"}, {**good, "name": "Orders", "calculation": {"agg": "count", "column": None}, "filters": []}, {**good, "name": "Profit", "calculation": {"agg": "sum", "column": "profit"}}, "text",
            {**good, "name": "orders", "calculation": {"agg": "avg", "column": "amount"}}] + [{**good, "name": f"M{i}", "filters": [{"column": "amount", "op": ">", "value": i}]} for i in range(10)]
    out = asked({"feedId": feed}, many, path="/metrics/suggestions")
    check("one call; twins, names that are taken and wrong ones are left out; never more than 8 are looked at", len(sent) == 1 and [s["name"] for s in out["suggestions"]] == ["Net revenue", "Orders", "M0", "M1"], out)
    check("no personal data, and nothing is saved", "quillon" not in sent[0].lower() and count("metrics") == 0)
    out = asked({"feedId": feed}, "I cannot", path="/metrics/suggestions")
    check("no usable reply: a sentence, and no second call", len(sent) == 1 and "Use the form" in out["error"], out)

    print("\n== a metric in a question ==")
    save = lambda raw: send("POST", "/metrics", {"feedId": feed, "name": raw["name"], "definition": {k: v for k, v in raw.items() if k != "name"}})["metric"]
    net = save(good)
    save({**good, "name": "Revenue", "filters": []})
    margin = save({**good, "name": "Earned per cost", "dividedBy": {"agg": "sum", "column": "cost"}, "filters": [], "unit": ""})
    question = lambda text, *answers: asked({**file, "query": text}, *answers, path="/analyze")
    paid = table[table["status"] != "cancelled"]
    out = question("what is the net revenue by region?", {"select": [{"column": "region"}, {"metric": "Net revenue"}], "group_by": ["region"], "order_by": [{"by": "Net revenue", "dir": "desc"}]})
    expected = paid.groupby("region")["amount"].sum().sort_values(ascending=False)
    check("the saved filter is in it although the AI wrote none", [(r["region"], r["net_revenue"]) for r in out["resultData"]] == list(expected.items()), out)
    check("... checked twice, and the answer says which definition", out["verification"]["status"] == "verified" and "Uses your definition of Net revenue, version 1" in out["basis"] and out["metric"] == {"id": net["id"], "name": "Net revenue", "version": 1}, out)
    check("the AI saw only the longer name that was meant", "- Net revenue:" in sent[0] and "- Revenue:" not in sent[0] and "Earned" not in sent[0])
    kept = send("GET", f"/history/{out['saved']['id']}")
    check("the saved answer says it too", "version 1" in str(kept), kept)
    out = question("what is the revenue?", {"select": [{"metric": "Revenue"}]})
    check("a metric without a filter: its own", list(out["resultData"][0].values()) == [table["amount"].sum()] and "definition of Revenue, version 1" in out["basis"], out)
    out = question("net revenue excluding South", {"select": [{"metric": "Net revenue"}]})
    check("a condition of the question that was dropped is not hidden by the filter of the metric", out["verification"]["status"] == "unverified" and "excluding" in str(out["verification"]), out)
    out = question("net revenue in South", {"select": [{"metric": "Net revenue"}], "filters": [{"column": "region", "op": "=", "value": "South"}]})
    check("both conditions count", list(out["resultData"][0].values()) == [paid[paid["region"] == "South"]["amount"].sum()] and out["verification"]["status"] == "verified", out)
    for label, plan in {"another name": {"select": [{"metric": "Secret"}]}, "beside another calculation": {"select": [{"metric": "Net revenue"}, {"agg": "count", "column": None}]}, "with a formula": {"select": [{"metric": "Net revenue", "formula": "x*2"}]}}.items():
        out = question("what is the net revenue?", plan, {"select": [{"metric": "Net revenue"}]})
        check(f"refused, then repaired: {label}", len(sent) == 2 and out["success"] and "version 1" in out["basis"], (out, len(sent)))
    out = question("what is the net revenue?", {"select": [{"agg": "sum", "column": "amount", "as": "x"}]})
    check("the AI wrote its own calculation: the answer says that it is not yours", "does not use your saved definition of Net revenue" in out["basis"] and "metric" not in out, out)
    send("PATCH", f"/metrics/{net['id']}", {"version": 1, "name": "Net revenue", "description": "", "definition": {**{k: v for k, v in good.items() if k != "name"}, "filters": []}})
    out = question("what is the net revenue?", {"select": [{"metric": "Net revenue"}]})
    check("after a change: the new definition and version 2", list(out["resultData"][0].values()) == [table["amount"].sum()] and "version 2" in out["basis"], out)

    print("\n== a ratio ==")
    ask_ratio = lambda **more: question("earned per cost by region", {"select": [{"column": "region"}, {"metric": "Earned per cost", "as": "r"}], "group_by": ["region"], **more})
    g = table.groupby("region")[["amount", "cost"]].sum()
    right = (g["amount"] / g["cost"].where(g["cost"] != 0))
    out = ask_ratio(order_by=[{"by": "r", "dir": "desc"}])
    got = [(r["region"], r["earned_per_cost"]) for r in out["resultData"]]
    check("divided per group, sorted by the ratio, and nothing divided by 0", got == [(k, v) for k, v in right.dropna().sort_values(ascending=False).items()] + [("West", None)] and set(out["resultData"][0]) == {"region", "earned_per_cost"}, out)
    out = ask_ratio(order_by=[{"by": "r", "dir": "asc"}], limit=1)
    check("the smallest one, cut after the division", [r["region"] for r in out["resultData"]] == [right.idxmin()], out)
    real = plan_verify.reference_execute

    def differs(*a):
        frame = real(*a)
        frame["earned_per_cost"] = frame["earned_per_cost"] + 1
        return frame
    plan_verify.reference_execute = differs
    out = ask_ratio()
    plan_verify.reference_execute = real
    check("two computations that differ: no figure", out["success"] is False and not out.get("resultData") and "can't verify" in out["error"], out)

    print("\n== a question without a metric ==")
    question("how much was sold in each region?", {"select": [{"column": "region"}, {"agg": "sum", "column": "amount", "as": "total"}], "group_by": ["region"]})
    from analysis.plan_service import build_plan_prompt
    check("its text says nothing of saved metrics", "Saved metrics" not in sent[0] and '"metric"' not in sent[0] and build_plan_prompt("S", "Q") == build_plan_prompt("S", "Q", metrics=""))

    print("\n== the levels ==")
    save({**good, "name": "Paid part"})
    save({**good, "name": "One buyer", "filters": [{"column": "customer_name", "op": "=", "value": "Quillon Persona"}]})
    question("what is the one buyer?", {"select": [{"metric": "One buyer"}]})
    check("Standard: the value of a filter on personal data is left out all the same", "customer_name has certain values" in sent[0] and "quillon" not in sent[0].lower(), sent[:1])
    question("what is the paid part?", {"select": [{"metric": "Paid part"}]})
    check("Standard: another value is there", "“cancelled”" in sent[0])
    level("strict")
    out = question("what is the paid part?", {"select": [{"metric": "Paid part"}]})
    check("Strict: it works, and no value is sent", out["success"] and "status has certain values" in sent[0] and not [v for v in ("cancelled", "north", "2026-11") if v in sent[0].lower()] and "version 1" in out["basis"], (out, sent[:1]))
    out = asked(words("revenue by status"), good)
    check("Strict: words work too, without a value", out["success"] and not [v for v in ("cancelled", "north") if v in sent[0].lower()], (out, sent[:1]))
    level("no_ai")
    outs = asked(words(), good), asked({"feedId": feed}, [good], path="/metrics/suggestions")
    check("No AI: nothing is sent, and it says why", not sent and all("No AI" in o["error"] for o in outs), outs)

    print("\n" + (f"{len(FAIL)} FAILED: {FAIL}" if FAIL else "DONE - all passed"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
