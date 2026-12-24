"""
test_recipes.py - a newer file of a regular table is cleaned as the one before (step 6 of docs/design/cleaning-engine.md): one pair of files for each
line of the table in section 12, through the routes.

  * the second equal file asks nothing; what fits runs without a person, what does not fit is held with its reason in words
  * an answer to a question releases the file, for this file. An answer that the recipe gave does not
  * only the person who made the regular table, or an owner, changes the recipe; the database holds it too
  * the recipe holds no row numbers, and no values of columns with personal data

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_recipes
"""
import contextlib
import io
import json
from datetime import date, timedelta

from tests.support import fake_ai, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
CITIES = ("Mumbai", "Pune", "Delhi", "Bengaluru")
START = date(2026, 10, 1)


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def sheet(days, head="day,city,amount,person", day="{d:%d/%m/%Y}", amount=lambda i: f"{1000 + i * 7}.50", city=lambda i: CITIES[i % 4], first=START, order=None, extra=None) -> bytes:
    """Two rows a day. The person column holds addresses."""
    rows = []
    for i in range(days * 2):
        cells = [day.format(d=first + timedelta(days=i // 2)), city(i), amount(i), f"person{i % 5}@example.com"] + ([extra(i)] if extra else [])
        rows.append(",".join(f'"{c}"' for c in ([cells[k] for k in order] if order else cells)))
    return (head + "\n" + "\n".join(rows) + "\n").encode()


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    fake_ai.install()
    from llm import llm_provider
    asked = []
    llm_provider._call_groq = lambda *a, **k: asked.append(1) or "x"
    import psycopg
    from storage import database
    root = db.connect("ast_owner", autocommit=True)
    asha = signed.client(api)
    ben, cleo = asha.another("ben"), asha.another("cleo")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="editor")
    boss, maker, other = asha.within(team), ben.within(team), cleo.within(team)

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def put(who, name, data):
        url = send(who, "POST", "/upload", data=data, headers={"x-filename": name})["url"]
        return send(who, "POST", "/profile", {"fileUrl": url, "filename": name})["datasetId"]
    page = lambda who, ds: send(who, "GET", f"/datasets/{ds}/cleaning")
    items = lambda p: [i for g in p["waiting"] for i in g["items"]]

    def decide(who, ds, choose):
        p = page(who, ds)
        given = [{"question": i["question"], "choice": c, "seen": i["seen"]} for i in items(p) if (c := choose(i))]
        return send(who, "POST", f"/datasets/{ds}/cleaning", {"answers": given, "agree": True})

    def arrive(who, feed, ds, to, accept=()):
        return send(who, "POST", f"/feeds/{feed}/files", {"datasetId": ds, "completeTo": to.isoformat(), "accept": list(accept)})
    codes = lambda r: [x["code"] for x in r.get("reasons", [])]
    to = lambda days: START + timedelta(days=days - 1)

    print("== the first file is decided by a person, and the recipe is made ==")
    # two spellings of a city, a column of dates that this month proves to begin with the day
    messy = lambda i: "MUMBAI" if i in (8, 16) else CITIES[i % 4]
    first = put(maker, "oct.csv", sheet(31, city=messy))
    done = decide(maker, first, lambda i: "join" if i["rule"] == "spelling" else None)
    check("(the first file is decided)", done.get("success") is True and done["applied"] >= 1, done)
    made = send(maker, "POST", "/feeds", {"name": "Sales", "datasetId": first, "dateColumn": "day", "completeTo": to(31).isoformat()})
    feed = made["feed"]["id"]
    current = lambda f=None: send(maker, "GET", f"/feeds/{f or feed}")["feed"]["current"]
    kept = root.execute("SELECT version_no, answers, expected FROM feed_recipes WHERE feed_id = %s ORDER BY version_no", (feed,)).fetchall()
    check("the recipe is kept with the regular table, version 1", len(kept) == 1 and kept[0][0] == 1, kept)
    text = json.dumps(kept[0][1:], default=str)
    check("it holds the answer, the order of the dates and the known cities", '"spelling"' in text and '"date_order"' in text and '"day"' in text and "Bengaluru" in text, text)
    check("it holds no address of a person", "example.com" not in text, text)

    print("\n== files that fit ==")
    n = [31]

    def next_file(name, days=None, who=maker, accept=(), feed_=None, **how):
        n[0] = days or n[0] + 2
        ds = put(who, name, sheet(n[0], **{"city": messy, **how}))
        return ds, arrive(who, feed_ or feed, ds, to(n[0]), accept)
    ds, got = next_file("same.csv")
    check("nothing changed: it is used, and no reason is given", got["state"] == "current" and current()["name"] == "same.csv", got)
    check("... with nothing that waits", items(page(maker, ds)) == [], page(maker, ds)["waiting"])
    rows = root.execute("SELECT question, recipe FROM cleaning_decisions WHERE dataset_id = %s", (ds,)).fetchall()
    check("... and its answers say that the recipe gave them", rows and all(r == 1 for _, r in rows), rows)
    ds, got = next_file("order.csv", head="amount,person,day,city", order=(2, 3, 0, 1))
    check("another order of the columns: matched by name", got["state"] == "current", got)
    ds, got = next_file("case.csv", head=" Day ,CITY,Amount,person")
    check("names that differ in case and spaces: matched", got["state"] == "current", got)
    ds, got = next_file("channel.csv", head="day,city,amount,person,channel", extra=lambda i: "web" if i % 3 else "shop")
    check("a new column does not hold it, and is said", got["state"] == "current" and any("channel" in s for s in got["said"]), got)
    ds, got = next_file("two-cities.csv", city=lambda i: "Kochi" if i == 5 else "Jaipur" if i == 9 else messy(i))
    check("two new cities are real: used, and said", got["state"] == "current" and any("2 new values" in s for s in got["said"]), got)
    ds, got = next_file("like.csv", city=lambda i: "Bengalooru" if i in (7, 11) else messy(i))
    waits = items(page(maker, ds))
    check("a city like a known one waits as a card, and the file is used", got["state"] == "current" and any(i["rule"] == "spelling" for i in waits), (got, waits))
    check("... and stays as it is until then", "Bengalooru" in json.dumps(page(maker, ds)))

    ds, got = next_file("two-ways.csv", city=lambda i: "Kochi" if i in (5, 13, 21) else "KOCHI" if i in (9, 17) else messy(i))
    waits = [i for i in items(page(maker, ds)) if i["rule"] == "spelling"]
    check("words that nobody decided about are asked, also when others of the column were answered", len(waits) == 1 and "KOCHI" in json.dumps(waits), (got, waits))
    from data_cleaning import clean_engine, clean_recipe
    raw = sheet(31, city=messy)
    joined = {q.id: "join" for q in clean_engine.clean(raw, "oct.csv").plan.questions if q.rule == "spelling"}
    learned = lambda private: json.dumps(clean_recipe.make(clean_engine.clean(raw, "oct.csv", joined), joined, private), default=str)
    check("the words of a private column are not kept, neither as an answer nor as known values", "MUMBAI" in learned([]) and "mumbai" not in learned(["city"]).lower(), learned(["city"]))

    print("\n== files that do not fit ==")
    before = current()["name"]

    def held(label, code, ds, got, may):
        check(f"{label}: held", got["state"] == "held" and code in codes(got) and current()["name"] == before, got)
        check("... said in words, and " + ("can be used as it is" if may else "saying yes does not help"),
              all(r["mayAccept"] is may for r in got["reasons"] if r["code"] == code) and all(r["text"] and r["text"] != "It does not fit." for r in got["reasons"]), got)
        if not may:
            check("... also when tried", arrive(maker, feed, ds, to(n[0]), [code])["state"] == "held" and current()["name"] == before)
    ds, got = next_file("month-first.csv", day="{d:%m/%d/%Y}")
    held("the month comes first now", "format", ds, got, True)
    ds, got = next_file("comma.csv", amount=lambda i: f"{1000 + i * 7},25")
    held("a decimal comma", "format", ds, got, True)
    ds, got = next_file("euro.csv", amount=lambda i: f"€{1000 + i * 7}.50")
    held("another currency", "format", ds, got, True)
    ds, got = next_file("thousands.csv", amount=lambda i: f"{(1000 + i * 7) / 1000:.4f}")
    held("the numbers are 1000 times smaller", "size", ds, got, True)
    ds, got = next_file("words.csv", amount=lambda i: "unknown" if i % 9 == 0 else f"{1000 + i * 7}.50")
    held("more texts among the numbers", "format", ds, got, True)
    ds, got = next_file("codes.csv", city=lambda i: f"C{i % 8:02d}")
    held("most categories are new", "categories", ds, got, True)

    print("\n== a column that is used is renamed ==")
    metric = send(maker, "POST", "/metrics", {"feedId": feed, "name": "Net revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "dividedBy": None, "filters": [], "splits": ["city"], "unit": "", "better": "higher"}})
    check("(a metric uses the amount)", metric["success"], metric)
    ds, got = next_file("renamed.csv", head="day,city,net amt,person")
    held("the amount has another name", "renamed", ds, got, False)
    card = [i for i in items(page(maker, ds)) if i["rule"] == "renamed"]
    check("the page asks whether it is the old column", len(card) == 1 and "amount" in json.dumps(card), card)
    done = decide(maker, ds, lambda i: "amount" if i["rule"] == "renamed" else None)
    check("the answer releases the file", done["success"] and [f["state"] for f in done["feeds"]] == ["current"] and current()["name"] == "renamed.csv", done)
    before = current()["name"]
    ds, got = next_file("gone.csv", head="day,city,remark,person", amount=lambda i: "x" * (i % 7 + 1))
    held("the amount is gone", "missing", ds, got, False)

    print("\n== dates that nothing proves ==")
    small = put(maker, "small.csv", sheet(20, first=date(2026, 9, 11), city=lambda i: CITIES[i % 4]))
    quiet = send(maker, "POST", "/feeds", {"name": "Quiet", "datasetId": small, "dateColumn": "day", "completeTo": "2026-09-30"})
    if not quiet.get("success"):
        decide(maker, small, lambda i: None)
        quiet = send(maker, "POST", "/feeds", {"name": "Quiet", "datasetId": small, "dateColumn": "day", "completeTo": "2026-09-30"})
    check("(a second regular table)", quiet.get("success"), quiet)
    decide(maker, small, lambda i: None)
    q = quiet["feed"]["id"]
    order = root.execute("SELECT answers FROM feed_recipes WHERE feed_id = %s ORDER BY version_no DESC LIMIT 1", (q,)).fetchone()
    check("... whose recipe knows that the day comes first", order and any(a["rule"] == "date_order" and a["choice"] == "day" for a in order[0]), order)
    open_days = lambda rows: ("day,city,amount,person\n" + "".join(f"{d},{CITIES[i % 4]},{1000 + i * 7}.50,person{i % 5}@example.com\n" for i, d in enumerate(rows))).encode()
    fits = put(maker, "fits.csv", open_days([f"{d:02d}/{m:02d}/2026" for m in (9, 10) for d in range(1, 13) if d != m] * 2))
    got = arrive(maker, q, fits, date(2026, 10, 12), ["starts_later"])
    check("the saved answer is used and said, when the dates lie in the period", got["state"] == "current" and any("answered as" in s for s in got["said"]), got)
    late = put(maker, "late.csv", open_days([f"{d:02d}/{m:02d}/2026" for m in (9, 10) for d in range(1, 13) if d != m] * 3 + [f"01/{m:02d}/2026" for m in (11, 12)] * 8))
    got = arrive(maker, q, late, date(2026, 10, 13))
    check("... and is held when many lie after it", got["state"] == "held" and "format" in codes(got), got)
    got = arrive(maker, q, late, date(2026, 10, 13))
    check("... also when it is tried again: what the recipe answered is no answer of a person", got["state"] == "held" and "format" in codes(got), got)

    print("\n== rows are taken out as far as it was agreed ==")
    copies = lambda days, n: (b := sheet(days)) + b"".join(b.splitlines(True)[1:n + 1])
    twice = put(maker, "twice.csv", copies(31, 2))
    decide(maker, twice, lambda i: "drop" if i["rule"] == "exact_copies" else None)
    t = send(maker, "POST", "/feeds", {"name": "Copies", "datasetId": twice, "dateColumn": "day", "completeTo": to(31).isoformat()})["feed"]["id"]
    few = put(maker, "few.csv", copies(33, 2))
    got = arrive(maker, t, few, to(33))
    check("two copies again: taken out as agreed", got["state"] == "current" and not [i for i in items(page(maker, few)) if i["rule"] == "exact_copies"], got)
    who = signed.space(team, "ben", "editor")
    from types import SimpleNamespace
    import bi_routes
    choice_of = lambda f: [a["choice"] for a in root.execute("SELECT answers FROM feed_recipes WHERE feed_id = %s ORDER BY version_no DESC LIMIT 1", (f,)).fetchone()[0] if a["rule"] == "exact_copies"]
    alert = SimpleNamespace(kpi_id=1, dataset_id=few, facts={"feed": "Copies"})
    from storage import recipes
    watched = {1: SimpleNamespace(feed_id=t, definition={"calculation": {"agg": "sum", "column": "amount"}, "dividedBy": None, "filters": [], "splits": [], "date": "day"})}
    changed = lambda: any("was changed after the file before" in c["text"] for c in bi_routes._open_points(who, alert, watched))
    check("an alert says nothing about the recipe while it is the same", not changed() and not recipes.changed(who, t))
    p = page(maker, few)
    card = next(i for i in p["answered"] if i["rule"] == "exact_copies")
    got = send(maker, "POST", f"/datasets/{few}/cleaning", {"answers": [{"question": card["question"], "choice": "keep", "seen": card["seen"]}], "agree": True})
    check("the next files follow the new answer", got["success"] and choice_of(t) == ["keep"], (got.get("error"), choice_of(t)))
    check("... and an alert says that the cleaning was changed in between", changed())
    here = [v["number"] for v in got["page"]["versions"]]
    earlier = sorted(here)[-2]
    got = send(maker, "POST", f"/datasets/{few}/cleaning/back", {"version": earlier, "instead": max(here)})
    check("going back to the version before brings its answer back into the recipe", got["success"] and choice_of(t) == ["drop"], (got.get("error"), here, choice_of(t)))
    many = put(maker, "many.csv", copies(35, 60))
    got = arrive(maker, t, many, to(35))
    check("copies of most rows: asked again, and no row is gone", [i["count"] for i in items(page(maker, many)) if i["rule"] == "exact_copies"] == [60], (got, page(maker, many)["waiting"]))

    print("\n== the shared sheet, with nobody there ==")
    from ingestion import data_connectors
    from monitoring import sheet as daily
    from storage import feeds as kept_feeds
    real_fetch = data_connectors.fetch_drive
    n[0] += 2
    data_connectors.fetch_drive = lambda link: (sheet(n[0], city=messy), "Daily.csv")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            kept_feeds.get(who, feed)
            out = daily.fetch(who, feed, "x", "Asia/Kolkata")
            sheets = kept_feeds.get(who, feed)
        ds = str((sheets.current if out.state == daily.NEW else sheets.held[0]).dataset_id)
        used_recipe = root.execute("SELECT count(*) FROM cleaning_decisions WHERE dataset_id = %s AND recipe IS NOT NULL", (ds,)).fetchone()[0]
        check("the sheet is cleaned with the recipe and used", out.state == daily.NEW and used_recipe > 0, (out, used_recipe))
        n[0] += 2
        data_connectors.fetch_drive = lambda link: (sheet(n[0], city=messy, amount=lambda i: f"€{1000 + i * 7}.50"), "Daily.csv")
        with contextlib.redirect_stdout(io.StringIO()):
            out = daily.fetch(who, feed, "x", "Asia/Kolkata")
        check("a sheet that does not fit is held, with the reason", out.state == daily.HELD and "currency" in str(out), out)
    finally:
        data_connectors.fetch_drive = real_fetch
    said = send(maker, "GET", f"/metrics/{metric['metric']['id']}")["cleaning"]
    check("the metric says that newer data waits, and for whom, without a name", any("waits for the person who added it" in c["text"] and not c["strong"] for c in said), said)

    print("\n== who may change the recipe ==")
    versions_of = lambda f: root.execute("SELECT count(*) FROM feed_recipes WHERE feed_id = %s", (f,)).fetchone()[0]
    was = versions_of(feed)
    ds, got = next_file("cleo.csv", who=other, city=lambda i: "Bengalooru" if i in (7, 11) else messy(i))
    check("(another editor's file arrives)", got["state"] == "current", got)
    decide(other, ds, lambda i: next((c["key"] for c in i["choices"] if c["key"] == "Bengaluru"), None))
    check("the answer of another editor holds for that file only", versions_of(feed) == was, versions_of(feed))
    from storage.space import Space
    refused = None
    try:
        with database.transaction(Space(str(team), other.user_id.person, "editor")) as c:
            c.execute("INSERT INTO feed_recipes (feed_id, workspace_id, version_no, engine, answers, expected) VALUES (%s, %s, 99, 1, '[]', '{}')", (feed, str(team)))
    except psycopg.Error as e:
        refused = e
    check("the database refuses it too", isinstance(refused, psycopg.errors.InsufficientPrivilege), refused)
    check("nothing asked a model", not asked, asked)
    send(boss, "DELETE", f"/feeds/{feed}")
    check("the recipe goes with its regular table", versions_of(feed) == 0)

    print("\nPASSED" if not FAIL else f"\nFAILED: {len(FAIL)}")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
