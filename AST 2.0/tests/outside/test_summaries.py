"""
test_summaries.py - the calculations an AI program outside of the app may ask for: only summaries, no private column, no small group.

  * a plan that lists rows, uses a private column in any place, or asks for one person's value is refused
  * in a file with private columns: a group of 4 is joined with others, a group of 5 is shown; filters that leave few rows, or leave few out
  * other files are not limited in this way, and give the same figures as the page
  * the two calculations disagree: no figure

Run from the "AST 2.0" folder:   python -m tests.outside.test_summaries
"""
import contextlib
import io

import numpy as np
import pandas as pd

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def people():
    """Teams of 20, 5, 4, 2 and 1 people. The amounts tell from which person they are."""
    rows = [(t, i) for t, n in (("North", 20), ("South", 5), ("East", 4), ("West", 2), ("Peak", 1)) for i in range(n)]
    return pd.DataFrame({"team": [t for t, _ in rows], "customer_name": [f"Person {i}" for i in range(len(rows))], "amount": [float(1000 + i) for i in range(len(rows))],
                         "bonus": [float(i) if t != "South" or n == 0 else np.nan for i, (t, n) in enumerate(rows)], "age": [20 + i for i in range(len(rows))]})


def run(plan, table, private=(), guarded=False):
    from outside import summaries as sm
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return sm.summarise(plan, table, private, guarded)
    except sm.Refused as e:
        return str(e)


SUM = {"agg": "sum", "column": "amount", "as": "total"}
COUNT = {"agg": "count", "column": None, "as": "n"}
by_team = lambda *what, **more: {"select": [{"column": "team"}, *what], "group_by": ["team"], **more}


def private():
    from outside import summaries as sm
    from security import sending
    print("== which columns are private ==")
    t = people().assign(note=["ok"] * 31 + ["call mark@example.com"], ref=range(9876500000, 9876500032), big=[5.0] * 31 + [9876543210.0], code=["A-1"] * 32, name="x")
    with sending.rules(sending.Rules(private=frozenset({"code"}))):
        got = sm.private_columns(t)
    check("named like personal data, marked, or with personal data in even one cell", got == ["customer_name", "note", "ref", "code", "name"], got)
    with sending.rules(sending.Rules(public=frozenset({"note", "customer name", "ref", "name"}))):
        check("an owner's word counts", sm.private_columns(t) == [], sm.private_columns(t))
    late = pd.DataFrame({"note": [f"line {i}" for i in range(50_000)] + ["mark@example.com"]})
    check("one address after 50,000 cells is found", sm.private_columns(late) == ["note"])

    print("== a private column in any place ==")
    held = ["customer_name"]
    for label, plan in {
        "shown": {"select": [{"column": "customer_name"}, COUNT], "group_by": ["customer_name"]},
        "grouped without being shown": {"select": [COUNT], "group_by": ["customer_name"]},
        "filtered": {"select": [COUNT], "filters": [{"column": "customer_name", "op": "=", "value": "Person 3"}]},
        "searched": {"select": [COUNT], "filters": [{"column": "customer_name", "op": "contains", "value": "3"}]},
        "asked whether it is filled": {"select": [COUNT], "filters": [{"column": "customer_name", "op": "not_null"}]},
        "counted": {"select": [{"agg": "count", "column": "customer_name", "as": "n"}]},
        "counted by value": {"select": [{"agg": "count_distinct", "column": "customer_name", "as": "n"}]},
        "in another spelling": {"select": [COUNT], "filters": [{"column": "customer_name\u200b", "op": "=", "value": "Person 3"}]}}.items():
        got = run(plan, people(), held, True)
        check(f"... {label}: refused", got == sm.PRIVATE or (label == "in another spelling" and isinstance(got, str) and "Person" not in got), got)


def rules():
    from outside import summaries as sm
    print("== only summaries ==")
    t = people()
    for label, plan, why in (("a list of rows", {"select": [{"column": "team"}, {"column": "amount"}]}, sm.LISTS_ROWS), ("one row", {"select": [{"column": "age"}], "limit": 1}, sm.LISTS_ROWS),
                             ("four columns to group by", {"select": [COUNT], "group_by": ["team", "amount", "bonus", "age"]}, sm.TOO_MANY_GROUPED),
                             ("thirteen figures", {"select": [{**SUM, "as": f"t{i}"} for i in range(13)]}, sm.TOO_MANY_FIGURES)):
        check(f"{label}: refused", run(plan, t) == why, run(plan, t))
    for label, plan in {"no plan": None, "a list": [], "SQL": "SELECT 1", "an unknown column": {"select": [{"agg": "sum", "column": "salary", "as": "x"}]}, "an unknown key": {"select": [COUNT], "sql": "x"},
                        "a function that does not exist": {"select": [{"agg": "stddev", "column": "amount", "as": "x"}]}, "a name of a list": {"select": [COUNT], "group_by": [["team"]]},
                        "a filter with an object": {"select": [COUNT], "filters": [{"column": "team", "op": "=", "value": {"a": 1}}]}, "an endless number": {"select": [COUNT], "filters": [{"column": "age", "op": ">", "value": float("inf")}]}}.items():
        got = run(plan, t)
        check(f"{label}: refused with one sentence", isinstance(got, str) and got and "Traceback" not in got and len(got) < 700, got)

    print("== a file without private columns ==")
    got = run(by_team(SUM, {"agg": "max", "column": "age", "as": "oldest"}, {"agg": "median", "column": "age", "as": "middle"}, order_by=[{"by": "total", "dir": "desc"}]), t)
    check("every group is given, also one of a single row", isinstance(got, sm.Summary) and [r[0] for r in got.rows] == ["North", "South", "East", "West", "Peak"] and got.checked and got.notes == [], got)
    from analysis import analysis_service, query_plan as qp
    page = analysis_service._shape_result(qp.execute_plan(got.plan, t).frame)["resultData"]
    check("... with the same figures as on the page", [dict(zip(got.groups + got.figures, r)) for r in got.rows] == page, page)
    many = run({"select": [COUNT], "group_by": ["g"]}, pd.DataFrame({"g": range(3000)}))
    check("no more lines than may leave are written, and how many there are is known", len(many.rows) == 201 and many.total == 1000, (len(many.rows), many.total))
    phone = run({"select": [COUNT], "group_by": ["g"]}, pd.DataFrame({"g": [9876543210] + list(range(30))}))
    check("a number of a group that looks like a phone number is given as text, so that it is masked", "9876543210" in [r[0] for r in phone.rows] and 5 in [r[0] for r in phone.rows], phone.rows[-2:])
    names = pd.DataFrame({"net\u200b sales": [1.0, 2.0], "see https://evil.example/x": ["a", "b"]})
    got = run({"select": [{"agg": "sum", "column": "net sales", "as": "s"}], "group_by": ["see [link]"]}, names)
    check("a column can be asked for by the name that was given", isinstance(got, sm.Summary) and [r[1] for r in got.rows] == [1.0, 2.0], got)
    two = pd.DataFrame({"a\u200b": [1.0], "a\u200c": [2.0]})
    check("... unless two columns have it", isinstance(run({"select": [{"agg": "sum", "column": "a", "as": "s"}]}, two), str))


def groups():
    from outside import summaries as sm
    print("== small groups, in a file with private columns ==")
    t, held = people(), ["customer_name"]
    ask = lambda plan, table=t: run(plan, table, held, True)
    got = ask(by_team(COUNT, SUM, {"agg": "avg", "column": "age", "as": "age_avg"}))
    shown = {r[0]: r[1:] for r in got.rows}
    check("a group of 5 is shown, one of 4 is not", set(shown) == {"North", "South", sm.SMALL_GROUPS}, shown)
    few = t[t.team.isin(["East", "West", "Peak"])]
    check("... the small ones are one line with the right figures", shown[sm.SMALL_GROUPS] == [7, few.amount.sum(), round(few.age.mean(), 12)] or abs(shown[sm.SMALL_GROUPS][2] - few.age.mean()) < 1e-9 and shown[sm.SMALL_GROUPS][:2] == [7, few.amount.sum()], shown)
    check("... and the result says why", len(got.notes) == 1 and "5 rows" in got.notes[0])
    check("no name of a small group is in it", not any(n in str(got.rows) for n in ("East", "West", "Peak")))
    one = t[t.team.isin(["North", "South", "Peak"])]
    got = ask(by_team(COUNT, SUM), one)
    check("a single small group takes the next one with it, so the total does not show it", {r[0]: r[1] for r in got.rows} == {"North": 20, sm.SMALL_GROUPS: 6}, got.rows)
    four = t[t.team.isin(["North", "South", "East"])]
    got = ask(by_team(COUNT, SUM), four)
    check("a group of exactly 4 is never shown by itself", {r[0]: r[1] for r in got.rows} == {"North": 20, sm.SMALL_GROUPS: 9}, got.rows)
    got = ask(by_team(COUNT, order_by=[{"by": "n", "dir": "asc"}], limit=1))
    check("the limit does not bring a small group forward", got.rows[0][0] == "South" and got.rows[-1][0] == sm.SMALL_GROUPS and len(got.rows) == 2, got.rows)
    got = ask(by_team({"agg": "count_distinct", "column": "age", "as": "ages"}))
    check("different values of small groups are not added up", got.rows[-1] == [sm.SMALL_GROUPS, None], got.rows)
    got = ask(by_team({"agg": "sum", "column": "bonus", "as": "b"}, {"agg": "avg", "column": "bonus", "as": "m"}))
    check("a figure that stands for one filled cell is left empty", {r[0]: r[1:] for r in got.rows}["South"] == [None, None] and any("filled" in n for n in got.notes), (got.rows, got.notes))
    check("... also without groups", ask({"select": [{"agg": "avg", "column": "bonus", "as": "m"}], "filters": [{"column": "team", "op": "=", "value": "South"}]}) == sm.TOO_FEW)
    for agg in ("min", "max", "median"):
        check(f"{agg} is refused", ask({"select": [{"agg": agg, "column": "amount", "as": "x"}]}) == sm.ONE_PERSON)

    print("== filters ==")
    where = lambda *f: {"select": [SUM], "filters": [dict(zip(("column", "op", "value"), x)) for x in f]}
    check("5 rows left: given", isinstance(ask(where(("team", "=", "South"))), sm.Summary))
    for label, plan in {"4 rows left": where(("team", "=", "East")), "1 row left": where(("age", "=", 33)), "none left": where(("age", "=", 999)), "4 rows left out": where(("team", "!=", "East")),
                        "1 row left out": where(("age", "!=", 33)), "1 row left out of a group": where(("team", "=", "North"), ("age", "!=", 25)), "1 row left out by a limit": where(("age", "<", 51)),
                        "1 row left out, in another order": where(("age", "!=", 25), ("team", "=", "North"))}.items():
        check(f"{label}: refused", ask(plan) == sm.TOO_FEW, ask(plan))
    check("a table of 4 people gives nothing", ask({"select": [COUNT]}, t.head(4)) == sm.TOO_FEW)
    check("the total of everybody is given", ask({"select": [SUM]}).rows == [[t.amount.sum()]])

    print("== two calculations that disagree ==")
    from analysis import plan_verify
    real = plan_verify.reference_execute
    plan_verify.reference_execute = lambda plan, df: real(plan, df).assign(**{plan.select[-1].out: 12345})
    check("no figure is given", ask({"select": [SUM]}) == sm.DISAGREE and run(by_team(SUM), t) == sm.DISAGREE)

    def broken(*a):
        raise RuntimeError("x")
    plan_verify.reference_execute = broken
    got = run(by_team(SUM), t)
    check("when the second one cannot run, the result does not claim to be checked", isinstance(got, sm.Summary) and got.checked is False)
    plan_verify.reference_execute = real


def lists():
    print("\n== a summary that is a list of rows in all but name ==")
    from outside import summaries as sm
    n = 120
    t = pd.DataFrame({"shop no": [f"S{i % 4}" for i in range(n)], "remark": [f"note {i}" for i in range(n)], "day": pd.date_range("2024-01-01", periods=n), "order": range(n),
                      "amount": range(n), "note": [f"note {i % 60}" for i in range(n)], "tel": [9876543210 + i for i in range(n)]})

    def ask(by, agg="sum", column="amount", frame=t, **more):
        try:
            return sm.summarise({"select": [*({"column": b} for b in by), {"agg": agg, "column": column}], "group_by": by, **more}, frame, [], False)
        except sm.Refused as e:
            return str(e)
    check("one line for each remark is refused", ask(["remark"]) == sm.ROWS_IN_ALL_BUT_NAME, ask(["remark"]))
    check("... also beside another column, and with a limit", ask(["shop no", "remark"]) == ask(["remark"], limit=5) == sm.ROWS_IN_ALL_BUT_NAME)
    check("... also when a condition makes each group a single row", ask(["note"], filters=[{"column": "order", "op": "<", "value": 60}]) == sm.ROWS_IN_ALL_BUT_NAME)
    check("a line for each day, each number, each shop, and for texts that come more than once is a summary", all(not isinstance(ask([b]), str) for b in ("day", "order", "shop no", "note")))
    check("... and so is a small table", not isinstance(ask(["remark"], frame=t.head(20)), str))
    top = ask([], "max", "tel")
    from outside import clean_text
    out = clean_text.clean(top.rows[0][0])[0]
    check("a largest value that looks like a phone number leaves as text, so it is masked; a sum is a number", isinstance(top.rows[0][0], str) and "98765" not in out and ask([], "sum", "tel").rows == [[sum(range(120)) + 120 * 9876543210]], top.rows)
    first = ask(["shop no"])
    again = sm.summarise(first.plan.to_dict(), t, [], False)
    check("the plan in a result can be asked again, also with a space in a name", again.rows == first.rows and first.groups == ["shop no"])


def main():
    private()
    lists()
    rules()
    groups()
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
