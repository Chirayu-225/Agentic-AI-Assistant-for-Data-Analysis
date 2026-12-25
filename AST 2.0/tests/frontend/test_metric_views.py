"""
test_metric_views.py - what the pages about regular tables and metrics show, rendered from the real TypeScript.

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
const fig = load("lib/figures"), mf = load("lib/metricForm");
const kf = load("lib/kpiForm");
const side = (name, value) => ({ start: name, name, value, rows: 1 });
const why = (o) => ({ sentence: "Net fell by 27.5%.", unit: "₹", before: side("week A", 400), after: side("week B", 290), note: "This shows where the change is, not what caused it.", data: [{ code: "rows", text: "Few <i>rows</i>." }],
  splits: [{ column: "region", addsUp: true, sentence: "By region, the largest part is South.", others: { count: 12, part: 5 }, groups: [{ name: "South", before: 200, after: 90, part: -110, itself: null, size: null, state: "both" }, { name: "East", before: 0, after: 25, part: 25, itself: null, size: null, state: "new" }] },
    { column: "shop", withheld: "The groups do not add up." }], ...o });
const plan = (o) => ({ id: "s", kind: "fetch", feedId: "f", weekday: null, time: "06:00", timeZone: "UTC", enabled: true, nextDue: null, runAs: "asha@example.com", stopped: "", hasLink: true, lastTry: "2026-12-14T06:00:00Z", lastState: "same", lastSaid: "", ...o });
const brief = (o) => ({ id: "b", week: "2026-12-14", name: "week of 14 Dec 2026", revision: 2, state: "draft", madeAt: "2026-12-21T00:00:00Z", decidedAt: null, decidedBy: null, seen: "s", current: true, endsAt: "2027-01-04T00:00:00Z",
  lines: [{ text: "Net fell by 27.5% <b>.", typedBy: null, changedBy: null }, { text: "We expect ₹−350.", typedBy: "ben@example.com", changedBy: null }, { text: "A holiday.", typedBy: null, changedBy: "ben@example.com" }],
  facts: { name: "w", figures: [{ metric: "m", name: "Net <i>", feed: "Sales", unit: "₹", better: "higher", value: 290, before: 400, percent: -27.5, target: 320, problem: "", expected: { value: 300, low: 250, high: 350, name: "n" }, noForecast: "" },
    { metric: "n", name: "Bad", feed: "Sales", unit: "", better: "neither", value: null, before: null, percent: null, target: null, problem: "Two ways differ.", expected: null, noForecast: "" }],
    alerts: [{ sentence: "Net was low." }], moreAlerts: 2, remarks: [{ metric: "Net", text: "Few rows." }], leftOut: [{ feed: "Stock", completeTo: "2026-12-06" }] }, ...o });
const weekly = { briefs: [], schedule: { enabled: true }, making: false, mayDownload: true, week: { start: "2026-12-14", name: "week of 14 Dec 2026", watched: true, missing: [{ feed: "Orders", completeTo: "2026-12-19" }, { feed: "Stock", completeTo: null }] } };
const kpi = (o) => ({ id: "k", metric: metric({}), period: "week", target: 300, rules: [{ kind: "unusual", settings: {}, enabled: true, why: "There are fewer than 12." }, { kind: "limit", settings: {}, enabled: false, why: "hidden" }], last: series({}), ...o });
const v = (name, value) => ({ start: "2026-12-01", name, value, rows: 3 });
const series = (o) => ({ period: "week", completeTo: "2026-12-13", withoutDate: 0, openRows: 0, problem: "", values: [v("week of 30 Nov 2026", 400), v("week of 7 Dec 2026", 290)], ...o });
const metric = (o) => ({ id: "m", feedId: "f", feed: "Sales", name: "Net <b>revenue</b>", description: "", version: 1, changedAt: "2026-12-14T10:00:00+00:00", sentence: "Sum of amount, by day.", unit: "₹", better: "higher", last: series({}), ...o });
const page = (o) => out(h(load("components/MetricPage").MetricValues, { shown: { metric: metric({}), series: series({ withoutDate: 1, openRows: 4, ...o }), versions: [] } }));
const columns = [["amount", "num"], ["region", "str"], ["paid", "bool"], ["day", "datetime"], ["mixed", "other"]].map(([name, kind]) => ({ name, kind, personal: false, maySplit: false, values: [] }));
const definition = { calculation: { agg: "sum", column: "amount" }, dividedBy: { agg: "count", column: null }, date: "day", filters: [{ column: "amount", op: ">", value: 5 }, { column: "region", op: "in", value: ["North", "South"] }, { column: "paid", op: "=", value: false }], splits: ["region"], unit: "₹", better: "lower" };
process.stdout.write(JSON.stringify({
  row: row({}), viewer: row(held(true), false), empty: row({ current: null, expectedEvery: null, earlier: 0 }), may: row(held(true)), mayNot: row(held(false)),
  first: form({}), next: form({ feeds: [{ id: "f", name: "Sales", dateColumn: "paid", isCurrent: false, fits: true }, { id: "g", name: "Stock", dateColumn: "x", isCurrent: false, fits: false }, { id: "c", name: "Mine", dateColumn: "day", isCurrent: true, fits: true }] }),
  none: form({ dates: [] }), notice: out(h(newer.HeldNotice, { name: "Sales", reasons: [{ code: "a", text: "It ends earlier.", mayAccept: true }] })),
  rows: out(h(load("components/MetricsHome").MetricRows, { metrics: [metric({}), metric({ id: "n", name: "New", last: null }), metric({ id: "p", name: "Bad", last: series({ values: [], problem: "Two ways differ." }) }), metric({ id: "z", name: "Rate", unit: "%", last: series({ values: [v("a", 5), v("b", null)] }) })] })),
  values: page({}), problem: page({ values: [], problem: "Two ways differ." }), nothing: page({ values: [] }), one: page({ values: [v("only", 7)] }),
  chart: out(h(load("components/SeriesChart").default, { title: "Net", unit: "₹", points: [v("one", 1), v("two", null), v("three", 3), { name: "four", value: 4, expected: true, low: 2, high: 6 }] })),
  preview: out(h(load("components/MetricForm").Preview, { sentence: "Sum of <b>.", unit: "₹", last: series({ withoutDate: 12 }) })),
  suggested: out(h(load("components/MetricWords").Suggestions, { onOpen() {}, found: [{ name: "Net <i>x</i>", sentence: "Sum of amount.", note: "No row has “Paid” in status: check the spelling.", definition: {} }] })),
  card: out(h(load("components/MonitorHome").KpiCard, { onChange() {}, onStop() {}, kpi: kpi({}) })), calm: out(h(load("components/MonitorHome").KpiCard, { kpi: kpi({ target: 250, rules: [], last: null }) })),
  alert: out(h(load("components/Alerts").AlertRow, { onChanged() {}, metricId: "m", alert: { id: "a", kind: "limit", sentence: "It was <b>low</b>.", state: "seen", note: "n", at: "2026-12-14T00:00:00Z", handledAt: "2026-12-15T00:00:00Z", handledBy: "ben@example.com" } })),
  line: [[1, null, 3, 2], [1], [null, null], [2, 2]].map((values) => out(h(load("components/SmallLine").default, { values, target: null }))),
  kpiForm: [kf.toKpi({ ...kf.NEW_KPI, target: "1,200.5", below: "−3", percent: "20", direction: "down" }), kf.toKpi({ ...kf.NEW_KPI, unusual: false }), kf.fromKpi(5, kf.toKpi({ ...kf.NEW_KPI, above: "7", percent: "12" }).rules), ["abc", "1e5", "1.2.3"].map((above) => { try { kf.toKpi({ ...kf.NEW_KPI, above }); return ""; } catch (e) { return e.message; } })],
  targets: [[5, 5, "higher"], [4, 5, "higher"], [4, 5, "lower"], [6, 5, "lower"], [5, 5, "neither"], [null, 5, "higher"], [5, null, "higher"]].map((a) => kf.onTarget(...a)),
  why: out(h(load("components/WhyPanel").WhyFacts, { why: why({}) })), whyNone: out(h(load("components/WhyPanel").WhyFacts, { why: why({ data: [], splits: [] }) })),
  whyRate: out(h(load("components/WhyPanel").WhyFacts, { why: why({ splits: [{ column: "product", addsUp: true, sentence: "s", others: null, groups: [{ name: "pen", before: 2, after: 2, part: -1, itself: 0, size: -1, state: "both" }] }] }) })),
  outlook: [{ why: "At least 23 are needed." }, { steps: [{ start: "x", name: "week of 14 Dec 2026", value: 5, low: 1, high: 9 }], sentence: "It may be about 5.", assumes: "This assumes it." }].map((outlook) => out(h(load("components/MetricPage").MetricValues, { shown: { metric: metric({}), series: series({}), versions: [] }, outlook }))),
  tile: [{}, { why: "It is not computed yet for the current data.", series: null }, { forecast: { why: "At least 23." } }].map((o) => out(h(load("components/DashboardTile").MetricTile, { tile: { id: "t", what: "metric", itemId: "m", title: "Net", metric: metric({}), series: series({}), why: "", ...o } }))),
  frame: [true, false].map((mayChange) => out(h(load("components/DashboardTile").default, { tile: { id: "t", what: "metric", itemId: "m", title: "Net <b>x</b>", why: "w", series: null }, first: true, last: false, busy: false, onMove() {}, onRemove() {} }))),
  picture: out(h(load("components/DashboardTile").PictureNote, { data: { success: true, item: { id: "a", kind: "question", title: "q", savedAt: "2026-12-14T00:00:00Z" }, sources: [{ id: "d", name: "one.csv", versionNo: 1, currentVersionNo: 2, changed: true }] } })),
  memory: [[{}, true], [{ enabled: false, addedBy: "ben@example.com" }, false]].map(([o, mayChange]) => out(h(load("components/MemoryHome").EntryRow, { entry: { id: "e", kind: "rule", sentence: "Rows are left out where <b>x</b> is yes", enabled: true, feed: "Sales", addedAt: "2026-12-14T00:00:00Z", addedBy: null, ...o }, mayChange, busy: false, onSwitch() {}, onDelete() {} }))),
  remembered: [[{}, true], [{ rules: false, rulesOff: true, used: [] }, true], [{}, false]].map(([o, may]) => out(h(load("components/Remembered").default, { found: { used: [{ id: "e", kind: "note", text: "The <i>south</i> office" }], sentence: "Used 1 rule and 1 note.", rules: true, rulesOff: false, ...o }, onWithoutRules: may ? () => {} : undefined }))), noMemory: out(h(load("components/Remembered").default, { found: undefined })),
  investigated: [{}, { calls: 0, why: undefined }].map((o) => out(h(load("components/Investigate").InvestigationFacts, { found: { title: "t", calls: 2, lines: [{ text: "Net fell.", ai: true }], steps: [{ by: "Data checker", found: ["Complete <b>up to</b> Sunday."] }, { by: "Monitor", found: ["Net fell by 27.5%."] }], why: why({}), ...o } }))),
  told: out(h(load("components/BriefPage").BriefText, { lines: [{ text: "Net fell by 27.5%.", ai: true }, { text: "Plain." }] })),
  brief: out(h(load("components/BriefPage").BriefText, { lines: brief({}).lines })), briefFacts: out(h(load("components/BriefPage").BriefFacts, { facts: brief({}).facts })),
  briefRows: out(h(load("components/BriefsHome").BriefRows, { briefs: ["draft", "approved", "rejected", "expired", "replaced"].map((state) => brief({ id: state, state })) })),
  week: [[{}, true], [{ making: true }, true], [{ week: { ...weekly.week, missing: [] } }, true], [{ week: { ...weekly.week, watched: false } }, true], [{}, false], [{ briefs: [brief({})] }, true], [{ schedule: null }, true]].map(([o, may]) => out(h(load("components/BriefsHome").WeekNote, { list: { ...weekly, ...o }, mayChange: may }))),
  pdf: load("lib/briefPdf").briefParts(brief({ state: "approved", decidedAt: "2026-12-14T00:00:00Z", decidedBy: "dan@example.com" })).map((p) => load("lib/briefPdf").forPdf(p.text)), signs: ["−₹110", "नमस्ते 5", "é “x” – 3 €", "a\u0007b"].map(load("lib/briefPdf").forPdf),
  daily: [[null, true], [null, false], [plan({}), false], [plan({ enabled: false, stopped: "It switched itself off." }), true], [plan({ lastState: "failed", lastSaid: "Google asked for <b>a sign-in</b>." }), true]].map(([schedule, mayChange]) => out(h(load("components/DailySheet").default, { feedId: "f", schedule, mayChange, onChanged() {} }))),
  figures: [[0, "₹"], [null, "₹"], [-1234.567, "₹"], [0.0123, ""], [12.5, "%"], [3, "kg"], [2246.4, "₹"], [-0.5, "$"], [2246.4, "kg"], [1234, "₹"]].map((a) => fig.figure(...a)),
  changes: [[100, 112.5], [0, 5], [-10, 5], [100, 100], [null, 5], [200, 100]].map((a) => fig.change(...a, "₹")),
  ticks: [fig.ticks(0, 97), fig.ticks(-40, 1200), fig.ticks(0, 0), fig.ticks(0, 0.07)],
  definition: mf.toDefinition(mf.toForm(definition), columns), typed: mf.toDefinition({ ...mf.EMPTY, part: { agg: "count", column: "x" }, filters: [{ column: "amount", op: "in", value: "1, 2.5" }, { column: "region", op: "in", value: "North, 5" }, { column: "paid", op: "=", value: "yes" }, { column: "region", op: "is_null", value: "left over" }] }, columns),
  offered: [mf.fitting("sum", columns).map((c) => c.name), mf.fitting("count_distinct", columns).map((c) => c.name), mf.opsFor("str").includes(">"), mf.opsFor("num").includes("contains")],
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
    print("\n== a metric ==")
    check("the list: name as text, value, change against the week before", all(x in w["rows"] for x in ("Net <b>revenue</b>", "₹290", "-27.5%".replace("-", "−"), "Sum of amount, by day.")) and "<b>revenue" not in o["rows"], w["rows"])
    check("... nothing computed yet, a problem and a missing value are said in words, never as 0", all(x in w["rows"] for x in ("computed when opened", "Two ways differ.", "not available")) and " 0" not in w["rows"], w["rows"])
    check("the page: value, rows, comparison, and what is not in it", all(x in w["values"] for x in ("₹290", "from 3 rows", "−27.5% against week of 30 Nov 2026 (₹400)", "1 row has no date and is in no week", "4 rows belong to a week that is not finished")), w["values"])
    check("a problem: the sentence and no figure", "Two ways differ." in w["problem"] and "₹" not in w["problem"] and "<svg" not in o["problem"], w["problem"])
    check("no finished week: it says so", "No week is finished" in w["nothing"] and "13 Dec 2026" in w["nothing"], w["nothing"])
    check("a single week has no comparison", "against" not in w["one"] and "₹7" in w["one"], w["one"])
    check("the chart: a missing value is a gap, a forecast is dashed with its range", o["chart"].count('stroke-dasharray="6 4"') == 1 and "NaN" not in o["chart"] and o["chart"].count("M") >= 4 and "Show as a table" in w["chart"], o["chart"][:600])
    check("before saving: the definition as text, the values, and rows without a date", all(x in w["preview"] for x in ("Sum of <b>.", "₹290", "12 rows have no date")), w["preview"])
    check("suggestions: said to be the AI's and not saved, with the sentence made by code and a warning", all(x in w["suggested"] for x in ("Suggested by the AI", "Nothing is saved until you check", "Net <i>x</i>", "Sum of amount.", "check the spelling")), w["suggested"])
    print("\n== monitoring ==")
    check("a card: value, change, target with a word and a sign, and what a rule cannot say", all(x in w["card"] for x in ("₹290", "−27.5% against week of 30 Nov 2026", "Target ₹300", "✕ not met", "Unusual values cannot be watched now: There are fewer than 12.", "Stop watching")) and "hidden" not in w["card"], w["card"])
    check("... for a viewer without buttons, and not computed yet is said", "Stop watching" not in w["calm"] and "Not computed yet." in w["calm"] and "No rule gives an alert" in w["calm"], w["calm"])
    check("an alert: its sentence as text, who handled it, and what can be done", all(x in w["alert"] for x in ("It was <b>low</b>.", "○ Seen", "by ben@example.com", "Close", "Open again")) and "Mark as seen" not in w["alert"] and "<b>low" not in o["alert"], w["alert"])
    check("the small line: a gap for a missing value, nothing for less than two", o["line"][0].count("M") == 2 and "NaN" not in "".join(o["line"]) and o["line"][1] == o["line"][2] == "" and "<svg" in o["line"][3], o["line"])
    a, b, c, bad = o["kpiForm"]
    check("the form: typed numbers, an emptied rule is switched off, and back again", a["target"] == 1200.5 and [(r["kind"], r["enabled"]) for r in a["rules"]] == [("limit", True), ("change", True), ("unusual", True)] and a["rules"][0]["settings"] == {"above": None, "below": -3}
          and not any(r["enabled"] for r in b["rules"]) and (c["target"], c["above"], c["below"], c["percent"]) == ("5", "7", "", "12") and all("Type a number" in x for x in bad), o["kpiForm"])
    check("a target is met or missed only where a direction is better", o["targets"] == ["met", "missed", "met", "missed", None, None, None], o["targets"])
    d = o["daily"]
    check("the daily sheet: offered to an owner, nothing for others while there is none", "Read a shared sheet every day" in d[0] and d[1] == "" and "Switch" not in d[2] and "every day at 06:00, for asha@example.com" in d[2] and "It had not changed." in d[2], d[:3])
    check("... why it stopped, and what the last try said, as text", "It switched itself off." in d[3] and "Switch on" in d[3] and "&lt;b&gt;a sign-in" in d[4] and "Switch off" in d[4], d[3:])
    print("\n== why, and what next ==")
    check("the parts with their sign, what is new, the others, and a split that is withheld", all(x in w["why"] for x in ("−₹110", "+₹25", "East (new)", "12 others", "+₹5", "By shop: not shown. The groups do not add up.", "not what caused it", "Few <i>rows</i>.")) and "<i>" not in o["why"] and "From its size" not in w["why"], w["why"])
    check("nothing wrong in the data, and no column to split by: both are said", "Nothing unusual was found" in w["whyNone"] and "no columns to split by" in w["whyNone"], w["whyNone"])
    check("an average shows what comes from the group and what from its size", "From the group itself" in w["whyRate"] and "From its size" in w["whyRate"] and "−₹1" in w["whyRate"], w["whyRate"])
    a, b = o["outlook"]
    check("no forecast: the reason; a forecast: the sentence, the assumption, a dashed line and a band", "No forecast. At least 23 are needed." in a and "stroke-dasharray" not in a.lower() and all(x in b for x in ("It may be about 5.", "This assumes it.", "8 of 10")) and 'stroke-dasharray="6 4"' in b.lower() and 'opacity="0.12"' in b, b[-600:])
    print("\n== what is remembered ==")
    a, b = (views.words(x) for x in o["investigated"])
    check("an investigation: each step with who did it and what it found, as text, and how often the AI was asked", all(x in a for x in ("1. Data checker", "Complete <b>up to</b> Sunday.", "2. Monitor", "The AI was asked 2 times.", "WHERE IS IT?")) and "<b>" not in o["investigated"][0], a)
    check("... without AI and without parts", "The AI was not asked." in b and "WHERE IS IT?" not in b, b)
    a, b = (views.words(x) for x in o["memory"])
    check("an entry: its sentence as text, its table, and what can be done", all(x in a for x in ("Rows are left out where <b>x</b> is yes", "RULE · Sales", "Switch off")) and "<b>" not in o["memory"][0], a)
    check("... for a viewer without buttons, with who added it and that it is off", "Switch o" not in b.replace("switched off", "") and "added by ben@example.com" in b and "switched off" in b, b)
    a, b, c = (views.words(x) for x in o["remembered"])
    check("under an answer: what was used as text, a link, and a way to ask without the rules", all(x in a for x in ("Used 1 rule and 1 note.", "The <i>south</i> office", "Ask again without the rules")) and 'href="/memory"' in o["remembered"][0] and "<i>" not in o["remembered"][0], a)
    check("... which is not there without rules, or for a saved answer; and nothing at all when nothing was used", "Ask again" not in b and "Ask again" not in c and o["noMemory"] == "", (b, c))
    check("a sentence that the AI put together is marked, and only that", views.words(o["told"]).count("put together by the AI") == 1, o["told"])
    print("\n== dashboards ==")
    a, b, c = (views.words(x) for x in o["tile"])
    check("a tile: value, change and up to when the data is complete", all(x in a for x in ("₹290", "−27.5% against", "Complete up to")), a)
    check("... without a figure the reason stands alone, and without a forecast its reason", "not computed yet" in b and "₹" not in b and "No forecast. At least 23." in c, (b, c))
    check("the name of a tile is text, and the first one cannot move forward", "Net <b>x</b>" in views.words(o["frame"][0]) and "Net <b>" not in o["frame"][0] and "disabled" in o["frame"][0] and "Take off" in o["frame"][0])
    check("a pinned answer says its day and version, that it does not change, and that the file did", all(x in w["picture"] for x in ("Saved 14 Dec 2026, version 1", "does not change with newer data", "one.csv is on version 2 now")), w["picture"])
    print("\n== weekly brief ==")
    check("a typed figure and other words of a person are marked, computed lines are not", "typed by ben@example.com, not computed" in w["brief"] and "A holiday. ✎ written by ben" in w["brief"] and w["brief"].count("✎") == 2 and "<b>" not in o["brief"], w["brief"])
    check("the figures: value, before, change, target and what is expected; a problem in its place", all(x in w["briefFacts"] for x in ("₹290", "₹400", "−27.5%", "₹320 ✕ not met", "₹300 (₹250 to ₹350)", "Two ways differ.", "not available", "And 2 more", "Stock is left out", "6 Dec 2026")) and "<i>" not in o["briefFacts"], w["briefFacts"])
    check("every state has words and a sign of its own", all(x in w["briefRows"] for x in ("◷ Draft", "✓ Approved", "✕ Rejected", "◌ Ended", "↻ Replaced")))
    a, b, c, d, e, f, g = (views.words(x) for x in o["week"])
    check("what stands between the week and its brief", "Orders ends on 19 Dec 2026, Stock has no file" in a and "newer data arrives" in a and "being made" in b and "no brief for the week of" in c and "Watch a figure first" in d and e == f == "" and "newer data arrives" not in g, (a, b, c, d, e, f, g))
    said = " ".join(p[0] for p in o["pdf"])
    check("the PDF says the same: approval, figures, typed marks, what is left out", all(x in said for x in ("Approved by dan@example.com", "Net fell by 27.5%", "[typed by ben@example.com, not computed]", "Rs 290, -27.5% against Rs 400", "target Rs 320", "Stock is left out")), said)
    check("... and a minus or a currency never disappears; what cannot be shown is a question mark, and is told", o["signs"][0] == ["-Rs 110", False] and o["signs"][1][1] is True and o["signs"][1][0].endswith(" 5") and "?" in o["signs"][1][0] and o["signs"][2] == ['é "x" - 3 EUR ', False] and o["signs"][3] == ["a?b", True], o["signs"])
    print("\n== figures ==")
    check("how they are written", o["figures"] == ["₹0", "not available", "−₹1,234.57", "0.0123", "12.5%", "3 kg", "₹2,246.40", "−$0.50", "2,246.4 kg", "₹1,234"], o["figures"])
    check("a change from 0 or from below 0 is a difference, not a percentage", o["changes"] == ["+12.5%", "+₹5", "+₹15", "no change", "", "−50%"], o["changes"])
    check("clean steps on the axis", o["ticks"] == [[0, 25, 50, 75, 100], [-500, 0, 500, 1000, 1500], [0, 1], [0, 0.02, 0.04, 0.06, 0.08]], o["ticks"])
    print("\n== the form ==")
    check("a saved definition is the same after the form", o["definition"] == {"calculation": {"agg": "sum", "column": "amount"}, "dividedBy": {"agg": "count", "column": None}, "splits": ["region"], "unit": "₹", "better": "lower",
          "filters": [{"column": "amount", "op": ">", "value": 5}, {"column": "region", "op": "in", "value": ["North", "South"]}, {"column": "paid", "op": "=", "value": False}]}, o["definition"])
    check("typed values become numbers only in a column of numbers", [f["value"] for f in o["typed"]["filters"]] == [[1, 2.5], ["North", "5"], True, None] and o["typed"]["calculation"]["column"] is None, o["typed"])
    check("only columns and comparisons that fit are offered", o["offered"] == [["amount"], ["amount", "region", "paid", "day"], False, False], o["offered"])
    print("\n== addresses ==")
    check("only the names on the list reach the service", o["kinds"] == ["feeds", None, None, None, None], o["kinds"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
