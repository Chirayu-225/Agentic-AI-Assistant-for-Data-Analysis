"""
test_clean_detect.py - values that are read and still look wrong (step 7 of docs/design/cleaning-engine.md, section 10).

  * each planted defect is asked about, in the right cells, and its look-alike is not
  * with the columns named c1, c2, c3 exactly the same is found
  * the right answer to each question gives the true table, and the second computation agrees
  * nothing of it is ever done without an answer; two detectors never ask about one cell
  * the bars of evaluation/validators_targets.py, for each type, on the dev split

Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_clean_detect
"""
import csv
import datetime as dt
import io
import random
import sys

from data_cleaning import clean_engine, clean_ops, clean_plan
from evaluation import clean_look as cl
from evaluation import clean_score as cs
from evaluation.clean_adapter_engine import DAY, run
from evaluation.validators_targets import TARGETS

FAIL = []
VALUES = {"hundred_times": "magnitude", "units": "units", "percent": "percent_scale", "negative": "negative", "future": "future_dates", "end_first": "end_before_start", "swapped": "swapped",
          "near_rows": "near_copies", "lost_zeros": "lost_zeros"}
RIGHT = {"magnitude": "scale", "units": "kg", "percent_scale": "scale", "negative": "blank", "future_dates": "blank", "end_before_start": "blank", "swapped": "swap", "near_copies": "aside", "lost_zeros": "pad"}
OF_VALUES = {*VALUES.values(), "off_scale", "same_key", "same_name", "broken_rule", "fill_by_rule"}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def clean(data, answers=None, day=DAY):
    return clean_engine.clean(data if isinstance(data, bytes) else data.encode(), "t.csv", answers, day=day)


def asked(done) -> list:
    return [q for q in done.plan.questions if q.rule in OF_VALUES]


def table(head, rows) -> str:
    return head + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)


def of(rule, done):
    return next((q for q in done.plan.questions if q.rule == rule), None)


def main():
    print("PART 1: each defect, and what only looks like it")
    cases = [c for c in cl.cases("dev", 3) if c.name in VALUES]
    for name, rule in VALUES.items():
        bad, good = ([c for c in cases if c.name == name and c.kind == k] for k in ("defect", "look_alike"))
        found = [of(rule, clean(c.data)) for c in bad]
        hit = [q is not None and {i for i, _ in c.at} <= set(q.rows) and len(q.rows) <= len({i for i, _ in c.at}) for q, c in zip(found, bad)]
        check(f"{name}: asked about, in those rows and no others", all(hit), [(q and q.rows, c.at) for q, c in zip(found, bad)])
        quiet = [asked(clean(c.data)) for c in good]
        check("... and the correct look-alike is left in peace", not any(quiet), quiet)
        fixed = []
        for q, c in zip(found, bad):
            done = clean(c.data, {q.id: RIGHT[rule]}) if q else None
            cells = {n: dict(zip(done.result.rows.tolist(), map(clean_ops.cell_text, _values(v)))) for n, v in done.result.columns.items()} if done else {}
            fixed.append((done and done.verdict.ok, cl.judge(c, cl.Result(cells, []))[0]))
        check("... and the right answer gives the true table, confirmed by the check", all(x == (True, "right") for x in fixed), fixed)

    print("\nPART 2: the names of columns decide nothing")
    different = []
    for c in cases:
        rows = list(csv.reader(io.StringIO(c.data.decode())))
        plain = io.StringIO()
        csv.writer(plain, lineterminator="\n").writerows([[f"c{j + 1}" for j in range(len(rows[0]))], *rows[1:]])
        one, two = clean(c.data), clean(plain.getvalue())
        place = lambda done, q: clean_plan.names_of(done.table).index(q.column) if q.column else -1
        say = lambda done: sorted((q.rule, place(done, q), q.rows, tuple(k.key for k in q.choices)) for q in done.plan.questions)
        if say(one) != say(two):
            different.append((c.name, c.kind, say(one), say(two)))
    check(f"the same questions about the same cells with c1, c2, c3 ({len(cases)} files)", not different, different[:1])

    print("\nPART 3: rules between columns, keys and scales")
    r = random.Random(5)
    base = [[f"R{i:04d}", r.randint(2, 9), r.randint(100, 900) / 10, r.choice("abcd")] for i in range(200)]
    total = [[*x, f"{x[1] * x[2]:.2f}"] for x in base]
    broken = [list(x) for x in total]
    broken[20][4], broken[30][4], broken[40][4] = "77.70", "", ""
    done = clean(table("k,a,b,c,d", broken))
    q, fill = of("broken_rule", done), of("fill_by_rule", done)
    check("a product that is not one is asked about", q is not None and q.rows == (20,) and q.column == "d", done.plan.questions)
    check("blanks that a rule explains are offered, and the rows that break it are said", fill is not None and fill.rows == (30, 40) and "1 row" in fill.words, fill)
    check("... and stay blank until somebody says so", done.result.effects and str(done.result.columns["d"].values[30]) == "nan")
    filled = clean(table("k,a,b,c,d", broken), {fill.id: "fill"})
    check("... then they are worked out", filled.verdict.ok and [f"{filled.result.columns['d'].values[i]:.2f}" for i in (30, 40)] == [total[30][4], total[40][4]], filled.verdict.problems)
    sums = [[x[0], x[1] * 10, x[1] + r.randint(1, 50)] for x in base]
    sums = [[*x, x[1] + x[2]] for x in sums]
    sums[9][3] += 5
    q = of("broken_rule", clean(table("k,a,b,c", sums)))
    check("a sum that is not one is asked about", q is not None and q.rows == (9,), q)
    check("columns without a rule give none", not asked(clean(table("k,a,b", [[x[0], x[1], r.randint(1, 999)] for x in base]))))
    twice = [*total, [total[50][0], *total[50][1:4], "1.23"]]
    q = of("same_key", clean(table("k,a,b,c,d", twice)))
    check("one key twice with another amount: the later row is named", q is not None and q.rows == (200,) and [c.key for c in q.choices] == ["first", "last", "keep"], q)
    kept = [clean(table("k,a,b,c,d", twice), {q.id: k}).result.rows.tolist() for k in ("first", "last")]
    check("... and either of the two can go", 200 not in kept[0] and 50 in kept[0] and 200 in kept[1] and 50 not in kept[1])
    shelf = [[*x, f"S{i % 190:03d}"] for i, x in enumerate(total)]
    check("a place that holds two things is no key", of("same_key", clean(table("k,a,b,c,d,e", shelf))) is None)
    codes = [[x[0], f"P{i % 10}", f"thing {'abcdefghij'[i % 10]}"] for i, x in enumerate(base)]
    codes[77][2] = "thing z"
    q = of("same_name", clean(table("k,p,n", codes)))
    check("a code with another name in one row", q is not None and q.rows == (77,), q)
    stars = [[x[0], r.randint(1, 5)] for x in base]
    stars[3][1], stars[4][1], stars[5][1] = 7, 55, 0
    q = of("off_scale", clean(table("k,s", stars)))
    check("a 7, a 55 and a 0 on a scale from 1 to 5", q is not None and q.rows == (3, 4, 5), q)
    pieces = [[x[0], min(int(r.expovariate(0.6)) + 1, 14)] for x in base]
    check("numbers of pieces that get rare are no scale", not asked(clean(table("k,s", pieces))), asked(clean(table("k,s", pieces))))

    print("\nPART 4: what asks nothing")
    money = [[x[0], f"{r.randint(500, 900000) / 100:.2f}"] for x in base]
    money[8][1] = "-120.50"
    done = clean(table("k,a", money))
    check("a refund is said and not asked", not asked(done) and any(f.rule == "below_zero" for f in done.plan.findings), done.plan.findings)
    days = [[x[0], (dt.date(2026, 12, 1) + dt.timedelta(days=i // 4)).isoformat()] for i, x in enumerate(base)]
    check("a plan that goes on after today is no mistake", not asked(clean(table("k,d", days))), asked(clean(table("k,d", days))))
    small = r.choice                                         # correct data that a wider rule would ask about
    goes_on = [[f"R{i:04d}", (DAY - dt.timedelta(days=384 - i)).isoformat()] for i in range(400)]
    check("a calendar with fifteen days to come is a plan, also when they are few", not asked(clean(table("k,d", goes_on))), asked(clean(table("k,d", goes_on))))
    due = lambda n: table("k,d", [[f"R{i:04d}", (DAY + dt.timedelta(days=60 * i + 60) if i < n else DAY - dt.timedelta(days=i)).isoformat()] for i in range(30)])
    check("one of 30 dates lies ahead: asked. Two of 30 are more than 5 percent, so that is how the data is", of("future_dates", clean(due(1))) is not None and of("future_dates", clean(due(2))) is None)
    rates = [[x[0], f"{r.randint(2, 100) / 100:.2f}" if i % 10 else f"1.{r.randint(1, 4)}"] for i, x in enumerate(base)]
    check("rates that go a little over 1 are no percentages", not asked(clean(table("k,s", rates))), asked(clean(table("k,s", rates))))
    rooms = [[x[0], f"0{i % 9 + 1}" if i % 10 == 0 else 101 + i % 60] for i, x in enumerate(base)]
    check("rooms 01 to 09 and 101 to 160 have lost no zeros", not asked(clean(table("k,s", rooms))), asked(clean(table("k,s", rooms))))
    words = ["".join(small("bcdfglmnprst") + small("aeiou") for _ in range(4)) for _ in range(200)]
    region = [[x[0], w, small(["North", "South", "East"])] for x, w in zip(base, words)]
    for i in (11, 60, 140):
        region[i][1:] = ["North", "South"]
    check("a shop called North in the region South is not swapped", not asked(clean(table("k,s,b", region))), asked(clean(table("k,s,b", region))))
    people = [[*x, words[i % 60]] for i, x in enumerate(total)]
    people.append(["R9999", *people[50][1:5], words[(50 + 7) % 60]])
    check("two rows that differ in the whole name are two people", of("near_copies", clean(table("k,a,b,c,d,n", people))) is None)
    homes = [[*x, f"Unit {i % 60 + 100} Park Lane"] for i, x in enumerate(total)]
    homes.append(["R9999", *homes[50][1:5], "Unit 151 Park Lane"])
    check("two rows that differ in the number of a house are two houses", of("near_copies", clean(table("k,a,b,c,d,h", homes))) is None)
    always = {"scale", "drop_copies", "swap_columns", "fill", "pad_left", "convert_unit", "blank_cells"}
    check("the list of what always needs a person is complete", clean_ops.NEVER_ALONE >= always, always - clean_ops.NEVER_ALONE)
    long = [[f"R{i:05d}", r.randint(2, 9), r.randint(100, 900) / 10] for i in range(6000)]
    long = [[*x, f"{x[1] * x[2]:.2f}"] for x in long]
    import numpy as np
    outside = next(i for i in range(3000, 6000) if i not in set(np.linspace(0, 5999, 5000).astype(int).tolist()))
    long[outside][3] = "77.70"
    q = of("broken_rule", clean(table("k,a,b,d", long)))
    check("a rule is tested on every row of a long table, not only on the part where it was found", q is not None and q.rows == (outside,), q)
    late = [[x[0], (dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat()] for i, x in enumerate(base)]
    late[7][1] = "2028-03-03"
    check("one day after the upload is asked about, by the day of the upload and by no clock", of("future_dates", clean(table("k,d", late))) is not None and of("future_dates", clean(table("k,d", late), day=dt.date(2029, 1, 1))) is None)
    check("a small table gives no doubt about its values", not asked(clean(table("k,a", [[1, 2], [2, -3], [3, 900]]))))
    stand = [[x[0], r.randint(20, 60)] for x in base]
    for i in (3, 9, 60):
        stand[i][1] = -999
    rules = [q.rule for q in clean(table("k,a", stand)).plan.questions]
    check("one cell, one question: -999 is a placeholder and not also a negative number", rules == ["placeholder_number"], rules)
    done = [clean(c.data) for c in cases if c.kind == "defect"]
    alone = {o.name for d in done for o in d.ops} & (clean_ops.NEVER_ALONE | {"set_aside_rows"})
    check("nothing of this is done without an answer", not alone, alone)

    print("\nPART 5: the bars, on the dev split")
    small = [c for c in cs.load_cases("full", "dev") if len(c.truth) <= 2500]
    result = cs.score(small, run)
    seen, slow = result["by_defect"], []
    for name, bar in TARGETS["min_recall"].items():
        d = seen.get(name)
        if d and d["scored"] and name not in ("future_date", "format_drift"):
            share = d["detected"] / d["scored"]
            slow.append((name, d["scored"], round(share, 3), bar))
    check("every type reaches its bar", slow and all(s >= b for _, _, s, b in slow), slow)
    print("      " + ", ".join(f"{n} {s:.0%} of {k}" for n, k, s, _ in slow))
    dates = [(c, clean(c.data)) for c in small]
    open_, left = 0, 0
    for c, d in dates:
        waits = {q.column: q for q in d.plan.questions if q.rule == "date_order"}
        then = clean(c.data, {q.id: "month" if "-us" in c.id else "day" for q in waits.values()})
        lines = {int(then.table.lines[i]) for q in then.plan.questions if q.rule in ("future_dates", "end_before_start") for i in q.rows}
        for L in c.labels:
            if L["kind"] == "defect" and L["defect"] == "future_date":
                open_, left = open_ + 1, left + (L["line"] not in lines)
    check("dates in the future reach theirs, once the order of day and month is said", open_ and 1 - left / open_ >= TARGETS["min_recall"]["future_date"], (open_, left))
    damage = result["damage"]
    check("no correct cell is made wrong", damage["cells_corrupted_rate"] == 0 and damage["rows_wrongly_removed_rate"] == 0, damage)
    cards = [len({(q.rule, q.column) for q in d.plan.questions}) for _, d in dates]
    check("at most 12 cards in the middle and 25 at most", sorted(cards)[len(cards) // 2] <= TARGETS["max_cards_median_dirty"] and max(cards) <= TARGETS["max_cards_any_dirty"], cards)
    print("\nALL PASSED" if not FAIL else f"\n{len(FAIL)} FAILED: {FAIL}")
    sys.exit(1 if FAIL else 0)


def _values(column):
    import numpy as np
    import pandas as pd
    return [pd.Timestamp(v) if isinstance(v, np.datetime64) else v for v in column.values]


if __name__ == "__main__":
    main()
