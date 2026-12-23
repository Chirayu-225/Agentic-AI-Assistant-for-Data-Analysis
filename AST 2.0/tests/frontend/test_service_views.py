"""
test_service_views.py - the administrator's page from the real TypeScript: what it says when all is well and when something is not.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_service_views     (needs Node and the web app's packages)
"""
import json
import os
import re
import shutil
import subprocess

from tests.frontend import test_history_views as pages

FAIL = []
SHOW = r"""
const page = load("components/ServicePanel"), words = load("lib/service");
const oneDay = { day: "2025-12-20", aiCalls: 40, backup: 2, backupFailed: 1, questions: 1234, failures: 3, refused: 4, jobs: 5, jobsFailed: 1, waitSeconds: 1.5 };
const now = { success: true, processes: [{ kind: "backend", started: "2025-12-20T10:00:00+00:00", main: "closed", backup: "none" }, { kind: "worker", started: "2025-12-20T10:00:00+00:00", main: "closed", backup: "none" }],
  days: [oneDay], databaseBytes: 5e7, filesBytes: 1536, freeBytes: 2e11, cap: 400, auditFine: true, auditEntries: 12345, checkedAt: "2025-12-20T12:00:00+00:00" };
const person = { id: "i", email: "asha<b>@example.com", lastSeen: null, aiCalls: 3, limit: 100, ownLimit: false, items: 7, bytes: 0, admin: true, paused: false };
const inTable = (e) => out(h("table", null, h("tbody", null, e)));
process.stdout.write(JSON.stringify({
  fine: out(h(page.NowView, { now })), bad: out(h(page.NowView, { now: { ...now, processes: [{ ...now.processes[0], main: "open" }], auditFine: false, cap: 0 } })),
  days: out(h(page.DaysView, { now })), none: out(h(page.DaysView, { now: { ...now, days: [] } })),
  person: inTable(h(page.PersonRow, { person })), own: inTable(h(page.PersonRow, { person: { ...person, admin: false, ownLimit: true, limit: null } })),
  jobs: out(h(page.JobRows, { jobs: [{ kind: "auto_analyze", status: "running", createdAt: "2025-12-20T10:00:00+00:00", startedAt: null, endedAt: null, attempt: 2 }, { kind: "new_kind", status: "done", createdAt: "2025-12-20T10:00:00+00:00", startedAt: null, endedAt: null, attempt: 1 }] })),
  paused: inTable(h(page.PersonRow, { person: { ...person, paused: true } })),
  actions: [false, true].map((paused) => out(h(page.PersonActions, { person: { ...person, paused }, change() {}, busy: false }))),
  limits: ["", " 30 ", "0", "1000000", "1000001", "-1", "1.5", "ten"].map((t) => words.typedLimit(t) === undefined ? "refused" : words.typedLimit(t)),
  sizes: [0, 999, 1536, 5e7, 2e11].map(words.size), providers: [[], ["none"], ["closed", "open"], ["closed", "half_open"], ["closed", "none"]].map(page.providerWords),
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(pages.WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    script = pages.HARNESS[:pages.HARNESS.index("process.stdout.write")] + SHOW
    r = subprocess.run([node, "-", pages.WEB], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the views render under Node", r.returncode == 0, r.stderr[-1500:])
    if r.returncode:
        raise SystemExit(1)
    o = json.loads(r.stdout)
    words = {k: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", v.replace("<!-- -->", ""))).strip() for k, v in o.items() if isinstance(v, str)}
    check("all is well: said in words", all(x in words["fine"] for x in ("Backends running 1", "Workers running 1", "Main AI provider fine", "Backup AI provider not set up", "40 of 400", "intact, 12,345 entries")), words["fine"])
    check("no worker, a provider that does not answer and a broken chain stand out", words["bad"].count("documents and reports wait") == 1 and "not answering, left out for a while" in words["bad"] and "BROKEN" in words["bad"] and o["bad"].count("text-danger-soft") == 3, words["bad"])
    check("without a cap no cap is shown", "everybody 40 Database" in words["bad"], words["bad"])
    check("a day with its totals", "20 Dec 40 2 1,234 3 4 5 1 1.5 s" in words["days"], words["days"])
    check("nothing counted yet", "Nothing was counted yet." in words["none"])
    check("a person, with the address as text", "asha&lt;b&gt;@example.com" in o["person"] and "(administrator)" in words["person"] and "3 of 100" in words["person"], words["person"])
    check("a limit of their own is marked", "3 of no limit (set for this person)" in words["own"], words["own"])
    check("a paused person is marked", "(paused)" in words["paused"] and "(paused)" not in words["person"])
    check("pause for one who works, resume for one who is paused", ["Pause" in a and "Resume" not in a for a in o["actions"]] == [True, False] and "Resume" in o["actions"][1] and "Pause<" not in o["actions"][1], o["actions"])
    check("a limit is a whole number or nothing", o["limits"] == [None, 30, 0, 1000000, "refused", "refused", "refused", "refused"], o["limits"])
    check("jobs by a plain name, also a kind the page does not know", "Auto-Analyze running (try 2)" in words["jobs"] and "Other done" in words["jobs"] and "new_kind" not in o["jobs"], words["jobs"])
    check("sizes in words", o["sizes"] == ["0 bytes", "999 bytes", "1.5 KB", "47.7 MB", "186 GB"], o["sizes"])
    check("providers in words", o["providers"] == ["not known: no process is running", "not set up", "not answering, left out for a while", "being tried again", "fine"], o["providers"])
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
