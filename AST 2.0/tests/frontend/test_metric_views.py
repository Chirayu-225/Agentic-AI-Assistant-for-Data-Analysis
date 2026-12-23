"""
test_metric_views.py - what the pages about regular tables show, rendered from the real TypeScript.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_metric_views     (needs Node and the web app's packages)
"""
from tests.support import views

FAIL = []
SHOW = r"""
const { FeedRow } = load("components/RegularTables"), newer = load("components/NewerData"), bi = load("lib/bi");
const file = (o) => ({ datasetId: "d", name: "<b>october</b>.csv", completeTo: "2026-10-31", addedAt: "2026-11-01T10:00:00+00:00", ...o });
const feed = (o) => ({ id: "f", name: "Sales <i>", dateColumn: "day", expectedEvery: 7, current: file({}), held: [], earlier: 2, ...o });
const row = (o, mayChange = true) => out(h(FeedRow, { feed: feed(o), mayChange, busy: false, onUse() {}, onLeaveOut() {}, onChange() {}, onDelete() {} }));
const held = (mayAccept) => ({ held: [file({ name: "new.csv", reasons: [{ code: "a", text: "It ends earlier.", mayAccept: true }, { code: "b", text: "Another <u>reason</u>.", mayAccept }] })] });
const offer = (o) => ({ datasetId: "d", dates: [{ column: "day", first: "2026-10-01", last: "2026-10-31" }, { column: "paid", first: "2026-10-02", last: "2026-11-05" }], feeds: [], ...o });
const form = (o) => out(h(newer.NewerDataForm, { offer: offer(o), busy: false, onSend() {} }));
process.stdout.write(JSON.stringify({
  row: row({}), viewer: row(held(true), false), empty: row({ current: null, expectedEvery: null, earlier: 0 }), may: row(held(true)), mayNot: row(held(false)),
  first: form({}), next: form({ feeds: [{ id: "f", name: "Sales", dateColumn: "paid", isCurrent: false, fits: true }, { id: "g", name: "Stock", dateColumn: "x", isCurrent: false, fits: false }, { id: "c", name: "Mine", dateColumn: "day", isCurrent: true, fits: true }] }),
  none: form({ dates: [] }), notice: out(h(newer.HeldNotice, { name: "Sales", reasons: [{ code: "a", text: "It ends earlier.", mayAccept: true }] })),
  kinds: ["feeds", "toString", "__proto__", "datasets", "admin"].map(bi.biKind),
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    o = views.render(SHOW)
    w = {k: views.words(v) for k, v in o.items() if isinstance(v, str)}
    print("== a regular table ==")
    check("its file, up to when it is complete, and how often newer data is expected", all(x in w["row"] for x in ("Sales <i>", "<b>october</b>.csv", "complete up to 31 Oct 2026", "every 7 days", "2 earlier files", "Change", "Delete")), w["row"])
    check("names are shown as text", "<b>october" not in o["row"] and "Sales <i>" not in o["row"])
    check("without a file it says what to do", "Waiting for a file" in w["empty"] and "every" not in w["empty"], w["empty"])
    check("a held file: why, that the one before is used, and both answers", all(x in w["may"] for x in ("new.csv is held", "<b>october</b>.csv is still used", "It ends earlier.", "Use it as it is", "Do not use it")), w["may"])
    check("... only one answer when a reason cannot be accepted", "Use it as it is" not in w["mayNot"] and "Do not use it" in w["mayNot"], w["mayNot"])
    check("a viewer sees why, and no buttons", "is held" in w["viewer"] and "<button" not in o["viewer"], w["viewer"])
    print("\n== is this newer data? ==")
    check("the first time: a name, the date column, and the last date filled in", 'value="2026-10-31"' in o["first"] and "ITS NAME" in w["first"] and "last date in this file is 31 Oct 2026" in w["first"], w["first"])
    check("later: the regular tables that fit, with the last date of their own date column", "Newer data for Sales" in w["next"] and 'value="2026-11-05"' in o["next"] and "ITS NAME" not in w["next"], w["next"])
    check("... one with other columns is marked, and the one this file is in is left out", "Newer data for Stock (columns are missing)" in w["next"] and "Mine" not in w["next"], w["next"])
    check("no dates: it says why not", "no column with dates" in w["none"] and "<form" not in o["none"], w["none"])
    check("a file that is held says so, and where to decide", "The file before is still used" in w["notice"] and 'href="/metrics"' in o["notice"], w["notice"])
    print("\n== addresses ==")
    check("only the names on the list reach the service", o["kinds"] == ["feeds", None, None, None, None], o["kinds"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
