"""
test_cleaning_review.py - a person looks at the cards of a messy file and decides (step 5 of docs/design/cleaning-engine.md), through the routes and in the database.

  * only the person who added the file decides; an owner can when that person is gone, may only look, or has not reacted for 7 days, and that is recorded
  * an editor, a viewer and somebody of another workspace are refused, by the route and by the database itself
  * a card says what it would do, and doing it gives exactly that. A card that is another one by now is not applied, and a new one is shown
  * two approvals at once: one is applied, the other is told
  * one press is one version; “keep” is remembered; an automatic step can be taken back; the uploaded file is never written to
  * a dataset of the cleaning from before keeps its table until somebody agrees
  * the audit trail comes from the operations, and a change that none of them names is reported
  * the examples are in the answer and nowhere in the database

Run from the "AST 2.0" folder:   python -m tests.api.test_cleaning_review
"""
import contextlib
import hashlib
import io
import json
import threading

from tests.support import fake_ai, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
# amounts with one text, a day in two readings, a placeholder, words in two spellings, and copies of a row
ROWS = [f'{n},"{n},{100 + n}",{(n % 9) + 1:02d}/{(n % 7) + 1:02d}/2026,{"mumbai " if n % 5 == 0 else "PUNE" if n % 11 == 0 else "Pune" if n % 3 == 0 else "Mumbai"},{999999 if n in (7, 9) else n * 3}' for n in range(1, 41)]
FILE = ("id,amount,day,city,stock\n" + "\n".join([*ROWS, ROWS[3], "41,unknown,03/04/2026,Zanzimarker,5"]) + "\n").encode()


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def send(who, method, path, body=None):
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method, path, headers=H, **({} if body is None else {"json": body}))


def items(page):
    return [i for g in page["waiting"] for i in g["items"]]


def answer(card, key):
    return {"question": card["question"], "choice": key, "seen": card["seen"]}


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    fake_ai.install()
    import psycopg
    from data_cleaning import clean_versions
    from storage import cleaning_decisions, database, datasets, local_store, versions
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    asha = signed.client(api)
    ben, cleo, eve = asha.another("ben"), asha.another("cleo"), asha.another("eve")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer")
    boss, maker, looker = asha.within(team), ben.within(team), cleo.within(team)

    def put(who, data=FILE, name="stock.csv"):
        with contextlib.redirect_stdout(io.StringIO()):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
        got = send(who, "POST", "/profile", {"fileUrl": url, "filename": name}).json()
        return url, got["datasetId"]

    url, ds = put(maker)
    path = f"/datasets/{ds}/cleaning"
    page = send(maker, "GET", path).json()
    print("== the page ==")
    check("it opens, and the person who added the file decides", page["success"] and page["you"] and page["right"] == "uploader", page)
    cards = {i["rule"] + ":" + i["column"]: i for i in items(page)}
    check("the date, the spelling, the placeholder and the copies are asked", {k.split(":")[1] for k in cards} >= {"day", "city", "stock", ""}, list(cards))
    check("at most 12 cards for a file like this", len(page["waiting"]) <= 12, len(page["waiting"]))
    check("nothing is chosen in advance", all(not c["chosen"] for i in items(page) for c in i["choices"]))
    check("the automatic steps are there, each on, with a sentence", page["steps"] and all(s["on"] and s["words"] for g in page["steps"] for s in g["items"]))
    check("before anybody agrees it says that the rules are new", page["new"] is False and "compared" in page and page["compared"]["count"] > 0, page.get("compared"))
    stock = next(i for k, i in cards.items() if k.endswith(":stock"))
    blank = next(c for c in stock["choices"] if c["key"] != "keep")
    keep = next(c for c in stock["choices"] if c["key"] == "keep")
    check("the placeholder card shows the effect on the sum, and examples with their line", blank["sum"][0] != blank["sum"][1] and keep["sum"][0] == keep["sum"][1] and any(e["before"] == "999999" and e["line"] == 8 for e in blank["examples"]), blank)
    check("the examples are not in the database", not one("SELECT count(*) FROM cleaning_proposals p WHERE p::text LIKE '%%999999%%' OR p::text LIKE '%%Zanzimarker%%'") and one("SELECT count(*) FROM cleaning_proposals") > 3)
    again = send(maker, "GET", path).json()
    check("the page looks the same the second time and adds no row", [i["seen"] for i in items(again)] == [i["seen"] for i in items(page)] and one("SELECT count(*) = count(DISTINCT question) FROM cleaning_proposals"))

    print("== who may decide ==")
    from data_cleaning import clean_review
    choice = [answer(stock, blank["key"])]
    before = one("SELECT count(*) FROM dataset_versions")
    for name, who in (("an owner while the uploader is there", boss), ("a viewer", looker)):
        seen = send(who, "GET", path).json()
        check(f"{name} sees the cards and whom they wait for", seen["success"] and not seen["you"] and items(seen) and seen["who"], seen.get("who"))
        got = send(who, "POST", path, {"answers": choice, "agree": True})
        check(f"{name} is refused", got.status_code == 403 or got.json()["success"] is False, got.text)
        if who is boss:
            back = send(who, "POST", path + "/back", {"version": 1, "instead": 1}).json()
            check("... in words that say who can, also for going back", got.json().get("error") == back.get("error") == clean_review.NOT_YOURS, (got.json(), back))
    got = send(eve, "GET", path).json(), send(eve, "POST", path, {"answers": choice, "agree": True}).json()
    check("somebody of another workspace finds nothing", all(not g["success"] and "not available" in g["error"] for g in got), got)
    check("nothing was changed by any of them", one("SELECT count(*) FROM dataset_versions") == before and one("SELECT count(*) FROM cleaning_decisions") == 0)

    def tried(space, sql, *a):
        try:
            with database.transaction(space) as c:
                return c.execute(sql, a).rowcount
        except psycopg.Error as e:
            return type(e).__name__
    decide = "INSERT INTO cleaning_decisions (workspace_id, dataset_id, question, choice, seen, right_of) VALUES (%s, %s, %s, 'keep', %s, %s)"
    spaces = {n: signed.space(team, n, r) for n, r in (("asha", "owner"), ("ben", "editor"), ("cleo", "viewer"))}
    stranger = signed.user_id("eve")
    q, seen = stock["question"], stock["seen"]
    for name, sp in (("owner", spaces["asha"]), ("viewer", spaces["cleo"]), ("stranger", stranger)):
        got = [tried(sp, decide, team, ds, q, seen, r) for r in ("uploader", "owner: 7 days", "owner: uploader gone")]
        check(f"the database refuses a decision of the {name}, whatever right it names", all(g == "InsufficientPrivilege" for g in got), got)
    check("the database refuses the uploader an old or invented card", tried(spaces["ben"], decide, team, ds, q, "0" * 64, "uploader") == "InsufficientPrivilege")
    check("the database refuses a right that is not the person's", tried(spaces["ben"], decide, team, ds, q, seen, "owner: 7 days") == "InsufficientPrivilege")
    check("a decision cannot be changed or removed", {tried(spaces["ben"], s) for s in ("UPDATE cleaning_decisions SET choice = 'x'", "DELETE FROM cleaning_decisions", "DELETE FROM cleaning_proposals")} == {"InsufficientPrivilege"})

    print("== applying ==")
    raw = lambda: hashlib.sha256(local_store.load(url, spaces["ben"])).hexdigest()
    first = raw()
    check("without agreeing to the new rules nothing is applied", send(maker, "POST", path, {"answers": choice}).json()["success"] is False)
    old = {**choice[0], "seen": "0" * 64}
    got = send(maker, "POST", path, {"answers": [old], "agree": True}).json()
    check("a card that is another one by now is not applied, and the new cards come back", not got["success"] and got["changed"] and items(got["page"]) and one("SELECT count(*) FROM cleaning_decisions") == 0, got)
    got = send(maker, "POST", path, {"answers": [{**choice[0], "choice": "drop everything"}], "agree": True}).json()
    check("a choice that is not offered is refused", not got["success"] and one("SELECT count(*) FROM cleaning_decisions") == 0, got)
    got = send(maker, "POST", path, {"answers": choice, "agree": True}).json()
    check("the choice is applied as one version", got["success"] and got["applied"] == 1 and one("SELECT count(*) FROM dataset_versions WHERE kind = 'cleaning'") == 1, got)
    dataset = datasets.get(spaces["ben"], ds)
    table = versions.load(spaces["ben"], dataset.version)
    check("the table is what the card promised", str(int(table["stock"].sum())) == blank["sum"][1].replace(",", "").split(".")[0] and int(table["stock"].isna().sum()) == blank["blank"], (table["stock"].sum(), blank))
    page = got["page"]
    check("the card is gone, the decision is listed, the rest waits", q not in {i["question"] for i in items(page)} and [i["question"] for i in page["answered"]] == [q] and page["new"], page["answered"])
    check("the uploaded file is as it was", raw() == first)
    kept = one("SELECT right_of || ' ' || choice FROM cleaning_decisions")
    check("the decision says by which right and what", kept == f"uploader {blank['key']}", kept)
    profile = send(maker, "POST", "/profile", {"fileUrl": url, "filename": "stock.csv"}).json()
    points = profile["cleaning"][0]["open"] if profile["cleaning"] else 0
    check("the notice beside figures counts what still waits", points == len({(i["rule"], i["column"]) for i in items(page)}), (points, len(items(page))))

    print("== what was shown is what happens ==")
    from data_cleaning import clean_review
    real_cards = clean_review._cards

    def promised(s):
        found = real_cards(s)
        for c in found[0]:
            c["_after"] = {k: "0" * 64 for k in c["_after"]}
        return found
    clean_review._cards = promised
    left, had = next(i for i in items(page) if i["column"] == "city"), one("SELECT count(*) FROM dataset_versions")
    r = send(maker, "POST", path, {"answers": [answer(left, next(c["key"] for c in left["choices"] if c["key"] != "keep"))]}).json()
    clean_review._cards = real_cards
    check("a column that comes out other than its card said is not saved", not r["success"] and "would not become what was shown" in r["error"] and had == one("SELECT count(*) FROM dataset_versions"), r)

    print("== stopped by the check ==")
    from data_cleaning import clean_check, clean_engine
    open_line = lambda: send(maker, "POST", "/profile", {"fileUrl": url, "filename": "stock.csv"}).json()["cleaning"][0]
    words = [i for i in items(page) if i["column"] == "city"]
    check("two words in two spellings each have their own tick, on one card, and are one point", len(words) == 2 and sum(any(i["column"] == "city" for i in g["items"]) for g in page["waiting"]) == 1
          and {(e["before"].strip(), e["after"]) for w in words for e in w["choices"][0]["examples"]} == {("mumbai", "Mumbai"), ("PUNE", "Pune")}, words)
    city = words[0]
    other = next(c["key"] for c in city["choices"] if c["key"] != "keep")
    real_check = clean_check.check
    clean_engine.clean_check.check = lambda *a, **k: clean_check.Verdict(clean_check.DIFFERS, [("", "The two computations differ.")])
    was = one("SELECT count(*) FROM dataset_versions"), one("SELECT count(*) FROM cleaning_decisions")
    r = send(maker, "POST", path, {"answers": [answer(city, other)]}).json()
    clean_engine.clean_check.check = real_check
    check("a cleaning that its check does not confirm changes nothing", not r["success"] and "stopped" in r["error"] and was == (one("SELECT count(*) FROM dataset_versions"), one("SELECT count(*) FROM cleaning_decisions")), r)
    line = open_line()
    check("... and figures say that it was stopped", line["stopped"] and line["strong"] and "stopped by its check" in line["text"] and line["who"], line)

    print("== the audit trail ==")
    file = {"fileUrl": url, "filename": "stock.csv"}
    trail = send(maker, "POST", "/clean/audit", {**file, "scope": "clean", "limit": 500}).json()
    rows = trail["entries"]
    sentences = {r["rule"] for r in trail["summary"]["byRule"]}
    check("each change names its operation, its line, and what it was before and after", any({"rule": "Read `amount` as numbers.", "action": "changed", "column": "amount", "row": 2, "before": "1,101", "after": "1101"}.items() <= r.items() for r in rows)
          and any("`stock`" in x and "999999" in x for x in sentences), sentences)
    check("a column that became numbers has an entry for each cell written in another way", sum(r["column"] == "amount" and r["action"] == "changed" for r in rows) == 41 and {c["column"] for c in trail["summary"]["conversions"]} >= {"amount"}, trail["summary"]["conversions"])
    check("every difference between the file and the table is explained, and that was checked", trail["summary"]["unexplained"] == {"count": 0, "examples": [], "checked": True, "reason": ""} and trail["summary"]["verified"], trail["summary"]["unexplained"])
    from data_cleaning import clean_trail
    ops = clean_versions.list_of(spaces["ben"], dataset)
    clean_trail.Trail.watch, real_watch = lambda self, op, *a: None if op.name == "parse_number" else real_watch(self, op, *a), clean_trail.Trail.watch
    _, blind = clean_trail.build(FILE, "stock.csv", first, ops)
    clean_trail.Trail.watch = real_watch
    check("a change that no entry names is reported", blind["unexplained"]["count"] >= 41 and blind["unexplained"]["examples"], blind["unexplained"])

    print("== keep, take back, change ==")
    before_city = open_line()["open"]
    city, city2 = (i for i in items(page) if i["column"] == "city")
    got = send(maker, "POST", path, {"answers": [answer(city, "keep"), answer(city2, "keep")]}).json()
    check("“keep as it is” is remembered", got["success"] and city["question"] not in {i["question"] for i in items(got["page"])} and city["question"] in {i["question"] for i in got["page"]["answered"]}, got.get("error"))
    line = open_line()
    check("... it no longer counts as open, and nothing is said to be stopped any more", line["open"] == before_city - 1 and not line["stopped"], line)
    step = next(s for g in got["page"]["steps"] for s in g["items"] if s["column"] == "amount" and not s["fixed"] and s["rule"] == "parse_number")
    got = send(maker, "POST", path, {"answers": [{"question": step["question"], "choice": "off", "seen": step["seen"]}]}).json()
    table = versions.load(spaces["ben"], datasets.get(spaces["ben"], ds).version)
    check("an automatic step can be taken back: the column is the text of the file", got["success"] and table["amount"].tolist()[0] == "1,101", got.get("error") or table["amount"].tolist()[:2])
    off = next(s for g in got["page"]["steps"] for s in g["items"] if s["question"] == step["question"])
    got = send(maker, "POST", path, {"answers": [{"question": off["question"], "choice": "on", "seen": off["seen"]}]}).json()
    table = versions.load(spaces["ben"], datasets.get(spaces["ben"], ds).version)
    check("... and put back", got["success"] and not off["on"] and table["amount"].tolist()[0] == 1101, got.get("error"))
    known = next(i for i in got["page"]["answered"] if i["question"] == q)
    got = send(maker, "POST", path, {"answers": [answer(known, "keep")]}).json()
    table = versions.load(spaces["ben"], datasets.get(spaces["ben"], ds).version)
    check("a decision can be changed", got["success"] and int((table["stock"] == 999999).sum()) == 2, got.get("error"))

    print("== an earlier version ==")
    back = path + "/back"
    listed = got["page"]["versions"]
    here = next(v["number"] for v in listed if v["now"])
    check("the versions are listed, the one in use is marked", [v["number"] for v in listed] == list(range(1, len(listed) + 1)) and sum(v["now"] for v in listed) == 1)
    for name, who in (("an owner while the uploader is there", boss), ("a viewer", looker), ("somebody of another workspace", eve)):
        r = send(who, "POST", back, {"version": 1, "instead": here})
        check(f"{name} cannot go back", r.status_code == 403 or not r.json()["success"], r.text)
    r = send(maker, "POST", back, {"version": 1, "instead": here - 1 or 9}).json()
    check("a page that is out of date cannot", not r["success"] and datasets.get(spaces["ben"], ds).version.number == here, r)
    r = send(maker, "POST", back, {"version": 1, "instead": here}).json()
    check("the person who added it can go back to the file as it came", r["success"] and not r["page"]["new"] and datasets.get(spaces["ben"], ds).version.number == 1, r.get("error"))
    r = send(maker, "POST", back, {"version": here, "instead": 1}).json()
    check("... and forward again, and no version is lost", r["success"] and r["page"]["new"] and datasets.get(spaces["ben"], ds).version.number == here and len(r["page"]["versions"]) == len(listed), r.get("error"))
    blanked = one("SELECT min(v.version_no) FROM cleaning_lists l JOIN dataset_versions v ON v.id = l.version_id WHERE l.answers ->> %s = %s", q, blank["key"])
    r = send(maker, "POST", back, {"version": blanked, "instead": here}).json()
    answered = {i["question"]: i["chosen"] for i in r["page"]["answered"]}
    check("an earlier version brings its own decisions back, and what was kept stays kept", r["success"] and answered == {q: blank["key"], city["question"]: "keep", city2["question"]: "keep"}, answered)
    r = send(maker, "POST", back, {"version": here, "instead": blanked}).json()
    check("... and the later one brings its own", {i["question"]: i["chosen"] for i in r["page"]["answered"]}[q] == "keep", r.get("error"))
    r = send(maker, "POST", "/clean/duplicates", file).json()
    check("the tools from before do not throw the decisions away", not r["success"] and "new rules" in r["error"], r)

    print("== two at once ==")
    page = got["page"]
    day = next(i for i in items(page) if i["column"] == "day")
    both = [answer(day, c["key"]) for c in day["choices"] if c["key"] != "keep"][:2]
    was, out, gate = one("SELECT count(*) FROM dataset_versions"), [], threading.Barrier(2)
    real = clean_versions.save

    def together(*a, **k):
        gate.wait(20)
        return real(*a, **k)
    clean_versions.save = together
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ts = [threading.Thread(target=lambda b=b: out.append(maker.request("POST", path, headers=H, json={"answers": [b]}).json())) for b in both]
            [t.start() for t in ts]
            [t.join(60) for t in ts]
    finally:
        clean_versions.save = real
    check("one of two approvals is applied, the other is told", sorted(o["success"] for o in out) == [False, True] and [o.get("changed") for o in out if not o["success"]] == [True], [(o["success"], o.get("error")) for o in out])
    check("... one version and one decision came of it", one("SELECT count(*) FROM dataset_versions") == was + 1 and one("SELECT count(*) FROM cleaning_decisions WHERE question = %s", day["question"]) == 1)

    print("== the uploader is not there ==")
    right = lambda n: cleaning_decisions.right(None, spaces[n], ds)
    check("an owner has no right while the uploader is there", right("asha") == "")
    root.execute("UPDATE cleaning_decisions SET created_at = now() - interval '8 days'")
    root.execute("UPDATE cleaning_proposals SET created_at = now() - interval '9 days' WHERE NOT waits")
    check("... also when nothing but automatic steps is old", right("asha") == "")
    root.execute("UPDATE cleaning_decisions SET created_at = now()")
    root.execute("INSERT INTO cleaning_proposals (workspace_id, dataset_id, question, rule, column_name, touched, waits, digest, engine, created_at) VALUES (%s, %s, 'waits', 'dash', 'a', 1, true, repeat('b', 64), 1, now() - interval '8 days')", (team, ds))
    check("... also when a question waits for a week but the uploader decided something this week", right("asha") == "")
    root.execute("UPDATE cleaning_decisions SET created_at = now() - interval '8 days'")
    check("after 7 days without a reaction the owner may", right("asha") == "owner: 7 days" and right("cleo") == "" and right("ben") == "uploader")
    signed.put_in(team, "ben", "viewer")
    check("a viewer decides nothing, also about their own file", cleaning_decisions.right(None, signed.space(team, "ben", "viewer"), ds) == "" and right("asha") == "owner: uploader is a viewer")
    signed.put_in(team, "ben", None)
    check("when the uploader left, the owner may", right("asha") == "owner: uploader gone")
    page = send(boss, "GET", path).json()
    step = next(s for g in page["steps"] for s in g["items"] if s["column"] == "amount" and not s["fixed"] and s["rule"] == "parse_number")
    got = send(boss, "POST", path, {"answers": [{"question": step["question"], "choice": "off", "seen": step["seen"]}]}).json()
    check("... does, and it is recorded", got["success"] and one("SELECT right_of FROM cleaning_decisions ORDER BY id DESC LIMIT 1") == "owner: uploader gone", got.get("error"))

    print("== the old ways to change a table ==")
    signed.put_in(team, "ben", "editor")
    url2, ds2 = put(boss, FILE + b"42,1,03/04/2026,Pune,5\n", "other.csv")
    before = one("SELECT count(*) FROM dataset_versions")
    for route, body in (("/clean/agent", {}), ("/clean/agent/start", {}), ("/clean/duplicates", {}), ("/clean/fill", {"choices": {"stock": {"method": "median"}}}), ("/clean/scale", {"columns": ["stock"]})):
        got = send(maker, "POST", route, {"fileUrl": url2, "filename": "other.csv", **body}).json()
        check(f"another editor is refused at {route}", got.get("success") is False and "person who added this data" in str(got.get("error")), got)
    check("... and no version came of it", one("SELECT count(*) FROM dataset_versions") == before)
    check("the database refuses the change of the table itself", tried(signed.space(team, "ben", "editor"), "UPDATE datasets SET current_version_id = (SELECT id FROM dataset_versions WHERE dataset_id <> %s AND kind = 'cleaning' LIMIT 1) WHERE id = %s", ds2, ds2) == "InsufficientPrivilege")
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
