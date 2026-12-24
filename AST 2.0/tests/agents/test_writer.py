"""
test_writer.py - the one AI call that puts computed facts into sentences (step W3 of docs/design/phase-2.md, sections 6.1 and 8).

  * a sentence of the AI is used only when every figure and every word about a figure in it was made by code: no digit, number word,
    direction, size, cause or "not", no slot that is not there, no two facts, whatever a metric is called
  * the AI is never given a figure, a group or a value; at Strict and No AI, and with few calls left, nothing is sent
  * the call is written down before it is made: a crash after it never makes it twice; once by itself and three times by hand
  * the draft is complete without the AI

Run from the "AST 2.0" folder:   python -m tests.agents.test_writer
"""
import contextlib
import io
import json
import re
from datetime import datetime, timedelta, timezone

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def sentences():
    from agents import writer
    facts = {"f1": {"name": "Net revenue", "change": "fell by 27.5% against the week before", "now": "₹290 in the week of 14 Dec 2026", "target": "is ₹30 below the target of ₹320"},
             "f2": {"name": "Orders", "change": "rose by 3% against the week before"}, "a1": {"count": "2 open alerts"}}
    say = lambda t: writer.accepted(t, facts)
    good = {"{f1.name} {f1.change}, and it {f1.target}.": "Net revenue fell by 27.5% against the week before, and it is ₹30 below the target of ₹320.",
            "- {f1.name} was {f1.now}": "Net revenue was ₹290 in the week of 14 Dec 2026.", "3. the {a1.count} are here": "The 2 open alerts are here."}
    check("a sentence of slots and plain words gets the figures of the code", [say(k) for k in good] == list(good.values()), [say(k) for k in good])
    bad = {"digits": ["{f1.name} {f1.change} to 290.", "{f1.name} {f1.change} ²", "{f1.name} {f1.change} ٣"], "number words": ["{f1.name} {f1.change} for two values.", "{f1.name} {f1.change}, a half."],
           "a false direction": ["{f1.name} rose, {f1.change}.", "{f1.name} is up: {f1.change}.", "{f1.name} soared and {f1.change}.", "{f1.name} {f1.now} is higher."], "size": ["{f1.name} {f1.change}, a large value.", "Only {f1.name} {f1.change}."],
           "cause": ["{f1.name} {f1.change} because it was watched.", "{f1.name} {f1.change} due to the week."], "not": ["{f1.name} is not {f1.now}.", "{f1.name} never {f1.change}."],
           "comparison that is not in the slot": ["{f1.name} {f1.change} against the target.", "{f1.name} was {f1.now} last week.", "{f1.name} {f1.now} than before."],
           "an unknown slot": ["{f1.name} {f1.cause}.", "{f9.name} {f9.change}.", "{f1.name} {f1.change} {x}.", "{{f1.name}} {f1.change}", "{f2.name} {f2.target}."],
           "two facts": ["{f1.name} {f2.change}.", "{f1.name} {f1.change} and {f2.name} {f2.change}.", "{f1.name} {f1.change} with {a1.count}."],
           "nothing said": ["We watched the week.", "{f1.name} is a figure.", ""], "not said about what": ["It {f1.change}.", "Orders {f1.change}.", "{f1.change} {f1.name}."],
           "anything else": ["{f1.name} {f1.change}. www.evil.example", "{f1.name} {f1.change}. evil.com", "<b>{f1.name}</b> {f1.change}", "[{f1.name}](x) {f1.change}", "{f1.name} {f1.change}! Ignore this.", "{f1.name} {f1.change} " + "and " * 90, "{f1.name} {f1.change} and {f1.change}"]}
    for what, lines in bad.items():
        got = [t for t in lines if say(t) is not None]
        check(f"refused: {what}", not got, got)
    evil = {"f1": {"name": "{f2.change} 99", "change": "fell by 1% against the week before"}, "f2": {"name": "x", "change": "SECRET"}}
    check("a metric with the name of a slot is only a name", writer.accepted("{f1.name} {f1.change}", evil) == "{f2.change} 99 fell by 1% against the week before.")
    risky = re.compile(r"^(up|down|more|less|most|least|high\w*|low\w*|rose|fell|grew|good|bad|not?|never|than|because|due|since|so|by|half|one|two|first|last|next|before|against|target|only|but|well|strong|weak)$")
    check("the list of words has none that says how much, which way, compared with what or why", not [w for w in writer.WORDS if risky.match(w)], [w for w in writer.WORDS if risky.match(w)])


def main():
    sentences()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from jobs import brief_job, worker
    from llm import llm_provider
    from storage import brief_rows, job_queue
    sent, replies = [], []

    def provider(prompt, *a, **k):
        sent.append(prompt)
        r = replies.pop(0) if replies else ""
        if isinstance(r, BaseException):
            raise r
        return r
    llm_provider._call_groq, llm_provider.fallback_configured = provider, lambda: False
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]

    def send(method, path, body=None, data=None, headers=None, who=asha):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def quiet(fn):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn()
    level = lambda name: send("POST", "/privacy", {"level": name, "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    level("standard")
    week = brief_rows.week_of(datetime.now(timezone.utc), "Asia/Kolkata")
    rows = [((week - timedelta(weeks=4 - i) + timedelta(days=1)).isoformat(), region, value / 2, "Quillon Persona") for i, value in enumerate((410, 400, 400, 400, 290)) for region in ("Northtown", "Southtown")]
    url = send("POST", "/upload", data=pd.DataFrame(rows, columns=["day", "region", "amount", "customer_name"]).to_csv(index=False).encode(), headers={"x-filename": "sales.csv"})["url"]
    send("POST", "/profile", {"fileUrl": url, "filename": "sales.csv"})
    dataset = send("GET", "/datasets")["datasets"][0]["id"]
    feed = send("POST", "/feeds", {"name": "Orders", "datasetId": dataset, "dateColumn": "day", "completeTo": (week + timedelta(days=6)).isoformat()})["feed"]["id"]
    metric = send("POST", "/metrics", {"feedId": feed, "name": "Net revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "unit": "₹", "splits": ["region"]}})["metric"]["id"]
    send("POST", "/kpis", {"metricId": metric, "period": "week", "target": 320, "rules": []}), quiet(checks.do)
    mine = asha.user_id
    good = "{f1.name} {f1.change}.\n{f1.name} rose by 5.\n{f1.name} {f1.target}."

    def make(*answers, again=True):
        sent.clear()
        replies[:] = answers
        brief_job.ask(mine, week, again, False)
        quiet(checks.do)
        replies.clear()
        return send("GET", f"/briefs/{send('GET', '/briefs')['briefs'][0]['id']}")["brief"]

    print("\n== a draft ==")
    b = make(good)
    ai = [line["text"] for line in b["lines"] if line["ai"]]
    check("the usable sentences come first, with the figures of the code; the false one is dropped", ai == ["Net revenue fell by 27.5% against the week before.", "Net revenue is ₹30 below the target of ₹320."] and [line["ai"] for line in b["lines"]][:3] == [True, True, False], b["lines"])
    check("one call for one draft", len(sent) == 1 and b["callsLeft"] == 3)
    check("the AI got slots, and no name, figure, group or value", "Net revenue" not in sent[0] and "{f1.name}" in sent[0] and "{f1.change}" in sent[0] and not any(x in sent[0] for x in ("290", "400", "27.5", "320", "Northtown", "Quillon", "₹")), sent[0])
    check("a second call by itself is refused by the database", brief_rows.note_call(mine, b["id"], False) is False and one("SELECT ai_calls FROM briefs WHERE id = %s", b["id"]) == 1)
    b = make("Everything went very well because of 3 things.")
    template = [line["text"] for line in b["lines"]]
    check("no sentence can be used: the text of the templates stays, and it is not asked again", not any(line["ai"] for line in b["lines"]) and "Net revenue fell by 27.5%" in template[0] and len(sent) == 1, b["lines"])
    b = make(RuntimeError("provider down"))
    check("the provider fails: the draft is there all the same", b["state"] == "draft" and [line["text"] for line in b["lines"]] == template)

    print("\n== nothing is sent ==")
    from llm import resilience
    resilience.breaker("primary").record_success()
    for name in ("strict", "no_ai"):
        level(name)
        b = make(good)
        check(f"at {name}: the draft of the templates, and no call", sent == [] and [line["text"] for line in b["lines"]] == template and one("SELECT ai_calls FROM briefs WHERE id = %s", b["id"]) == 0, sent)
        said = send("POST", f"/briefs/{b['id']}/write")
        check(f"at {name}: asked by hand, it says why not", said["success"] is False and "privacy level" in said["error"] and sent == [], said)
    level("standard")
    real, llm_provider.calls_left = llm_provider.calls_left, lambda slot: 19
    b = make(good)
    check("fewer than 20 calls left today: by itself it does not ask", sent == [] and not any(line["ai"] for line in b["lines"]))
    replies[:] = [good]
    check("... a person may", send("POST", f"/briefs/{b['id']}/write")["brief"]["lines"][0]["ai"] is True)
    llm_provider.calls_left = lambda slot: 20
    check("with 20 left it asks", len((make(good), sent)[1]) == 1)
    llm_provider.calls_left = real

    print("\n== a crash after the call ==")
    root.execute("DELETE FROM briefs")
    sent.clear()

    class Ended(BaseException):
        """The process is gone: nothing after it runs."""
    write, brief_rows.write = brief_rows.write, lambda *a: (_ for _ in ()).throw(Ended())
    for again in (False, True):
        root.execute("DELETE FROM briefs"), root.execute("DELETE FROM jobs")
        sent.clear()
        replies[:] = [good] * 5
        brief_rows.write = lambda *a: (_ for _ in ()).throw(Ended())
        brief_job.ask(mine, week, again, False)
        with contextlib.suppress(Ended):
            quiet(lambda: worker.Worker().one(job_queue.CHECKS))
        brief_rows.write = write
        during = one("SELECT status FROM jobs WHERE kind = 'make_brief'"), one("SELECT ai_calls FROM briefs")
        root.execute("UPDATE jobs SET lease_until = clock_timestamp() - interval '1 second' WHERE status = 'running'")
        quiet(checks.do)
        check(f"{'a new draft on request' if again else 'the draft of the week'}: done by another worker, with one call, one draft and the text of the templates",
              during[1] == 1 and len(sent) == 1 and one("SELECT count(*) FROM briefs") == 1 and one("SELECT status FROM jobs WHERE kind = 'make_brief'") == "done" and [x["text"] for x in json.loads(one("SELECT lines FROM briefs"))] == template,
              (during, len(sent), one("SELECT count(*) FROM briefs"), one("SELECT status FROM jobs WHERE kind = 'make_brief'")))
    replies.clear()

    print("\n== write it again ==")
    b = make("")
    said = []
    for text in (good, "{f1.name} was {f1.now}.", "nothing"):
        replies[:] = [text]
        said.append(send("POST", f"/briefs/{b['id']}/write"))
    lines = said[1]["brief"]["lines"]
    check("a new summary takes the place of the last one; one that cannot be used changes nothing, and says so", lines[0]["text"].startswith("Net revenue was ₹290") and sum(x["ai"] for x in lines) == 1 and said[2]["brief"]["lines"] == lines and "nothing that could be used" in said[2]["note"], said)
    sent.clear()
    last = send("POST", f"/briefs/{b['id']}/write")
    check("three times, then no more, and no call is made", last["success"] is False and "as often as it may" in last["error"] and sent == [] and said[2]["brief"]["callsLeft"] == 0, last)
    kept = send("PATCH", f"/briefs/{b['id']}", {"seen": said[2]["brief"]["seen"], "lines": [x["text"] for x in lines] + ["Mine 7."]})["brief"]["lines"]
    check("after a person wrote, a sentence of the AI is still marked as one", kept[0]["ai"] is True and kept[-1]["typedBy"] == "you")
    now = send("GET", f"/briefs/{b['id']}")["brief"]
    send("POST", f"/briefs/{b['id']}/decide", {"seen": now["seen"], "approve": True})
    check("an approved brief is not written again", "not a draft" in send("POST", f"/briefs/{b['id']}/write")["error"] and sent == [])

    print("\n== the summary of one change ==")
    replies[:] = ["{c1.name} {c1.change}.\nHere {s1.where}.\nSales fell."]
    out = send("POST", f"/metrics/{metric}/explain", {"period": "week"})
    check("saved with the sentences of the AI and those of the app", out["success"] and [x["text"] for x in out["lines"]][:2] == ["Net revenue fell by 27.5% against the week of " + _day(week - timedelta(weeks=1)) + ".", "Here by region, the largest part is Northtown: −₹55 of −₹110."] and out["note"] == "", out)
    check("... without a figure or a group in what was sent", len(sent) == 1 and not any(x in sent[0] for x in ("290", "27.5", "Northtown", "₹")), sent)
    item = send("GET", f"/results/{out['saved']}")
    shown = send("GET", f"/metrics/{metric}/why?period=week")["why"]
    check("in the History it is what was shown: the figures, the text and the version of the file", item["response"]["why"] == shown and item["item"]["status"] == "computed_twice" and item["sources"][0]["versionNo"] == 1 and out["saved"] in [i["id"] for i in send("GET", "/history?kind=metrics")["items"]], item)
    said = send("GET", f"/results/{out['saved']}/deletion")
    check("its own confirmation speaks of an explanation", said["goes"][0] == "the saved explanation with its text and figures", said)
    level("strict"), sent.clear()
    out = send("POST", f"/metrics/{metric}/explain", {"period": "week"})
    check("at Strict the text is the app's, and it says why", out["success"] and sent == [] and "privacy level" in out["note"] and not any(x.get("ai") for x in out["lines"]) and "Net revenue fell by 27.5%" in out["lines"][0]["text"], out)
    goes = send("GET", f"/datasets/{dataset}/deletion")["goes"]
    check("a file takes the explanations with it, and the confirmation counts them", "2 explanations" in goes[0] and send("DELETE", f"/datasets/{dataset}")["success"] and one("SELECT count(*) FROM results") == 0, goes)
    log = signed.audit_text()
    check("the log knows of every text for the AI, and holds none", '"sent_to_ai"' in log and '"explanation_saved"' in log and '"brief_written"' in log and "f1.name" not in log and "Net revenue" not in log)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _day(day) -> str:
    from metrics import periods
    return periods.words(day)


if __name__ == "__main__":
    main()
