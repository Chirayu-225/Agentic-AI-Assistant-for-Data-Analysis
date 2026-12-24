"""
test_clock.py - work that comes back by itself, and newer data that is late (step K2 of docs/design/phase-2.md).

  * when something is due: weekday, time zone, a clock that is moved forward or back, the change to summer time
  * due once: two workers at the same moment, a clock that looks twice, a computer that was off for three weeks
  * it works with the rights of the owner who switched it on, and stops when that person left or is no owner any more
  * late data: one alert for each expected day, and none after newer data came

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_clock
"""
import contextlib
import io
import threading
from datetime import date, datetime, time, timedelta, timezone

import pandas as pd

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
UTC = timezone.utc


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from jobs import clock
    from storage import database, schedules
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def look(at):
        with contextlib.redirect_stdout(io.StringIO()):
            return clock.look(at)

    print("== when it is due ==")
    due = lambda weekday, at, zone, after: one("SELECT ast_next_due(%s, %s, %s, %s)", weekday, at, zone, after)[0].astimezone(UTC)
    wednesday = datetime(2026, 12, 23, 12, tzinfo=UTC)
    check("Monday 08:00 in India is 02:30 UTC", due(1, time(8), "Asia/Kolkata", wednesday) == datetime(2026, 12, 28, 2, 30, tzinfo=UTC))
    monday = datetime(2026, 12, 28, 2, 30, tzinfo=UTC)
    check("at that very moment the next one is a week later; a second before, it is this one", due(1, time(8), "Asia/Kolkata", monday) == monday + timedelta(days=7) and due(1, time(8), "Asia/Kolkata", monday - timedelta(seconds=1)) == monday)
    check("every day: later today, or tomorrow", due(None, time(18), "UTC", wednesday).day == 23 and due(None, time(12), "UTC", wednesday).day == 24)
    check("summer time: the same time on the wall", due(7, time(8), "Europe/Berlin", datetime(2026, 3, 23, tzinfo=UTC)) == datetime(2026, 3, 29, 6, tzinfo=UTC) and due(7, time(8), "Europe/Berlin", datetime(2026, 3, 16, tzinfo=UTC)) == datetime(2026, 3, 22, 7, tzinfo=UTC))
    skipped = due(None, time(2, 30), "Europe/Berlin", datetime(2026, 3, 28, 12, tzinfo=UTC))
    check("an hour that the clocks skip still comes once that day", skipped.date() == date(2026, 3, 29), skipped)

    print("\n== who may switch it on ==")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="owner")
    space = lambda name, role: signed.space(team, name, role)
    put = lambda name, role, on=True, zone="Asia/Kolkata": schedules.put(space(name, role), "brief", None, 1, time(8), zone, on)

    def refused(fn):
        try:
            fn()
            return ""
        except Exception as e:  # noqa: BLE001
            return type(e).__name__
    check("editors and viewers do not, whatever the app believes", [refused(lambda: put("ben", "editor")), refused(lambda: put("ben", "owner")), refused(lambda: put("cleo", "owner"))] == ["Refused", "InsufficientPrivilege", "InsufficientPrivilege"])
    check("an unknown time zone is refused", refused(lambda: put("dan", "owner", zone="Mars/Base")) == "Refused")
    made = put("dan", "owner")
    check("it works for the owner who switched it on, and the database sets that", str(made.run_as) == str(signed.user_id("dan").person) and made.next_due is not None and made.enabled)

    def name_somebody():
        with database.transaction(space("dan", "owner")) as conn:
            conn.execute("UPDATE schedules SET run_as = %s", (str(signed.user_id("asha").person),))
    check("... nobody can name somebody else", refused(name_somebody) == "InsufficientPrivilege")
    ben, boss = asha.another("ben").within(team), asha.within(team)
    seen = send(ben, "GET", "/schedules")
    check("the team sees it and who it works for; only owners may change it", seen["schedules"][0]["runAs"] == "dan@example.com" and seen["mayChange"] is False and send(boss, "GET", "/schedules")["mayChange"] is True, seen)
    check("another workspace does not see it", send(asha, "GET", "/schedules")["schedules"] == [] and send(asha, "GET", f"/schedules/{made.id}")["success"] is False)

    print("\n== due once ==")
    jobs = lambda: root.execute("SELECT kind, created_by::text, workspace_id::text, (settings->>'due')::bigint FROM jobs WHERE kind IN ('make_brief', 'fetch_feed') ORDER BY created_at, settings->>'due'").fetchall()
    t = made.next_due
    check("before its time: nothing", look(t - timedelta(seconds=1))[0] == 0 and jobs() == [])
    meet, got = threading.Barrier(4), []

    def worker():
        meet.wait()
        got.append(schedules.run_due(t + timedelta(seconds=20)))
    threads = [threading.Thread(target=worker) for _ in range(4)]
    [x.start() for x in threads], [x.join() for x in threads]
    check("four workers at the same moment: one job, for that person and workspace", sum(got) == 1 and jobs() == [("make_brief", str(signed.user_id("dan").person), team, int(t.timestamp()))], (got, jobs()))
    check("the next one is a week later", schedules.get(space("asha", "owner"), made.id).next_due == t + timedelta(days=7))
    check("a clock that is set back does not do it again", look(t - timedelta(days=2))[0] == 0 and look(t + timedelta(seconds=30))[0] == 0 and len(jobs()) == 1)
    off = t + timedelta(days=22, hours=3)
    check("the computer was off for three weeks: one job, for the latest Monday", look(off)[0] == 1 and len(jobs()) == 2 and jobs()[-1][3] == int((t + timedelta(days=21)).timestamp()), jobs())
    after = schedules.get(space("asha", "owner"), made.id)
    check("... and then the next Monday", after.next_due == t + timedelta(days=28) and after.last_due == t + timedelta(days=21), after)
    put("dan", "owner", on=False)
    check("switched off: nothing", look(off + timedelta(days=30))[0] == 0 and schedules.get(space("asha", "owner"), made.id).next_due is None)

    print("\n== the person behind it ==")

    def after_change(change, back):
        s = put("dan", "owner")
        root.execute("UPDATE jobs SET status = 'done', ended_at = now() WHERE status = 'waiting'")          # one that waits already would hide a second one
        n = len(jobs())
        change()
        look(s.next_due + timedelta(minutes=1))
        now = schedules.get(space("asha", "owner"), s.id)
        back()
        return len(jobs()) - n, now.enabled, now.stopped
    dan = signed.user_id("dan").person
    check("no owner any more: it stops itself and says so", after_change(lambda: signed.put_in(team, "dan", "editor"), lambda: signed.put_in(team, "dan", "owner")) == (0, False, "role"))
    check("... in words", "not an owner any more" in send(boss, "GET", "/schedules")["schedules"][0]["stopped"])
    check("left the team: the same", after_change(lambda: signed.put_in(team, "dan", None), lambda: signed.put_in(team, "dan", "owner")) == (0, False, "role"))
    check("paused by the administrator: nothing is done, and it goes on afterwards", after_change(lambda: root.execute("UPDATE users SET paused_at = now() WHERE id = %s", (str(dan),)), lambda: root.execute("UPDATE users SET paused_at = NULL WHERE id = %s", (str(dan),))) == (0, True, ""))
    again = put("asha", "owner")
    check("another owner switches it on: it works for that one", str(again.run_as) == str(signed.user_id("asha").person) and again.stopped == "")

    print("\n== late data ==")
    csv = lambda *days: pd.DataFrame({"day": list(days), "amount": range(len(days))}).to_csv(index=False).encode()

    def upload(name, *days):
        url = send(asha, "POST", "/upload", data=csv(*days), headers={"x-filename": name})["url"]
        send(asha, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(asha, "GET", "/datasets")["datasets"] if d["name"] == name)
    feed = send(asha, "POST", "/feeds", {"name": "Orders", "datasetId": upload("a.csv", "2026-10-01", "2026-10-18"), "dateColumn": "day", "completeTo": "2026-10-18"})["feed"]["id"]
    at = lambda *d: datetime(*d, 12, tzinfo=UTC)
    alerts = lambda: [a["sentence"] for a in send(asha, "GET", "/alerts")["alerts"]]
    check("nothing is expected: never late", look(at(2027, 5, 1))[1] == 0)
    send(asha, "PATCH", f"/feeds/{feed}", {"expectedEvery": 7})
    check("on the expected day it is not late yet, on the day after it is", look(at(2026, 10, 25))[1] == 0 and look(at(2026, 10, 26))[1] == 1)
    check("in words", alerts() == ["Newer data for Orders was expected by 25 Oct 2026. The data now ends on 18 Oct 2026."], alerts())
    got.clear()
    root.execute("DELETE FROM alerts")
    threads = [threading.Thread(target=lambda: (meet.wait(), got.append(schedules.note_late(date(2026, 11, 1))))) for _ in range(4)]
    [x.start() for x in threads], [x.join() for x in threads]
    check("four workers at the same moment: one alert, and it is not repeated on the next days", sum(got) == 1 and look(at(2026, 11, 20))[1] == 0 and len(alerts()) == 1, got)
    done = send(asha, "POST", f"/feeds/{feed}/files", {"datasetId": upload("b.csv", "2026-10-01", "2026-11-19"), "completeTo": "2026-11-19"})
    check("newer data came: not late, until the next expected day has passed", done["state"] == "current" and look(at(2026, 11, 20))[1] == 0 and look(at(2026, 11, 27))[1] == 1 and len(alerts()) == 2, done)
    check("somebody else sees none of it", send(asha.another("ben"), "GET", "/alerts")["alerts"] == [])
    real, schedules.run_due = schedules.run_due, lambda now: 1 / 0
    check("an error does not end the clock", look(at(2026, 11, 28)) == (0, 0))
    schedules.run_due = real
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
