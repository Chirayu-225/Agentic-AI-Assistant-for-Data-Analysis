"""
test_outside_cleaning.py - what an AI program outside of this app is told about open points in the cleaning (step 10 of docs/design/cleaning-engine.md).

  * list_data, describe_dataset, calculate and get_answer say it; the first two and the last one with Strict too
  * numbers, names of columns and fixed sentences: no value, no example, no kind of a point, no name of a person
  * of a file about people that belongs together with others the sentence is always the same; of one that waits for a yes nothing is said
  * no tool answers a question or approves anything, and asking starts no clock for an owner

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_cleaning
"""
import contextlib
import io
import json
import sys

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
# two open points: the order of the days, and a word that can stand for “missing”
OPEN = ("region,amount,day,grade\n" + "".join(f"{'North' if i % 2 else 'South'},{i * 10},0{i % 9 + 1}/0{i % 7 + 1}/2026,{'Quartzmark' if i % 3 else 'n/a'}\n" for i in range(1, 60))).encode()
CLEAN = b"region,amount\n" + b"".join(b"%s,%d\n" % (r, a) for a in range(1, 11) for r in (b"North", b"South"))
PEOPLE = ("customer_name,team,day\n" + "".join(f"Zanzibar Person{i},{'East' if i % 2 else 'West'},0{i % 9 + 1}/0{i % 7 + 1}/2026\n" for i in range(40))).encode()
PATIENTS = b"email,phone,amount\n" + b"".join(b"zanzibar%d@example.com,98765 4%04d,%d\n" % (i, i, i) for i in range(40))


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    db = signed.database()
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from fastapi.testclient import TestClient
    from data_cleaning import notice
    from outside import open_points
    from storage import cache_layer, datasets, saved
    root = db.connect("ast_owner", autocommit=True)
    count = lambda table: root.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    plain = TestClient(api.app)
    asha, ben = signed.client(api, "asha"), signed.client(api, "ben")

    def page(who, method, path, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return who.request(method, path, headers=H, **({"json": body} if method in ("POST", "PATCH") else {}))

    def upload(who, name, data):
        with contextlib.redirect_stdout(log):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
            for path in ("/privacy/preview", "/profile"):
                who.post(path, headers=H, json={"fileUrl": url, "filename": name})
        return url

    def ask(tool, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return plain.post("/outside/" + tool, json=body, headers={"authorization": f"Bearer {token}"}).json()
    team = signed.team("Sales", asha="owner", ben="editor")
    a, b = asha.within(team), ben.within(team)
    space = signed.space(team, "asha", "owner")
    urls = {n: upload(b, n, d) for n, d in (("open.csv", OPEN), ("clean.csv", CLEAN), ("people.csv", PEOPLE), ("patients.csv", PATIENTS))}
    ids = {x.name: str(x.id) for x in datasets.list_all(space)[0]}
    of = lambda n: datasets.get(space, ids[n])
    level = lambda to: page(a, "POST", "/privacy", level=to, backup="not_high", highRisk="ask", viewersDownload=False).json()["success"]
    page(a, "POST", "/privacy/outside", outside="figures")
    allow = lambda: page(a, "POST", "/privacy/allow", fileUrl=urls["people.csv"], filename="people.csv").json()["success"]
    allow()
    token = page(a, "POST", "/outside-tokens", name="Desk Helper", rights=["read", "compute"], days=30).json()["token"]
    real = notice.of(space, of("open.csv"))
    n = len(real.open)
    check("(the file has open points, one of them about the day)", n >= 1 and any(o.column == "day" for o in real.open), real)
    listed = lambda: {d["name"]: d for d in ask("list-data")["datasets"]}
    plan = lambda column, agg="count": {"select": [{"column": column, "agg": agg, "as": "figure"}]}

    print("== what each tool says ==")
    out = ask("list-data")
    files = {d["name"]: d for d in out["datasets"]}
    check("list_data: how many points are open", files["open.csv"]["open_points"] == n and files["clean.csv"]["open_points"] == 0, files)
    check("... and that no tool can answer them", out["cleaning"] == open_points.OF_THE_LIST)
    check("... nothing about a file that waits for a yes", files["patients.csv"]["open_points"] is None, files["patients.csv"])
    root.execute("DELETE FROM cleaning_states WHERE dataset_id = %s", (ids["open.csv"],))
    cache_layer.result_cache.clear()
    check("... none where nobody looked yet, and never 0", listed()["open.csv"]["open_points"] is None)
    d = ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]
    check("describe_dataset: the number and a fixed sentence", d == {"open_points": n, "note": open_points.SAY_IT}, d)
    check("... and the list knows it again", listed()["open.csv"]["open_points"] == n)
    check("... of a file without any: 0 and no sentence", ask("describe-dataset", dataset_id=ids["clean.csv"])["cleaning"] == {"open_points": 0})
    touched = ask("calculate", dataset_id=ids["open.csv"], plan=plan("day"))
    c = touched["cleaning"]
    check("calculate: which of the columns that were used have an open point", c["columns"] == ["day"] and c["touching"] >= 1 and c["open_points"] == n and c["note"] == open_points.TOUCHES, c)
    other = ask("calculate", dataset_id=ids["open.csv"], plan=plan("amount", "sum"))
    c = other["cleaning"]
    check("... a figure from another column: none touches it", c["touching"] == 0 and c["columns"] == [] and c["note"] == open_points.ELSEWHERE, c)
    check("... the figure is there all the same", other["rows"] == [[sum(i * 10 for i in range(1, 60))]], other.get("rows"))
    item = touched["page"].rsplit("/", 1)[1]
    kept = page(a, "GET", f"/results/{item}").json()["response"]
    check("... and the saved calculation shows it in the app", kept["cleaning"][0]["name"] == "open.csv" and kept["cleaning"][0]["open"] == n, kept.get("cleaning"))
    got = ask("get-answer", type="result", id=item)
    check("get_answer: a fixed sentence without a name of a column", got["cleaning"] == open_points.OF_AN_ANSWER, got)
    fine = ask("calculate", dataset_id=ids["clean.csv"], plan=plan("amount", "sum"))
    check("... and none for data without open points", "cleaning" not in ask("get-answer", type="result", id=fine["page"].rsplit("/", 1)[1]) and fine["cleaning"] == {"open_points": 0}, fine)
    source = lambda name: saved.source_of(of(name))
    body = json.dumps({"success": True, "resultType": "scalar", "resultData": 1})
    joined = saved.save_answer(space, "question", source("patients.csv"), "about Zanzibar", body)
    check("... of a file with much personal data always the same sentence", ask("get-answer", type="answer", id=str(joined))["cleaning"] == open_points.IN_THE_APP)

    print("\n== nothing more than that ==")
    ask("describe-dataset", dataset_id=ids["people.csv"])
    texts = json.dumps([ask("list-data"), ask("describe-dataset", dataset_id=ids["open.csv"]), touched, other, got])
    check("no value and no example", not any(w in texts for w in ("Quartzmark", "Zanzibar", "/2026", "n/a")), texts)
    kinds = [w for w in (*notice.OPEN, *notice.OPEN.values()) if w in texts]
    check("no kind of a point", not kinds, kinds)
    check("no person who decides", not any(w in texts for w in ("ben", "asha", "who\"")), texts)

    print("\n== files about people that belong together ==")
    from types import SimpleNamespace
    table = SimpleNamespace(id=ids["open.csv"])
    asked, real_of = [], notice.of
    notice.of = lambda *x: asked.append(1) or real_of(*x)
    try:
        said = [open_points.of_table(space, x, True, cols) for x in (of("open.csv"), of("clean.csv"), table) for cols in (None, {"day"})]
    finally:
        notice.of = real_of
    check("always the same sentence, and nothing is looked up for it", all(s == {"open_points": None, "note": open_points.IN_THE_APP} for s in said) and not asked, said)
    root.execute("UPDATE datasets SET from_people = true WHERE id = %s", (ids["open.csv"],))
    check("list_data gives no number for one", listed()["open.csv"]["open_points"] is None and listed()["open.csv"]["rows"] is None, listed()["open.csv"])
    d = ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]
    check("describe_dataset neither", d == {"open_points": None, "note": open_points.IN_THE_APP}, d)
    check("get_answer neither", ask("get-answer", type="result", id=item)["cleaning"] == open_points.IN_THE_APP)
    root.execute("UPDATE datasets SET from_people = false WHERE id = %s", (ids["open.csv"],))

    print("\n== the other levels ==")
    level("strict")
    r = ask("calculate", dataset_id=ids["open.csv"], plan=plan("day"))
    check("Strict: the number in the list and for one dataset, the sentence for an answer", listed()["open.csv"]["open_points"] == n and ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]["open_points"] == n
          and ask("get-answer", type="result", id=item)["cleaning"] == open_points.OF_AN_ANSWER, r)
    check("... and no figure, so no note about one", r["success"] is False and "cleaning" not in r, r)
    level("no_ai")
    check("No AI: nothing", all(x["success"] is False and "cleaning" not in x for x in (ask("list-data"), ask("describe-dataset", dataset_id=ids["open.csv"]), ask("get-answer", type="result", id=item))))
    level("standard")

    print("\n== when something is wrong ==")
    real_state = notice._state
    notice._state = lambda *x: 1 / 0
    try:
        d = ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]
    finally:
        notice._state = real_state
    check("it cannot be looked up: that is said, and not 0", d == {"open_points": None, "note": open_points.CHECKS}, d)
    notice._state = lambda *x: {"open": [], "failed": ["units"], "limited": []}
    try:
        d = ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]
        e = ask("get-answer", type="result", id=item)["cleaning"]
    finally:
        notice._state = real_state
    check("a check that could not run is said, without its name", d == {"open_points": 0, "note": open_points.CHECKS} and e == open_points.CHECKS, (d, e))

    print("\n== nothing is decided from outside ==")
    paths = sorted(r.path for r in api.app.routes if r.path.startswith("/outside/"))
    check("the six tools, and none that decides", paths == ["/outside/calculate", "/outside/describe-dataset", "/outside/get-answer", "/outside/list-answers", "/outside/list-data", "/outside/search-document"], paths)
    check("asking shows no question to anybody and decides nothing", count("cleaning_proposals") == count("cleaning_decisions") == count("cleaning_lists") == 0)
    p = page(b, "GET", f"/datasets/{ids['open.csv']}/cleaning").json()
    card = next(i for g in p["waiting"] for i in g["items"] if i["rule"] == "date_order")
    before = (count("cleaning_decisions"), count("dataset_versions"))
    answers = {"answers": [{"question": card["question"], "choice": "day", "seen": card["seen"]}], "agree": True}
    tried = []
    for path in (f"/datasets/{ids['open.csv']}/cleaning", f"/datasets/{ids['open.csv']}/cleaning/back", f"/datasets/{ids['open.csv']}/cleaning/help"):
        for method in ("GET", "POST"):
            for headers in ({"authorization": f"Bearer {token}"}, {"authorization": f"Bearer {token}", **H}, {"authorization": f"Bearer {token}", **H, "x-user-assertion": token}):
                with contextlib.redirect_stdout(log):
                    tried.append(plain.request(method, path, json=answers if method == "POST" else None, headers=headers).status_code)
    check("a token opens no page of the cleaning", set(tried) <= {401, 403, 405} and (count("cleaning_decisions"), count("dataset_versions")) == before, tried)
    r = plain.post("/outside/describe-dataset", json={"dataset_id": ids["open.csv"], **answers}, headers={"authorization": f"Bearer {token}"})
    check("a tool takes no answer to a question", r.status_code == 422, r.text)
    done = page(b, "POST", f"/datasets/{ids['open.csv']}/cleaning", **answers).json()
    check("a person decides, and the tools say the new number", done["success"] and listed()["open.csv"]["open_points"] in (None, ask("describe-dataset", dataset_id=ids["open.csv"])["cleaning"]["open_points"])
          and "day" not in ask("calculate", dataset_id=ids["open.csv"], plan=plan("day"))["cleaning"].get("columns", []), done.get("error"))

    root.close()
    print("\nDONE - " + ("ALL CHECKS PASS" if not FAIL else f"{len(FAIL)} FAILURE(S): {FAIL}"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
