"""
test_cleaning_second_attack.py - what the second attack found through the routes and in the database (docs/build-report-cleaning.md, "Second attack").
The findings about recipes, first lines and names of columns are in tests/data_cleaning/test_clean_second_attack.py.

  * the text beside a private column is private for the AI and for programs outside of the app, and so is a private column that got another name
  * figures about people before and after a decision do not go to a program outside of the app
  * an answer about a dash does not release a file with another currency
  * going back to the file as it came takes the answers back, also from the recipe
  * a metric that waited for a question about dates is computed after “Keep as it is”
  * the values of a column that is marked private leave the recipes
  * past the app: only whoever decides about a dataset writes what is shown for it, and only the person who asked the AI writes what it said

Run from the "AST 2.0" folder:   python -m tests.api.test_cleaning_second_attack
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
from datetime import date, timedelta

from tests.api.test_cleaning_review import FAIL, H, answer, check, items, send
from tests.data_cleaning.test_clean_attack import of
from tests.support import fake_ai, signed, signing

START = date(2026, 10, 1)


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    log = tempfile.mkdtemp(prefix="ast_second_attack_")
    os.environ["AST_TEST_AI_LOG"] = os.path.join(log, "ai.log")
    open(os.environ["AST_TEST_AI_LOG"], "w").close()
    fake_ai.install()
    import psycopg
    from fastapi.testclient import TestClient
    from monitoring import watch
    from security import private_columns, sending
    from storage import database, datasets, policy, versions
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    asha = signed.client(api)
    ben, dan = asha.another("ben"), asha.another("dan")
    team = signed.team("Sales", asha="owner", ben="editor", dan="editor")
    boss, maker = asha.within(team), ben.within(team)
    spaces = {who: signed.space(team, who, role) for who, role in (("asha", "owner"), ("ben", "editor"), ("dan", "editor"))}

    def ask(who, method, path, **body):
        signed.reset_limits()
        return send(who, method, path, body or None).json()

    def put(who, data, name="f.csv"):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
        return url, ask(who, "POST", "/profile", fileUrl=url, filename=name)["datasetId"]
    page = lambda who, ds: ask(who, "GET", f"/datasets/{ds}/cleaning")
    of_rule = lambda p, rule: next((i for i in items(p) if i["rule"] == rule), None)

    def apply(who, ds, *answers):
        return ask(who, "POST", f"/datasets/{ds}/cleaning", answers=list(answers), agree=True)
    table = lambda ds: versions.load(spaces["ben"], datasets.get(spaces["ben"], ds).version)
    mark = lambda who, url, name, column: ask(who, "POST", "/privacy/column", fileUrl=url, filename=name, column=column, private=True)
    day = lambda i: (START + timedelta(days=i // 2)).isoformat()
    feed = lambda ds, name, column="day", to=date(2026, 10, 31): ask(maker, "POST", "/feeds", name=name, datasetId=ds, dateColumn=column, completeTo=to.isoformat())["feed"]["id"]
    arrive = lambda f, ds, *accept: ask(maker, "POST", f"/feeds/{f}/files", datasetId=ds, completeTo="2026-10-31", accept=list(accept))

    ask(boss, "POST", "/privacy", level="standard", backup="not_high", highRisk="allow", viewersDownload=False)
    ask(boss, "POST", "/privacy/outside", outside="figures")
    token = ask(boss, "POST", "/outside-tokens", name="Desk Helper", rights=["read", "compute"], days=7)["token"]
    plain = TestClient(api.app)

    def tool(name, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return plain.post("/outside/" + name, json=body, headers={"authorization": f"Bearer {token}"}).json()

    print("== the text beside a private column ==")
    url, ds = put(maker, of("nr,dept,bonus", *(f"{i},{('North', 'South')[i % 2]},{4000 + i * 3}" for i in range(200)), *(f"{200 + i},North,on leave burnout" for i in range(8))), "pay.csv")
    mark(maker, url, "pay.csv", "bonus")
    got = apply(maker, ds)
    check("(the texts stand beside the numbers now)", got["success"] and "bonus_original" in table(ds).columns, got.get("error"))
    seen = {c["name"]: c for c in tool("describe-dataset", dataset_id=ds)["columns"]}
    check("a program outside of the app is told that it is private", seen["bonus_original"]["private"] is True and seen["bonus_original"]["different_values"] is None and seen["dept"]["private"] is False, seen)
    said = json.dumps(tool("calculate", dataset_id=ds, plan={"select": [{"agg": "count", "as": "n"}], "group_by": ["bonus_original"]}))
    check("... and gets no figures for each text", "burnout" not in said, said)
    n = len(fake_ai.calls())
    ask(maker, "POST", "/analyze", fileUrl=url, filename="pay.csv", query="Which dept has the most rows in this table?")
    sent = [c["prompt"] for c in fake_ai.calls()[n:]]
    check("the AI does not get the text", sent and not any("burnout" in x for x in sent), len(sent))

    print("\n== a private column gets the name of an old one ==")
    old = of("day,dept,remark,amount", *(f"{day(i)},{('North', 'South')[i % 2]},{('ill', 'fine', 'burnout', 'leave')[i % 4]},{100 + i}" for i in range(60)))
    _, first = put(maker, old, "a1.csv")
    apply(maker, first)
    staff = feed(first, "Staff")
    url, ds = put(maker, old.replace(b"remark", b"remark hr").replace(b",100\n", b",101\n"), "a2.csv")
    mark(maker, url, "a2.csv", "remark hr")
    arrive(staff, ds)
    card = of_rule(page(maker, ds), "renamed")
    got = apply(maker, ds, answer(card, "remark"))
    marks = policy.column_rules(spaces["ben"], [ds])[ds]
    check("the mark counts under both names", got["success"] and "remark" in table(ds).columns and marks.get("remark") is True and marks.get("remark hr") is True, marks)
    with sending.rules(sending.Rules(frozenset(k for k, v in marks.items() if v))):
        check("... so the column is private in the table that is used", "remark" in private_columns.private_columns(table(ds)))

    print("\n== the same question before and after a decision ==")
    _, ds = put(maker, of("staff_no,customer_name,area,grade,pay", *(f"{1000 + i},Person {chr(97 + i % 26)}{chr(97 + i // 26)}x,{('North', 'South')[i % 2]},{'abc'[i % 3]},{2000 + i * 11}" for i in range(200)), "1005,Person fax,West,c,9999"), "staff.csv")
    apply(maker, ds)
    total = lambda: tool("calculate", dataset_id=ds, plan={"select": [{"agg": "sum", "column": "pay", "as": "s"}]})
    before = total()
    card = of_rule(page(maker, ds), "same_key")
    got = apply(maker, ds, answer(card, "first"))
    after = total()
    check("(one row is set aside by the decision)", got["success"] and len(table(ds)) == 200 and "rows" in before, (got.get("error"), before))
    check("a program outside of the app gets the figure once and not again without that row", "rows" not in after and "figure" not in json.dumps(after.get("rows", "")), after)
    _, other = put(maker, of("staff_no,customer_name,pay", *(f"{i},Person {chr(97 + i % 26)}{chr(97 + i // 26)}y,{i * 7}" for i in range(100))), "others.csv")
    check("... another file of its own is not held back", "rows" in tool("calculate", dataset_id=other, plan={"select": [{"agg": "sum", "column": "pay", "as": "s"}]}))
    _, free = put(maker, of("sku,amount", *(f"S{i:03d},{i}" for i in range(50)), "S007,7"), "things.csv")
    apply(maker, free)
    counts = lambda: tool("calculate", dataset_id=free, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}]})
    a = counts()
    apply(maker, free, answer(of_rule(page(maker, free), "exact_copies"), "drop"))
    b = counts()
    check("... and a file without people gives its new figure", "rows" in a and "rows" in b and a["rows"] != b["rows"], (a, b))

    print("\n== a file with another currency ==")
    money = lambda sign, dash=False: of("day,city,amount", *(f"{day(i)},{('Pune', 'Goa')[i % 2]},{'-' if dash and i == 7 else f'{sign}{1000 + i}'}" for i in range(60)))
    _, first = put(maker, money("₹"), "o1.csv")
    apply(maker, first)
    turnover = feed(first, "Turnover")
    _, ds = put(maker, money("€", True), "o2.csv")
    check("(it is held)", arrive(turnover, ds)["state"] == "held")
    got = apply(maker, ds, answer(of_rule(page(maker, ds), "dash"), "blank"))
    current = ask(maker, "GET", f"/feeds/{turnover}")["feed"]["current"]["datasetId"]
    check("an answer about a dash leaves it held, for the currency", got["success"] and got["feeds"][0]["state"] == "held" and current == first, got.get("feeds"))
    check("... and it can still be used as it is", arrive(turnover, ds, "format")["state"] == "current")

    print("\n== back to the file as it came ==")
    both = of("id,sold,day", *(f"{i},{day(i)},0{i % 9 + 1}/0{i % 7 + 1}/2026" for i in range(60)))
    _, ds = put(maker, both, "b1.csv")
    got = apply(maker, ds, answer(of_rule(page(maker, ds), "date_order"), "day"))
    table_of = feed(ds, "Back", "sold")
    recipe = lambda f: root.execute("SELECT answers, expected FROM feed_recipes WHERE feed_id = %s ORDER BY version_no DESC LIMIT 1", (f,)).fetchone()
    check("(the recipe knows the order)", any(a["rule"] == "date_order" and a["choice"] == "day" for a in recipe(table_of)[0]), recipe(table_of))
    back = ask(maker, "POST", f"/datasets/{ds}/cleaning/back", version=1, instead=got["page"]["versionNo"])
    check("the recipe forgets the answer", back["success"] and recipe(table_of)[0] == [], recipe(table_of))
    check("... and the question is open again", of_rule(page(maker, ds), "date_order")["chosen"] in ("", None), of_rule(page(maker, ds), "date_order"))
    _, two = put(maker, both.replace(b"0,2026-10-01", b"0,2026-10-02"), "b2.csv")
    arrive(table_of, two)
    check("... so the next file asks it too", of_rule(page(maker, two), "date_order") is not None and not str(table(two)["day"].dtype).startswith("datetime"))

    print("\n== a metric that waited ==")
    _, ds = put(maker, of("day,amount", *(f"{(START + timedelta(days=i // 4)).isoformat()},{100 + i}" for i in range(120)), "May-25,7", "Jun-25,8"), "m.csv")
    apply(maker, ds)
    waiting = feed(ds, "Waiting")
    metric = ask(maker, "POST", "/metrics", feedId=waiting, name="Sum", description="", definition={"calculation": {"agg": "sum", "column": "amount"}, "filters": [], "splits": []})["metric"]["id"]
    series = lambda: ask(maker, "GET", f"/metrics/{metric}")["series"]
    runs = lambda: one("SELECT count(*) FROM metric_runs WHERE metric_version_id IN (SELECT id FROM metric_versions WHERE metric_id = %s)", metric)
    card = of_rule(page(maker, ds), "date_reading")
    check("it says why there is no value, and nothing is kept", card is not None and "two ways" in (series()["problem"] or "") and runs() == 0, (card and card["rule"], series(), runs()))
    last = next(m["last"] for m in ask(maker, "GET", "/metrics")["metrics"] if m["id"] == metric)
    check("... in the list of metrics too", last is not None and "two ways" in (last["problem"] or ""), last)
    root.execute("UPDATE jobs SET status = 'done' WHERE status = 'waiting'")
    apply(maker, ds, answer(card, "keep"))
    check("“Keep as it is” asks for a check of the table", one("SELECT count(*) FROM jobs WHERE kind = 'check_feed' AND status = 'waiting' AND dataset_id = %s", ds) == 1)
    with contextlib.redirect_stdout(io.StringIO()):
        watch.run(spaces["ben"], waiting)
    check("... which computes the values", runs() == 3 and series()["values"] and not series()["problem"], (runs(), series()))
    from data_cleaning import notice
    real, notice.of = notice.of, lambda *a: notice.Notice(unknown=True)
    try:
        from metrics import notices
        check("when it cannot be looked up whether a date waits, nothing is computed over time", "could not be looked up" in notices.why_no_dates(spaces["ben"], None, "day"))
    finally:
        notice.of = real

    print("\n== marked private after the recipe was made ==")
    url, ds = put(maker, of("day,Ward No,amount", *(f"{day(i)},{'ONCOLOGY' if i % 18 == 1 else ('Oncology', 'Birth')[i % 2 == 0]},{100 + i}" for i in range(60))), "w.csv")
    apply(maker, ds, answer(of_rule(page(maker, ds), "spelling"), "join"))
    wards = feed(ds, "Wards")
    held = lambda: one("SELECT string_agg(answers::text || expected::text, ' ') FROM feed_recipes WHERE feed_id = %s", wards)
    check("(the recipe holds the words)", "Oncology" in held() and '"spelling"' in held(), held())
    mark(maker, url, "w.csv", "Ward No")
    check("they leave every version of it, and the rest stays", "Oncology" not in held() and '"spelling"' not in held() and "amount" in held(), held())
    _, two = put(maker, of("day,Ward No,amount", *(f"{day(i)},{('Oncology', 'Birth')[i % 2 == 0]},{101 + i}" for i in range(60))), "w2.csv")
    arrive(wards, two)
    for i in items(page(maker, two))[:1]:
        apply(maker, two, answer(i, "keep"))
    check("... and are not learned again from a newer file", "Oncology" not in held(), held())

    print("\n== past the app ==")
    def tried(who, sql, *args):
        try:
            with database.transaction(spaces[who]) as conn:
                return conn.execute(sql, args).rowcount
        except psycopg.Error as e:
            return type(e).__name__
    insert = "INSERT INTO cleaning_work (workspace_id, dataset_id, about) VALUES (%s, %s, repeat('a', 64))"
    check("another editor adds no look at the file", tried("dan", insert, team, ds) == "InsufficientPrivilege" and tried("ben", insert, team, ds) == 1)
    root.execute("UPDATE cleaning_work SET created_by = (SELECT user_id FROM workspace_members WHERE workspace_id = %s AND user_id <> (SELECT created_by FROM datasets WHERE id = %s) AND role = 'editor') WHERE dataset_id = %s", (team, ds, ds))
    check("... and changes none, also not one of an earlier time", tried("dan", "UPDATE cleaning_work SET found = '{}' WHERE dataset_id = %s", ds) == 0)
    ask_for = "INSERT INTO cleaning_help (workspace_id, layout, dataset_id) VALUES (%s, repeat('c', 64), %s)"
    write = "UPDATE cleaning_help SET state = %s, suggestion = %s::jsonb WHERE layout = repeat('c', 64)"
    check("what the AI said is written by the person who asked it",
          tried("ben", ask_for, team, ds) == 1 and tried("dan", write, "done", '{"pairs": []}') == 0 and tried("ben", write, "free", "{}") == 1)
    check("... a layout that is free again is not taken for a file of somebody else", tried("dan", write, "asking", "{}") == "InsufficientPrivilege")
    _, own = put(asha.another("dan").within(team), of("a,b", "1,2", "3,4"), "dan.csv")
    move = "UPDATE cleaning_help SET state = 'asking', dataset_id = %s WHERE layout = repeat('c', 64)"
    check("... it is taken for a file of one's own", tried("dan", move, own) == 1 and str(one("SELECT dataset_id FROM cleaning_help WHERE layout = repeat('c', 64)")) == own)
    _, second = put(asha.another("dan").within(team), of("a,b", "5,6", "7,8"), "dan2.csv")
    check("... and what is being asked about one file is not moved to another one of the same person", tried("dan", "UPDATE cleaning_help SET dataset_id = %s WHERE layout = repeat('c', 64)", second) == "InsufficientPrivilege")
    check("... and then it is the new person's", tried("ben", write, "done", "{}") == 0 and tried("dan", "UPDATE cleaning_help SET dataset_id = %s WHERE layout = repeat('c', 64)", ds) == "InsufficientPrivilege" and tried("dan", write, "done", "{}") == 1)
    root.close()
    shutil.rmtree(log, ignore_errors=True)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
