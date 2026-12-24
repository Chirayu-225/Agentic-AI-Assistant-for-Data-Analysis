"""
test_daily_sheet.py - the shared sheet of a regular table, read once a day (step M4 of docs/design/phase-2.md). Google is a stand-in
inside this process: nothing leaves the computer.

  * newer data arrives and is checked; the same file again changes nothing; today is not taken as complete
  * a page that asks for a sign-in, another address, a file that is too large or has other columns: the file before stays
  * only an owner sets it, and it stops with that person's role, also while the file is on its way
  * the link is in no log, no job, no alert, no answer and no other table

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_daily_sheet
"""
import contextlib
import io
import os
from datetime import datetime, timedelta, timezone

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
SHEET = "1SeCrEtSheetIdQuillonAbCdEfGh01234wxyz"
LINK = f"https://docs.google.com/spreadsheets/d/{SHEET}/edit?usp=sharing&resourcekey=abc#gid=42"
UTC = timezone.utc


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


class Answer:
    def __init__(self, body=b"", status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def iter_content(self, chunk_size=1):
        yield from (self.body[i:i + chunk_size] for i in range(0, len(self.body), chunk_size))

    def close(self):
        pass


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import requests
    from jobs import clock
    from storage import local_store, schedules
    google, asked = [Answer()], []

    def get(url, **_):
        asked.append(url)
        answer = google[min(len(asked), len(google)) - 1]
        if callable(answer):
            answer = answer()
        return answer
    requests.get = get

    def gives(*answers):
        google[:] = answers
        asked.clear()
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    count = lambda t: root.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    printed = io.StringIO()

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(printed):
            r = who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))
        answers.append(r.text)
        return r.json()
    answers: list = []

    def work():
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            return checks.do()
    today = datetime.now(UTC).astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date()
    day = lambda n: (today - timedelta(days=n)).isoformat()

    def csv(*ago, first=40, **columns):
        days = [day(first), *map(day, ago)]
        return pd.DataFrame({"day": days, "amount": [10.0 * (i + 1) for i in range(len(days))], **{k: v for k, v in columns.items()}}).to_csv(index=False).encode()

    def upload(name, data, who=asha):
        url = send(who, "POST", "/upload", data=data, headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)

    print("== switching it on ==")
    feed = send(asha, "POST", "/feeds", {"name": "Orders", "datasetId": upload("first.csv", csv(20)), "dateColumn": "day", "completeTo": day(20)})["feed"]["id"]
    metric = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Amount", "definition": {"calculation": {"agg": "sum", "column": "amount"}}})["metric"]["id"]
    work()
    daily = lambda who=asha, at=feed, **b: send(who, "POST", f"/feeds/{at}/daily", b)
    wrong = ["https://evil.com/spreadsheets/d/" + SHEET, "http://169.254.169.254/latest", f"https://docs.google.com.evil.com/spreadsheets/d/{SHEET}", f"https://drive.google.com/drive/folders/{SHEET}", "file:///etc/passwd", "x"]
    check("a link to anything else is refused", not any(daily(link=w)["success"] for w in wrong) and count("schedules") == 0 and not asked)
    check("without a link: asks for one", "Paste the link" in daily()["error"])
    check("a time that is none is refused", daily(link=LINK, time="25:00").get("success") is not True and count("schedules") == 0)
    gives(Answer(csv(20, 9)))
    made = daily(link=LINK, time="06:30", timeZone="Asia/Kolkata")
    check("switched on; the page learns that there is a link, and nothing of it", made["success"] and made["schedule"]["hasLink"] is True and made["schedule"]["time"] == "06:30" and SHEET not in str(made) and SHEET[-4:] not in str(made), made)
    current = lambda: send(asha, "GET", f"/feeds/{feed}")["feed"]
    last = lambda: (lambda s: (s["lastState"], s["lastSaid"]))(send(asha, "GET", "/schedules")["schedules"][0])
    check("it is read once at once, from Google's address, and checked", work() >= 2 and asked == [f"https://docs.google.com/spreadsheets/d/{SHEET}/export?format=csv&gid=42"] and last() == ("new", "") and current()["current"]["completeTo"] == day(9), (asked, last(), current()))
    check("... the metric was computed for it", send(asha, "GET", f"/metrics/{metric}?period=day")["series"]["values"][-1]["value"] == 30)

    print("\n== every day ==")
    n = [0]

    def next_day():
        n[0] += 1
        asked.clear()
        due = root.execute("SELECT next_due FROM schedules").fetchone()[0]
        with contextlib.redirect_stdout(printed):
            clock.look(due + timedelta(seconds=1))
        return work()
    files = count("datasets")
    check("the same sheet: nothing changes, and no file is added", next_day() == 1 and last()[0] == "same" and count("datasets") == files and len(asked) == 1, last())
    gives(Answer(csv(20, 9, 1, 0)))
    next_day()
    check("rows of today are there: complete up to yesterday, because today may not be over", current()["current"]["completeTo"] == day(1), current()["current"])
    send(asha, "POST", f"/feeds/{feed}/files", {"datasetId": current()["current"]["datasetId"], "completeTo": day(0)})
    next_day()
    check("... but what a person has confirmed stays", current()["current"]["completeTo"] == day(0) and last()[0] == "same", last())
    good = current()["current"]["datasetId"]

    print("\n== what is not taken ==")
    stays = lambda: current()["current"]["datasetId"] == good

    def after(*what):
        gives(*what)
        next_day()
        return last()
    login = Answer(b"<!DOCTYPE html><html><title>Sign in - Google Accounts</title></html>")
    check("a page that asks for a sign-in", (lambda r: r[0] == "failed" and "sign-in" in r[1])(after(login)) and stays(), last())
    check("not allowed, not found", after(Answer(status=403))[0] == after(Answer(status=404))[0] == "failed" and stays())
    said = after(Answer(status=302, headers={"location": "https://evil.example/x"}), Answer(csv(3)))
    check("sent on to another address: not followed", said[0] == "failed" and "unexpected" in said[1] and len(asked) == 1 and stays(), (said, asked))
    said = after(Answer(status=302, headers={"location": "http://127.0.0.1:5432/"}), Answer(csv(3)))
    check("... nor to this computer", said[0] == "failed" and len(asked) == 1)
    limit, local_store.max_upload_bytes = local_store.max_upload_bytes, lambda: 100
    check("too large", (lambda r: r[0] == "failed" and "larger" in r[1])(after(Answer(b"day,amount\n" + b"x" * 5000))) and stays(), last())
    local_store.max_upload_bytes = limit

    def breaks():
        raise requests.ConnectionError(f"HTTPSConnectionPool: {LINK}")
    check("Google cannot be reached: said without the address", (lambda r: r[0] == "failed" and SHEET not in r[1])(after(breaks)) and stays(), last())

    def explodes():
        raise MemoryError(LINK)
    n_jobs = root.execute("SELECT count(*) FROM jobs WHERE status = 'failed'").fetchone()[0]
    check("something nobody thought of: the job fails, and the page says so", after(explodes)[0] == "failed" and root.execute("SELECT count(*) FROM jobs WHERE status = 'failed'").fetchone()[0] == n_jobs + 1 and stays(), last())
    root.execute("DELETE FROM alerts")
    said = after(Answer(csv(20, 9, 1, 0).replace(b"amount", b"total")))
    alerts = lambda: [a["sentence"] for a in send(asha, "GET", "/alerts")["alerts"]]
    check("other columns: held, the file before stays, and an alert says why", said[0] == "held" and "amount is missing" in said[1] and stays() and len(alerts()) == 1 and "amount is missing" in alerts()[0], (said, alerts()))
    check("... the next day the same file is still held, without a second alert", after(Answer(csv(20, 9, 1, 0).replace(b"amount", b"total")))[0] == "held" and len(alerts()) == 1)
    check("... nor does another one that does not fit add one while the first is open", after(Answer(csv(20, 9, 1, 0).replace(b"day", b"date")))[0] == "held" and len(alerts()) == 1 and stays(), (last(), alerts()))
    check("fewer days than before: held as well", (lambda r: r[0] == "held" and "ends on" in r[1])(after(Answer(csv(20, 9)))) is True and stays(), last())

    print("\n== whose it is ==")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="owner")
    ben, cleo, dan = (asha.another(x).within(team) for x in ("ben", "cleo", "dan"))
    shared = send(ben, "POST", "/feeds", {"name": "Orders", "datasetId": upload("t.csv", csv(20), ben), "dateColumn": "day", "completeTo": day(20)})["feed"]["id"]
    gives(Answer(csv(20, 5)))
    before = count("jobs")
    check("an editor and a viewer cannot switch it on", not any(daily(w, shared, link=LINK).get("success") for w in (ben, cleo)) and count("jobs") == before)
    check("somebody of another workspace finds no such table", daily(asha.another("eve"), shared, link=LINK).get("success") is False and count("jobs") == before)
    check("an owner can", daily(dan, shared, link=LINK)["success"])
    signed.put_in(team, "dan", "editor")
    asked.clear()
    root.execute("UPDATE jobs SET created_by = created_by")
    work()
    theirs = lambda: send(ben, "GET", f"/feeds/{shared}")["feed"]["current"]["completeTo"]
    check("no owner any more before it began: nothing is asked and nothing arrives", asked == [] and theirs() == day(20), asked)
    signed.put_in(team, "dan", "owner")
    daily(dan, shared)

    def meanwhile():
        signed.put_in(team, "dan", "editor")
        return Answer(csv(20, 5, note="Zanzibar"))
    gives(meanwhile)
    files = count("datasets")
    work()
    check("... or while the file was on its way: it is not kept", len(asked) == 1 and theirs() == day(20) and count("datasets") == files, (asked, theirs()))
    signed.put_in(team, "dan", "owner")
    seen = send(ben, "GET", "/schedules")
    check("the team sees that there is one, and never the link", seen["schedules"][0]["hasLink"] and SHEET not in str(seen))
    off = daily(dan, shared, enabled=False)
    check("switched off: nothing is due", off["schedule"]["enabled"] is False and off["schedule"]["nextDue"] is None and schedules.run_due(datetime.now(UTC) + timedelta(days=400)) <= 1)

    print("\n== the link ==")
    from audit import audit_log
    audit_log.flush()
    where = []
    for (table,) in root.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall():
        if root.execute(f"SELECT count(*) FROM {table} t WHERE t::text LIKE %s", (f"%{SHEET}%",)).fetchone()[0]:
            where.append(table)
    check("it is in one table", where == ["schedules"], where)
    check("in no answer of the app, in nothing it printed and in no entry of the log", not any(SHEET in a for a in answers) and SHEET not in printed.getvalue() and SHEET not in signed.audit_text(), [a for a in answers if SHEET in a][:1])
    on_disk = [os.path.join(f, x) for f, _, names in os.walk(os.environ.get("LOCAL_STORAGE_DIR") or local_store.user_dir(asha.user_id)) for x in names]
    check("... nor in the name of a file", not any(SHEET in p for p in on_disk))
    goes = send(asha, "GET", f"/feeds/{feed}/deletion")
    check("deleting the regular table names the link, and removes it", "the link of its daily sheet" in goes["goes"] and send(asha, "DELETE", f"/feeds/{feed}")["success"] and root.execute("SELECT count(*) FROM schedules WHERE enabled").fetchone()[0] == 0, goes)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
