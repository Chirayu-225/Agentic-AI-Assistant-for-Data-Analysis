"""
test_calculations.py - metrics as pure calculations: periods, values, ratios and where a change is. No database, no AI.

  * the figures of three made-up tables are those worked out by hand (tests/metrics/planted.py)
  * year change, week 53, leap day, times of day, blanks, negative and zero totals, new and ended groups
  * the parts of a change add up to it in 10,000 random cases
  * two computations have to agree: a wrong period function and a wrong engine are noticed

Run from the "AST 2.0" folder:   python -m tests.metrics.test_calculations
"""
import contextlib
import io
import math
import random
from datetime import date

import pandas as pd

from metrics import breakdown, periods, values
from metrics.definition import Definition, Part, Unusable, fits, read, sentence
from tests.metrics import planted

FAIL = []
PAID = [{"column": "status", "op": "!=", "value": "Cancelled"}]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def says(fn, *kinds):
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            fn()
    except kinds or (Exception,) as e:
        return str(e) or type(e).__name__
    return None


def make(agg="sum", column="amount", day="order_date", **more) -> Definition:
    return read({"calculation": {"agg": agg, **({"column": column} if agg != "count" else {})}, "date": day, **more})


def table(days, amounts=None, **columns) -> pd.DataFrame:
    return pd.DataFrame({"order_date": pd.to_datetime(pd.Series(days), format="mixed"), "amount": amounts if amounts is not None else [1] * len(days), **columns})


def test_periods():
    print("== periods ==")
    of = lambda text, period: periods.starts(pd.Series(pd.to_datetime([text])), period)[0].date()
    check("31 December 2025 is in the week of 29 December, 1 January 2026 too", of("2025-12-31", "week") == of("2026-01-01", "week") == date(2025, 12, 29))
    check("... and in different months", of("2025-12-31", "month") == date(2025, 12, 1) and of("2026-01-01", "month") == date(2026, 1, 1))
    check("week 53: 3 January 2027 belongs to the week of 28 December 2026", of("2027-01-03", "week") == date(2026, 12, 28) == date.fromisocalendar(2026, 53, 1))
    check("... whose year before is a Monday, 52 weeks earlier", periods.year_before(date(2026, 12, 28), "week") == date(2025, 12, 29))
    check("a leap day is in February", of("2028-02-29", "month") == date(2028, 2, 1) and periods.end_of(date(2028, 2, 1), "month") == date(2028, 2, 29))
    check("one minute before midnight is still the same day, Sunday still the same week", of("2026-12-06 23:59", "day") == date(2026, 12, 6) and of("2026-12-06 23:59", "week") == date(2026, 11, 30))
    check("months: one before January is December", periods.step(date(2026, 1, 1), "month", -1) == date(2025, 12, 1) and periods.step(date(2026, 11, 1), "month", 14) == date(2028, 1, 1))
    check("half a week is not finished", not periods.finished(date(2026, 12, 7), "week", date(2026, 12, 12)) and periods.finished(date(2026, 12, 7), "week", date(2026, 12, 13)))
    long = pd.Series(pd.date_range("1899-12-25", "2101-01-10", freq="13h"))
    for period in periods.PERIODS:
        got = periods.starts(long, period)
        check(f"{period}: 200 years of dates agree with a third way", all(g.date() == periods.start_of(d.date(), period) for g, d in zip(got[::97], long[::97])))
    check("blank dates stay blank", periods.starts(pd.Series(pd.to_datetime(["2026-12-06", None])), "week").isna().tolist() == [False, True])
    real = periods._with_pandas
    try:
        periods._with_pandas = lambda dates, period: real(dates, period) - pd.Timedelta(days=1)       # weeks that begin on Sunday, say
        check("a wrong period function is noticed", says(lambda: of("2026-12-06", "week"), periods.PeriodMismatch) is not None)
        periods._with_pandas = lambda dates, period: real(dates, period).where(dates.dt.day != 31)
        check("... also one that is wrong for a single day of the month", says(lambda: periods.starts(long, "week"), periods.PeriodMismatch) is not None)
    finally:
        periods._with_pandas = real


def test_values():
    print("\n== values ==")
    net = make(filters=PAID)
    got = values.over_time(planted.sales(), net, "week", date(2026, 12, 13))
    check("two weeks as worked out by hand", [(v.value, v.rows) for v in got.values] == list(zip((planted.SALES["before"], planted.SALES["after"]), planted.SALES["rows"])), got)
    check("... and the row without a date is counted", got.without_date == planted.SALES["without_date"])
    early = values.over_time(planted.sales(), net, "week", date(2026, 12, 12))
    check("a week that is not over is left out, and its rows are said", len(early.values) == 1 and early.open == 4, early)
    gap = table(["2026-11-30", "2026-12-15"], [5, 7])
    check("a week without rows: 0 for a sum", [v.value for v in values.over_time(gap, make(), "week", date(2026, 12, 20)).values] == [5, 0, 7])
    empty = values.over_time(gap, make("avg"), "week", date(2026, 12, 20)).values
    check("... and no value for an average", [(v.value, v.status) for v in empty] == [(5, "ok"), (None, "none"), (7, "ok")], empty)
    per = make(dividedBy={"agg": "count"})
    check("a ratio is one verified number divided by another", [v.value for v in values.over_time(gap, per, "week", date(2026, 12, 20)).values] == [5, None, 7])
    zero = values.over_time(table(["2026-12-07"] * 2, [5, 6], n=[1, -1]), make(dividedBy={"agg": "sum", "column": "n"}), "week", date(2026, 12, 13)).values
    check("nothing below the line gives no value, never 0", zero[0].value is None and zero[0].status == "none", zero)
    blank = values.over_time(table(["2026-12-07"] * 2, [None, None]).astype({"amount": "float"}), make(), "week", date(2026, 12, 13)).values
    check("a week with blank amounts only has no value", blank[0].value is None and blank[0].rows == 2, blank)
    check("a table without any date gives nothing", values.over_time(table([None, None]), make(), "week", date(2026, 12, 13)).values == [])
    odd = table(["2026-12-07"], [5]).rename(columns={"amount": "p", "order_date": "c0"})
    check("names that the calculation uses itself are not in the way", values.over_time(odd, make("sum", "p", "c0"), "week", date(2026, 12, 13)).values[0].value == 5)
    for agg, want in (("count", 3), ("count_distinct", 2), ("min", 1), ("max", 4), ("median", 4), ("avg", 3), ("sum", 9)):
        got = values.over_time(table(["2026-12-07"] * 3, [1, 4, 4]), make(agg), "week", date(2026, 12, 13)).values[0].value
        check(f"{agg}", got == want, got)
    from analysis import plan_verify, query_plan
    real = query_plan.execute_plan

    def wrong(plan, df):
        done = real(plan, df)
        done.frame["a"] = done.frame["a"] + 1
        return done
    try:
        query_plan.execute_plan = wrong
        check("when the two computations differ, there is no value", says(lambda: values.over_time(planted.sales(), net, "week", date(2026, 12, 13)), values.NotVerified) is not None)
    finally:
        query_plan.execute_plan = real
    real = plan_verify.reference_execute
    try:
        plan_verify.reference_execute = lambda *a: 1 / 0
        check("... and none when the second one cannot run", says(lambda: values.over_time(planted.sales(), net, "week", date(2026, 12, 13)), values.NotVerified) is not None)
    finally:
        plan_verify.reference_execute = real


def explained(df, definition, split, period, before, after):
    parts, whole = values.in_groups(df, definition, period, split, [before, after])
    return breakdown.explain(definition, parts[before], parts[after], whole[before], whole[after])


def test_breakdown():
    print("\n== where a change is ==")
    b = explained(planted.sales(), make(filters=PAID), "region", "week", date(2026, 11, 30), date(2026, 12, 7))
    check("the parts of a sum as worked out by hand, blanks included", {p.group: p.part for p in b.pieces} == planted.SALES["parts"] and b.change == -110, b)
    check("... the largest first, and what is new or ended is said", b.pieces[0].group == "South" and {p.group: p.state for p in b.pieces if p.state != "both"} == {"West": "ended", "East": "new"})
    b = explained(planted.prices(), make("avg", "price", "day"), "product", "month", date(2026, 10, 1), date(2026, 11, 1))
    near = lambda got, want: set(got) == set(want) and all(math.isclose(got[k], want[k], abs_tol=1e-12) for k in want)
    check("an average that falls by the mix alone", (b.before, b.after) == (planted.PRICES["before"], planted.PRICES["after"]) and near({p.group: p.itself for p in b.pieces}, planted.PRICES["itself"])
          and near({p.group: p.size for p in b.pieces}, planted.PRICES["size"]), b)
    b = explained(planted.sales(), make("count_distinct", "status"), "region", "week", date(2026, 11, 30), date(2026, 12, 7))
    check("different values do not add up, so no group has a part", not b.adds_up and all(p.part is None for p in b.pieces) and b.before == 2, b)
    minus = table(["2026-12-01", "2026-12-01", "2026-12-08", "2026-12-08"], [50, -50, -30, 10], g=["a", "b", "a", "b"])
    b = explained(minus, make(), "g", "week", date(2026, 11, 30), date(2026, 12, 7))
    check("negative numbers and a total of 0 are fine for a sum", {p.group: p.part for p in b.pieces} == {"a": -80, "b": 60} and b.change == -20, b)
    ratio = lambda below: make(dividedBy={"agg": "sum", "column": below})
    minus["n"], minus["m"] = [1, -1, 1, 1], [3, -1, 1, 1]
    check("a rate with 0 below is refused", "nothing to divide" in (says(lambda: explained(minus, ratio("n"), "g", "week", date(2026, 11, 30), date(2026, 12, 7)), breakdown.Withheld) or ""))
    check("... and one with a negative group below", "below zero" in (says(lambda: explained(minus, ratio("m"), "g", "week", date(2026, 11, 30), date(2026, 12, 7)), breakdown.Withheld) or ""))
    check("a period without rows has no rate to split", says(lambda: explained(minus, make("avg"), "g", "week", date(2026, 11, 30), date(2027, 1, 4)), breakdown.Withheld) is not None)

    rng = random.Random(7)
    total, rate = make(), make("avg")
    off, worst = 0, 0.0
    for _ in range(10_000):
        names = [f"g{i}" for i in range(rng.randint(1, 8))]
        pick = lambda: {g: (rng.uniform(-1e4, 1e4), rng.choice([rng.uniform(0.01, 50), float(rng.randint(1, 900))])) for g in names if rng.random() < 0.8} or {"g0": (1.0, 1.0)}
        g0, g1 = pick(), pick()
        whole = lambda g: (math.fsum(v[0] for v in g.values()), math.fsum(v[1] for v in g.values()))
        for definition in (total, rate):
            b = breakdown.explain(definition, g0, g1, whole(g0), whole(g1))
            miss = abs(math.fsum(p.part for p in b.pieces) - b.change) / max(1.0, abs(b.before), abs(b.after))
            off, worst = off + (miss > 1e-9), max(worst, miss)
    check("in 10,000 random cases the parts add up to the change", off == 0, worst)
    good = {"a": (10.0, 1.0), "b": (20.0, 1.0)}
    check("groups that are not the whole are refused", says(lambda: breakdown.explain(total, good, good, (31.0, None), (30.0, None)), breakdown.Withheld) is not None
          and "to the whole" in (says(lambda: breakdown.explain(rate, good, good, (30.0, 2.0), (30.0, 3.0)), breakdown.Withheld) or ""))
    check("... and parts that do not add up", says(lambda: breakdown._checked(1.0, 2.0, [breakdown.Piece("a", 1.0, 1.9, 0.9)], 1.0), breakdown.Withheld) is not None)


def test_definitions():
    print("\n== definitions ==")
    full = {"calculation": {"agg": "sum", "column": "amount"}, "date": "order_date", "filters": PAID, "better": "higher", "splits": ["region"], "unit": "₹"}
    d = read(full)
    check("one comes back as it was", read(d.to_dict()) == d)
    check("the sentence says what is left out", sentence(d) == "Sum of amount, only rows where status is filled and is not “Cancelled”, by order_date.", sentence(d))
    fits(d, planted.sales())
    wrong = {"a formula": {**full, "formula": "x"}, "an unknown calculation": {**full, "calculation": {"agg": "eval", "column": "amount"}}, "more in a part": {**full, "calculation": {"agg": "sum", "column": "amount", "sql": "1"}},
             "a filter without a value": {**full, "filters": [{"column": "status", "op": "="}]}, "an unknown filter": {**full, "filters": [{"column": "status", "op": "like", "value": "x"}]},
             "the same split twice": {**full, "splits": ["region", "region"]}, "a unit with digits": {**full, "unit": "10x"}, "no date": {**full, "date": ""}, "no object": "sum"}
    for label, raw in wrong.items():
        check(f"refused: {label}", says(lambda: read(raw), Unusable) is not None)
    df = planted.sales()
    for label, change in {"an unknown column": {"calculation": {"agg": "sum", "column": "profit"}}, "a sum of text": {"calculation": {"agg": "sum", "column": "region"}}, "a date column of numbers": {"date": "amount"},
                          "a filter that does not fit": {"filters": [{"column": "amount", "op": "=", "value": "x"}]}, "a split by dates": {"splits": ["order_date"]}}.items():
        said = says(lambda: fits(read({**full, **change}), df), Unusable)
        check(f"does not fit: {label}", said is not None and "Error" not in said and "[" not in said, said)
    df["one"], df["many"] = "x", [f"v{i}" for i in range(len(df))]
    check("a split needs at least two groups", says(lambda: fits(read({**full, "splits": ["one"]}), df), Unusable) is not None)
    big = pd.concat([df.assign(many=[f"v{i}-{n}" for i in range(len(df))]) for n in range(6)])
    check("... and at most 50, but newer data may have more", says(lambda: fits(read({**full, "splits": ["many"]}), big), Unusable) is not None and says(lambda: fits(read({**full, "splits": ["many"]}), big, new=False)) is None)
    twice = pd.concat([df, df[["amount"]]], axis=1)
    check("two columns of the same name are refused", says(lambda: fits(d, twice), Unusable) is not None)


def main():
    test_periods()
    test_values()
    test_breakdown()
    test_definitions()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
