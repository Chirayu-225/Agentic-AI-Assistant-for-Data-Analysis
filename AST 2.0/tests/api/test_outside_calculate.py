"""
test_outside_calculate.py - calculations for an AI program outside of this app (outside/calculate.py; docs/design/mcp-a2a.md, step X5).

  * the plans of the evaluation questions give the same figures as the page, or are refused because the file is about people or rows are listed
  * rows, unknown columns, private columns, nonsense and huge plans are refused in words; when two calculations disagree, nothing is given
  * at most 30 seconds and one at a time for each person; a slow one is not saved
  * saved before it is given, with the token; opened again from History; deleted with its dataset; ending the token keeps it
  * an editor or owner with the right to calculate, and only while the owner's switch says Figures

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_calculate
"""
import contextlib
import csv
import io
import json
import math
import os
import sys
import threading
import time

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SALES = b"region,shop no,day,amount,remark\n" + b"".join(b"%s,Shop %d,2024-0%d-01,%d,note %d\n" % (r, i % 3, i % 9 + 1, i * 10, i) for i in range(1, 61) for r in (b"North", b"South"))
PEOPLE = b"customer_name,team,amount\n" + b"".join(b"Zanzibar Person%d,%s,%d\n" % (i, b"East" if i % 2 else b"West", i) for i in range(40))
SUM = {"select": [{"column": "region"}, {"agg": "sum", "column": "amount", "as": "total"}], "group_by": ["region"], "order_by": [{"by": "region"}]}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b or str(a) == str(b)


def answers_of_the_page():
    """(the file, its content, the plan, the figures) of every evaluation question that the page answers with a plan. The recorded replies stand in for the AI."""
    from analysis import analysis_service
    from evaluation import eval_gate
    from evaluation.llm_cassette import Cassette, Written
    from execution.sandbox_limits import SandboxResult
    sandbox, analysis_service.run_sandboxed = analysis_service.run_sandboxed, lambda *x, **k: SandboxResult(False, error="timed out")       # code is not what is compared here
    base = os.path.join(HERE, "eval_data", "gate")
    for suite in json.load(open(os.path.join(base, "gate.json"), encoding="utf-8"))["suites"]:
        path = os.path.normpath(os.path.join(base, suite["dataset"]))
        content = eval_gate.decide(open(path, "rb").read(), suite.get("decided"))        # the recorded replies are about the decided file
        with open(os.path.normpath(os.path.join(base, suite["questions"])), encoding="utf-8-sig", newline="") as f:
            questions = [r["question"] for r in csv.DictReader(f)]
        with (Written(os.path.join(base, suite["replies"])) if suite.get("replies") else Cassette(os.path.join(base, "cassettes", suite["name"] + ".json"))).installed():
            for question in questions:
                out = analysis_service.run_analysis(content, os.path.basename(path), question, session_id="gate")
                if out.get("success") and out.get("method") == "query_plan":
                    yield os.path.basename(path), content, out
    analysis_service.run_sandboxed = sandbox


def main():
    db = signed.database()
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from analysis import plan_verify, query_plan
    from audit import audit_store
    from llm import llm_provider
    from outside import calculate, calls, files, leaving, summaries
    from storage import datasets, saved
    from fastapi.testclient import TestClient
    root = db.connect("ast_owner", autocommit=True)
    plain = TestClient(api.app)
    asha, ben, cleo = (signed.client(api, n) for n in ("asha", "ben", "cleo"))

    def page(who, method, path, **body):
        with contextlib.redirect_stdout(log):
            return who.request(method, path, headers=H, **({"json": body} if method in ("POST", "PATCH") else {}))

    def upload(who, name, data):
        with contextlib.redirect_stdout(log):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
            for path in ("/privacy/preview", "/profile"):
                who.post(path, headers=H, json={"fileUrl": url, "filename": name})
        return url

    def ask(token, path="/outside/calculate", **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return plain.post(path, content=json.dumps(body), headers={"authorization": f"Bearer {token}", "content-type": "application/json"})
    make = lambda who, rights=("read", "compute"): page(who, "POST", "/outside-tokens", name="Desk Helper", rights=list(rights), days=30).json()
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer")
    a, b, c = (who.within(team) for who in (asha, ben, cleo))
    space = signed.space(team, "asha", "owner")
    for name, data in (("sales.csv", SALES), ("people.csv", PEOPLE)):
        people = upload(a, name, data)
    of = lambda: {x.name: str(x.id) for x in datasets.list_all(space)[0]}
    ids = of()
    page(a, "POST", "/privacy/outside", outside="figures")
    allow_people = lambda: page(a, "POST", "/privacy/allow", fileUrl=people, filename="people.csv")          # changing the switch ends every yes
    allow_people()
    made = make(a)
    token = made["token"]
    saved_ones = lambda: root.execute("SELECT count(*) FROM results WHERE kind = 'outside_calculation'").fetchone()[0]

    print("== the same figures as on the page ==")
    with contextlib.redirect_stdout(log):
        known = list(answers_of_the_page())
        for name, content in {n: x for n, x, _ in known}.items():
            url = upload(a, name, content)
            page(a, "POST", "/privacy/allow", fileUrl=url, filename=name)
    ids = of()
    asked_ai = []
    llm_provider._call_groq = lambda prompt, *x, **k: asked_ai.append(prompt) or "[]"
    equal, other, refused = 0, [], {}
    for name, _, out in known:
        r = ask(token, dataset_id=ids[name], plan=out["plan"]).json()
        if not r["success"]:
            why = r["error"]
            refused[why] = refused.get(why, 0) + 1
            if why not in (summaries.LISTS_ROWS, summaries.PRIVATE, summaries.ONE_PERSON, summaries.TOO_FEW, summaries.ROWS_IN_ALL_BUT_NAME, summaries.BY_NONE) and not why.startswith(summaries.BY_THESE):
                other.append((name, out["plan"], why))
            continue
        want = out["resultData"] if out["resultType"] == "table" else [{r["columns"][0]: out["resultData"]}]
        if any("together" in n or "left empty" in n for n in r["notes"]):
            refused["small groups together"] = refused.get("small groups together", 0) + 1
        elif min(len(want), leaving.MOST_ROWS) == len(r["rows"]) and r["row_count"] == out.get("totalRowCount", 1) and all(same(w[k], v) for w, row in zip(want, r["rows"]) for k, v in zip(r["columns"], row)):
            equal += 1
        else:
            other.append((name, out["plan"], want[:3], r["rows"][:3]))
    print(f"     {len(known)} plans: {equal} the same, not given as on the page: {refused}")
    check("every plan of the evaluation gives the page's figures and the same number of rows, or is refused for a rule", not other and equal >= 10 and equal + sum(refused.values()) == len(known), other)

    print("\n== one calculation ==")
    before = saved_ones()
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM).json()
    check("figures, their check, the plan and a link", r["success"] and r["columns"] == ["region", "total"] and r["rows"] == [["North", 18300], ["South", 18300]] and r["checked"] == str(calculate.CHECKED)
          and "/history/result/" in r["page"] and r["plan"]["group_by"] == ["region"] and r["row_count"] == 2, r)
    item = r["page"].rsplit("/", 1)[1]
    row = root.execute("SELECT kind, outside_token::text, title FROM results WHERE id = %s", (item,)).fetchone()
    check("it is saved, with the token, before it is given", saved_ones() == before + 1 and row == ("outside_calculation", made["id"], "sum of amount for each region"), row)
    opened = page(a, "GET", f"/results/{item}").json()
    check("the page shows the same figures and who asked", [list(x.values()) for x in opened["response"]["resultData"]] == r["rows"] and opened["response"]["program"] == "Desk Helper" and opened["item"]["status"] == "cross_checked", opened)
    listed = page(a, "GET", "/history?kind=outside").json()["items"]
    check("it has its own tab in History", item in [i["id"] for i in listed] and {i["kind"] for i in listed} == {"outside_calculation"})
    again = ask(token, "/outside/get-answer", type="result", id=item).json()
    check("the program can read it again", again.get("rows") == r["rows"], again)
    check("the plan of a result can be asked again", ask(token, dataset_id=ids["sales.csv"], plan=r["plan"]).json()["rows"] == r["rows"])
    r = ask(token, dataset_id=ids["sales.csv"], plan={"select": [{"column": "shop_no"}, {"agg": "count"}], "group_by": ["shop_no"], "filters": [{"column": "region", "op": "=", "value": "North"}]}).json()
    check("... also with a condition", ask(token, dataset_id=ids["sales.csv"], plan=r["plan"]).json()["rows"] == r["rows"] and len(r["rows"]) == 3, r)
    title = root.execute("SELECT title FROM results WHERE id = %s", (r["page"].rsplit("/", 1)[1],)).fetchone()[0]
    check("the title has no value of a condition", title == "number of rows for each shop_no, with conditions", title)
    audit_store.flush()
    texts = [str(x) for x in root.execute("SELECT body FROM audit_entries").fetchall()]
    calls_kept = [t for t in texts if "'calculate'" in t or '"calculate"' in t]
    check("the audit entry names the tool, not the plan", calls_kept and not any("shop no" in t or "North" in t for t in calls_kept), calls_kept[-1:])

    print("\n== refused in words ==")
    before = saved_ones()
    nested = {"select": []}
    for _ in range(400):
        nested = {"select": [nested]}
    for label, name, plan, want in (
        ("a list of rows", "sales.csv", {"select": [{"column": "region"}, {"column": "amount"}]}, summaries.LISTS_ROWS),
        ("a column that is not there", "sales.csv", {"select": [{"agg": "sum", "column": "secret"}]}, "unknown column"),
        ("rows named by their text", "sales.csv", {"select": [{"column": "remark"}, {"column": "region"}, {"agg": "sum", "column": "amount"}], "group_by": ["remark", "region"]}, summaries.ROWS_IN_ALL_BUT_NAME),
        ("a private column", "people.csv", {"select": [{"column": "customer_name"}, {"agg": "sum", "column": "amount"}], "group_by": ["customer_name"]}, summaries.PRIVATE),
        ("a private column in a condition", "people.csv", {"select": [{"agg": "sum", "column": "amount"}], "filters": [{"column": "customer_name", "op": "=", "value": "Zanzibar Person7"}]}, summaries.PRIVATE),
        ("one person's row by its amount", "people.csv", {"select": [{"agg": "count"}], "filters": [{"column": "amount", "op": "=", "value": 7}]}, summaries.BY_THESE),
        ("half a letter", "sales.csv", {"select": [{"agg": "count"}], "filters": [{"column": "region", "op": "=", "value": "\ud800"}]}, summaries.DID_NOT_RUN),
        ("SQL in place of a plan", "sales.csv", {"sql": "SELECT * FROM t"}, "unknown key"),
        ("an empty plan", "sales.csv", {}, "select"),
        ("a plan inside a plan, 400 deep", "sales.csv", nested, "select"),
        ("a very long plan", "sales.csv", {"select": [{"agg": "count"}], "filters": [{"column": "region", "op": "in", "value": ["x" * 50] * 300}]}, calculate.TOO_LONG),
        ("numbers that are none", "sales.csv", {"select": [{"agg": "count"}], "limit": "many"}, "limit"),
    ):
        r = ask(token, dataset_id=ids[name], plan=plan)
        check(f"refused: {label}", r.status_code == 200 and r.json()["success"] is False and want in r.json()["error"] and "Zanzibar" not in r.text, (r.status_code, r.text[:300]))
    check("another field is refused", ask(token, dataset_id=ids["sales.csv"], plan=SUM, workspace="x").status_code == 422)
    check("nothing of it was saved", saved_ones() == before)
    r = ask(token, dataset_id=ids["people.csv"], plan={"select": [{"column": "team"}, {"agg": "avg", "column": "amount"}], "group_by": ["team"]}).json()
    check("a file about people still gives large groups", r["success"] and len(r["rows"]) == 2, r)
    check("... and its saved calculation is for the page only", "rows" not in ask(token, "/outside/get-answer", type="result", id=r["page"].rsplit("/", 1)[1]).json())

    print("\n== nothing unsure leaves ==")
    before, real_verify = saved_ones(), plan_verify.verify
    plan_verify.verify = lambda *x: plan_verify.Verification("disagreement", ["x"], [])
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM).json()
    check("the two calculations disagree: no figure", r == {"success": False, "error": summaries.DISAGREE} and saved_ones() == before, r)
    plan_verify.verify = lambda *x: plan_verify.Verification("unverified", ["x"], [])
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM).json()
    check("the second one could not run: it says so, on the page too", r["checked"] == str(calculate.ONCE) and page(a, "GET", "/results/" + r["page"].rsplit("/", 1)[1]).json()["item"]["status"] == "not_checked", r)
    plan_verify.verify = real_verify
    real_save = saved.save_result

    def cannot(*x, **k):
        raise OSError("disk full at C:\\secret")
    before = saved_ones()
    saved.save_result = cannot
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM)
    saved.save_result = real_save
    check("it cannot be saved: nothing is given", "18300" not in r.text and "secret" not in r.text and r.json().get("success") is not True and saved_ones() == before, r.text)

    print("\n== time and turns ==")
    real_run, go = query_plan.execute_plan, threading.Event()
    query_plan.execute_plan = lambda *x, **k: (go.wait(20), real_run(*x, **k))[1]
    calculate.MOST_S, usual = 1, calculate.MOST_S
    before, t0 = saved_ones(), time.monotonic()
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM).json()
    check("too slow: an answer in time, without figures", r == {"success": False, "error": calculate.TOO_SLOW} and time.monotonic() - t0 < 10, (r, time.monotonic() - t0))
    r = ask(make(a)["token"], dataset_id=ids["sales.csv"], plan=SUM).json()
    check("while it still runs: no second one for this person, with no other token", r == {"success": False, "error": calculate.BUSY}, r)
    of_ben, said = make(b)["token"], []
    beside = threading.Thread(target=lambda: said.append(ask(of_ben, dataset_id=ids["sales.csv"], plan=SUM).json()))
    calculate.MOST_S = usual
    beside.start()
    time.sleep(1)
    go.set()
    beside.join(30)
    check("another person has a turn of their own", said and said[0]["success"], said)
    query_plan.execute_plan = real_run
    end = time.monotonic() + 15
    while (r := ask(token, dataset_id=ids["sales.csv"], plan=SUM).json()).get("error") == calculate.BUSY and time.monotonic() < end:
        time.sleep(0.2)
    check("the turn is free again, and the slow one was not saved", r["success"] and saved_ones() == before + 2, (r, saved_ones() - before))

    print("\n== who may ==")
    r = ask(make(a, ["read"])["token"], dataset_id=ids["sales.csv"], plan=SUM)
    check("a token without this right", "18300" not in r.text and r.json().get("success") is not True, r.text)
    check("a viewer cannot make a token with it", not make(c).get("token"))
    page(a, "POST", "/workspace/role", person=str(ben.user_id), role="viewer")
    r = ask(of_ben, dataset_id=ids["sales.csv"], plan=SUM)
    check("an editor who became a viewer", "18300" not in r.text and r.json().get("success") is not True, r.text)
    own = signed.client(api, "eve")
    page(own, "POST", "/privacy/outside", outside="figures")
    r = ask(make(own)["token"], dataset_id=ids["sales.csv"], plan=SUM).json()
    check("the id of another workspace is like none", r == {"success": False, "error": files.NO_DATASET}, r)
    level = lambda to: page(a, "POST", "/privacy", level=to, backup="not_high", highRisk="ask", viewersDownload=False)
    before, real_run = saved_ones(), query_plan.execute_plan
    query_plan.execute_plan = lambda *x, **k: (level("strict"), real_run(*x, **k))[1]
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM)
    query_plan.execute_plan = real_run
    check("an owner chooses Strict while it is calculated: nothing is given or saved", "18300" not in r.text and saved_ones() == before, r.text)
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM)
    check("at the level Strict: refused", r.json() == {"success": False, "error": leaving.NOT_AT_STRICT}, r.text)
    level("standard")
    allow_people()
    of_people = {"select": [{"agg": "count"}]}
    given = ask(token, dataset_id=ids["people.csv"], plan=of_people).json()
    before, real_run = saved_ones(), query_plan.execute_plan
    refuse = lambda to: page(a, "POST", "/privacy", level="standard", backup="not_high", highRisk=to, viewersDownload=False)
    query_plan.execute_plan = lambda *x, **k: (refuse("refuse"), real_run(*x, **k))[1]
    r = ask(token, dataset_id=ids["people.csv"], plan=of_people).json()
    query_plan.execute_plan = real_run
    refuse("ask")
    check("an owner holds back such files while one is calculated with: nothing is given or saved", given["success"] and r == {"success": False, "error": files.CHANGED} and saved_ones() == before, (given, r))
    noted = lambda: root.execute("SELECT count(*) FROM audit_entries WHERE body::text LIKE '%outside_call_refused%'").fetchone()[0]
    before = noted()
    summaries.summarise, real = lambda *x: 1 / 0, summaries.summarise
    r = ask(token, dataset_id=ids["sales.csv"], plan=SUM)
    summaries.summarise = real
    audit_store.flush()
    check("a call that fails inside is noted too, and says nothing of the failure", noted() == before + 1 and "division" not in r.text and r.json().get("success") is not True, (noted() - before, r.text))

    print("\n== deleting ==")
    page(a, "DELETE", f"/outside-tokens/{made['id']}")
    check("ending the token keeps the calculation", page(a, "GET", f"/results/{item}").json()["success"])
    root.execute("DELETE FROM outside_tokens WHERE id = %s", (made["id"],))
    row = root.execute("SELECT outside_token FROM results WHERE id = %s", (item,)).fetchone()
    check("... also when the ended token is cleared away", row == (None,), row)
    words = json.dumps(page(a, "GET", f"/datasets/{ids['sales.csv']}/deletion").json())
    check("deleting the file says that calculations go with it", "calculation" in words and "AI program" in words, words)
    one = page(a, "GET", f"/results/{item}/deletion").json()
    check("deleting one says what the program keeps", "keeps what it got" in json.dumps(one), one)
    token = make(a)["token"]
    allow_people()
    saved.save_result = lambda *x, **k: (page(a, "DELETE", f"/datasets/{ids['people.csv']}"), real_save(*x, **k))[1]
    r = ask(token, dataset_id=ids["people.csv"], plan={"select": [{"agg": "count"}]}).json()
    saved.save_result = real_save
    check("deleted just before saving: like a file that never existed", r == {"success": False, "error": files.NO_DATASET}, r)
    page(a, "DELETE", f"/datasets/{ids['sales.csv']}")
    left = root.execute("SELECT count(*) FROM results r WHERE kind = 'outside_calculation' AND NOT EXISTS (SELECT 1 FROM result_sources s WHERE s.result_id = r.id)").fetchone()[0]
    check("the calculations went with the file", not page(a, "GET", f"/results/{item}").json()["success"] and left == 0)
    check("no AI was asked", not asked_ai, asked_ai[:1])
    root.close()
    print("\nDONE - " + ("ALL CHECKS PASS" if not FAIL else f"{len(FAIL)} FAILURE(S): {FAIL}"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
