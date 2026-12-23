"""
test_arrivals.py - a regular table gets newer data (step M1 of docs/design/phase-2.md).

  * a missing column, another type, a date column without dates: held, and the file before stays current
  * a file before that was cleaned, one that ends earlier or begins later: held until somebody says to use it
  * the same file twice changes nothing; two files at once: one current file, never two and never none
  * the current file deleted: the regular table stays and waits; the confirmation says so
  * a colleague's regular table keeps an editor from deleting its file; nothing here asks the AI

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_arrivals
"""
import contextlib
import io
import threading
import uuid
from datetime import date, timedelta

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def table(first: str, days: int, amount="{i}", head="day,region,amount", mark="") -> bytes:
    start = date.fromisoformat(first)
    return (head + "\n" + "".join(f"{start + timedelta(days=i)},{'North' if i % 2 else 'South'}{mark},{amount.format(i=i + 1)}\n" for i in range(days))).encode()


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from llm import llm_provider
    from monitoring import arrivals
    from storage import datasets, feeds
    asked = []
    llm_provider._call_groq = lambda *a, **k: asked.append(1) or "x"
    asha = signed.client(api)

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def upload(name, data, who=asha):
        url = send(who, "POST", "/upload", data=data, headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return {"url": url, "file": {"fileUrl": url, "filename": name}, "id": next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)}

    def arrive(feed, file, to, accept=(), who=asha):
        return send(who, "POST", f"/feeds/{feed}/files", {"datasetId": file["id"], "completeTo": to, "accept": list(accept)})
    codes = lambda r: [x["code"] for x in r.get("reasons", [])]

    print("== a regular table begins with a file ==")
    first = upload("sales-october.csv", table("2026-10-01", 31))
    offered = send(asha, "POST", "/feeds/offer", first["file"])
    check("the page is told which columns hold dates, and up to when", offered["dates"] == [{"column": "day", "first": "2026-10-01", "last": "2026-10-31"}] and offered["feeds"] == [], offered)
    base = {"name": "Sales", "datasetId": first["id"], "dateColumn": "day", "completeTo": "2026-10-31"}
    for label, change, says in (("a column without dates", {"dateColumn": "region"}, "column with dates"), ("a column that is not there", {"dateColumn": "x"}, "column with dates"),
                                ("a day in the future", {"completeTo": (date.today() + timedelta(days=5)).isoformat()}, "future"), ("a day before the first row", {"completeTo": "2026-09-01"}, "first date"),
                                ("no name", {"name": " \n "}, "Type a name")):
        got = send(asha, "POST", "/feeds", {**base, **change})
        check(f"refused, in words: {label}", got["success"] is False and says in got["error"] and send(asha, "GET", "/feeds")["feeds"] == [], got)
    made = send(asha, "POST", "/feeds", base)
    feed = made["feed"]["id"]
    current = lambda: send(asha, "GET", f"/feeds/{feed}")["feed"]["current"]
    check("it is made, with this file as the current one", made["success"] and current()["name"] == "sales-october.csv" and current()["completeTo"] == "2026-10-31", made)
    check("the same name again, in other letters, is refused", "already a regular table" in send(asha, "POST", "/feeds", {**base, "name": "SALES"}).get("error", ""))
    empty = upload("empty.csv", b"day,region,amount\n")
    check("a file without rows cannot begin one", send(asha, "POST", "/feeds", {**base, "name": "Empty", "datasetId": empty["id"]})["success"] is False)

    print("\n== files that do not fit are held ==")
    missing = upload("missing.csv", table("2026-10-01", 40, head="when,region,amount"))
    got = arrive(feed, missing, "2026-11-09")
    check("the date column is missing: held, with the reason in words", got["state"] == "held" and codes(got) == ["missing"] and "day is missing" in got["reasons"][0]["text"], got)
    check("... the file before is still the current one, and the held one is listed", current()["name"] == "sales-october.csv" and [x["name"] for x in got["feed"]["held"]] == ["missing.csv"], got)
    check("... and saying yes does not change that", arrive(feed, missing, "2026-11-09", ["missing"])["state"] == "held" and current()["name"] == "sales-october.csv")
    text = upload("text.csv", b"day,region,amount\n" + b"".join(b"later,North,%d\n" % i for i in range(40)))
    got = arrive(feed, text, "2026-11-09")
    check("the date column holds text: held, and yes does not help", codes(got) == ["type"] and "holds text now" in got["reasons"][0]["text"] and arrive(feed, text, "2026-11-09", ["type"])["state"] == "held", got)
    check("a held file can be left out; it stays a dataset", send(asha, "POST", f"/feeds/{feed}/leave-out", {"datasetId": text["id"]})["success"]
          and "text.csv" not in str(send(asha, "GET", f"/feeds/{feed}")["feed"]["held"]) and send(asha, "GET", f"/datasets/{text['id']}")["success"])
    check("... but not the current one", send(asha, "POST", f"/feeds/{feed}/leave-out", {"datasetId": first["id"]})["success"] is False and current() is not None)

    print("\n== what somebody has to say yes to ==")
    older = upload("older.csv", table("2026-10-01", 20))
    got = arrive(feed, older, "2026-10-20")
    check("it ends before the current one: held, may be used", codes(got) == ["older"] and got["reasons"][0]["mayAccept"] is True and current()["name"] == "sales-october.csv", got)
    only_new = upload("november-only.csv", table("2026-11-01", 20))
    got = arrive(feed, only_new, "2026-11-20")
    check("it holds the new weeks only: held, since the time before would be gone", codes(got) == ["starts_later"] and "would be gone" in got["reasons"][0]["text"], got)
    check("a yes to something else is no yes to this", arrive(feed, only_new, "2026-11-20", ["older", "cleaned"])["state"] == "held")
    check("with that yes it is used", arrive(feed, only_new, "2026-11-20", ["starts_later"])["state"] == "current" and current()["name"] == "november-only.csv")
    check("... and nothing older is waiting any more", send(asha, "GET", f"/feeds/{feed}")["feed"]["held"] == [])
    both = upload("both.csv", table("2026-10-01", 55) + b"2026-11-24,South,55\n")
    check("a file with the old and the new time is used at once", arrive(feed, both, "2026-11-24")["state"] == "current" and current()["name"] == "both.csv")
    send(asha, "POST", "/clean/duplicates", both["file"])
    version = datasets.get(asha.user_id, both["id"]).version
    check("(the current file was cleaned)", version is not None and not version.is_original, version)
    raw = upload("raw.csv", table("2026-10-01", 60) + b"2026-11-29,North,60\n")
    got = arrive(feed, raw, "2026-11-29")
    check("the file before was cleaned and this one was not: held", codes(got) == ["cleaned"] and current()["name"] == "both.csv", got)
    send(asha, "POST", "/clean/duplicates", raw["file"])
    check("cleaned too, it is used", arrive(feed, raw, "2026-11-29")["state"] == "current", got)

    print("\n== the same file twice ==")
    before = send(asha, "GET", f"/feeds/{feed}")
    again = upload("raw.csv", table("2026-10-01", 60) + b"2026-11-29,North,60\n")
    check("it is the same dataset, and nothing changes", again["id"] == raw["id"] and arrive(feed, again, "2026-11-29")["state"] == "current" and send(asha, "GET", f"/feeds/{feed}") == before)

    print("\n== two files at the same moment ==")
    twins = [upload(f"twin{i}.csv", table("2026-10-01", 61 + i, mark=str(i))) for i in range(4)]
    seen, meet = [], threading.Barrier(4)
    real = arrivals._facts

    def together(*a):
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(5)                    # each has looked at the regular table as it was
        return real(*a)
    arrivals._facts = together
    space = asha.user_id

    def one(i):
        try:
            seen.append((i, arrivals.arrive(space, feed, datasets.get(space, twins[i]["id"]), date(2026, 11, 30) + timedelta(days=i), ["cleaned"]).state))
        except arrivals.Refused as e:
            seen.append((i, str(e)))
    threads = [threading.Thread(target=one, args=(i,)) for i in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    arrivals._facts = real
    now = feeds.get(space, feed)
    check("exactly one is current, and it is the newest", sum(f.state == "current" for f in now.files) == 1 and now.current.dataset_name == "twin3.csv", (seen, now.files))
    check("... and each got an answer: used, or held as older than the one before", len(seen) == 4 and all(s in ("current", "held") for _, s in seen) and dict(seen)[3] == "current", seen)

    print("\n== the current file is deleted ==")
    words = send(asha, "GET", f"/datasets/{twins[3]['id']}/deletion")
    check("the confirmation says which regular table then waits", any("“Sales”" in g and "waits for a new file" in g for g in words["goes"]), words)
    check("it is deleted; the regular table stays without a current file", send(asha, "DELETE", f"/datasets/{twins[3]['id']}")["success"] and current() is None and send(asha, "GET", "/feeds")["feeds"][0]["name"] == "Sales")
    check("... and the next file that fits becomes it", arrive(feed, twins[1], "2026-12-01")["state"] == "current" and current()["name"] == "twin1.csv")

    print("\n== name, how often, deletion ==")
    got = send(asha, "PATCH", f"/feeds/{feed}", {"name": "Shop sales", "expectedEvery": 7})
    check("both can be changed, and the second taken away", got["feed"]["name"] == "Shop sales" and got["feed"]["expectedEvery"] == 7 and send(asha, "PATCH", f"/feeds/{feed}", {"expectedEvery": 0})["feed"]["expectedEvery"] is None, got)
    unknown = [send(asha, m, f"/feeds/{i}{p}", b) for i in (uuid.uuid4(), "junk") for m, p, b in (("GET", "", None), ("PATCH", "", {"name": "x"}), ("GET", "/deletion", None), ("DELETE", "", None),
               ("POST", "/files", {"datasetId": first["id"], "completeTo": "2026-10-31"}), ("POST", "/leave-out", {"datasetId": first["id"]}))]
    check("one that never existed: the same sentence everywhere", len({u["error"] for u in unknown}) == 1 and "not available" in unknown[0]["error"], unknown)
    check("deleted: its files stay datasets", send(asha, "DELETE", f"/feeds/{feed}")["success"] and send(asha, "GET", "/feeds")["feeds"] == [] and send(asha, "GET", f"/datasets/{twins[1]['id']}")["success"])

    print("\n== in a team ==")
    sales = signed.team("Sales", asha="owner", ben="editor")
    ben, boss = asha.another("ben").within(sales), asha.within(sales)
    his = upload("team.csv", table("2026-10-01", 31), ben)
    hers = send(boss, "POST", "/feeds", {**base, "datasetId": his["id"]})["feed"]["id"]
    refused = send(ben, "DELETE", f"/datasets/{his['id']}")
    check("an editor does not delete the file a colleague's regular table is on", refused["success"] is False and "regular table" in refused["error"] and send(ben, "GET", f"/datasets/{his['id']}")["success"], refused)
    check("... nor that regular table", send(ben, "DELETE", f"/feeds/{hers}")["success"] is False and send(boss, "GET", f"/feeds/{hers}")["success"])
    check("... while an owner does", send(boss, "DELETE", f"/feeds/{hers}")["success"])

    print("\n== beside it ==")
    log = signed.audit_text()
    check("the log says what was done, without the name of a regular table or its id", '"feed_made"' in log and '"feed_data"' in log and "Shop sales" not in log and feed not in log, log[-400:])
    check("no AI call", not asked and "sent_to_ai" not in log)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
