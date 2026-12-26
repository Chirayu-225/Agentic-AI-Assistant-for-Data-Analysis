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
    many = run({"select": [COUNT], "group_by": ["g"]}, pd.DataFrame({"g": list(range(3000)) * 2}))
    check("no more lines than may leave are written, and how many there are is known", len(many.rows) == 201 and many.total == 3000, (len(many.rows), many.total))
    check("... and it is said that these are the first ones", many.notes == ["These are the first 1,000 of 3,000 rows."], many.notes)
    three = run({"select": [COUNT], "group_by": ["g"], "limit": 3}, pd.DataFrame({"g": list(range(30)) * 2}))
    check("... also for a limit of the program, whose number of rows is its own", three.total == 3 and three.notes == ["These are the first 3 of 30 rows."], (three.total, three.notes))
    print("== what is not in the data ==")
    named = lambda op, value: run({"select": [COUNT], "filters": [{"column": "team", "op": op, "value": value}]}, t)
    for op, value in (("=", "north"), ("=", "Nowhere"), ("in", ["North", "Nowhere"]), ("!=", "north"), ("contains", "xyz")):
        got = named(op, value)
        check(f"{op} {value}: it is said that no row has it, without the value", got.unknown and "No row has the text" in got.notes[0] and "orth" not in got.notes[0] and "owhere" not in got.notes[0], got.notes)
    check("... and that another spelling is there", "differs only in small and capital letters" in named("=", "north").notes[0] and "differs" not in named("=", "Nowhere").notes[0])
    check("a text that is there: nothing is said", named("=", "North").notes == [] and not named("=", "North").unknown)
    blank = run({"select": [COUNT], "filters": [{"column": "team", "op": "!=", "value": "North"}]}, t.assign(team=t.team.where(t.team != "Peak")))
    check("“is not” leaves out blanks, and says how many", blank.notes == ["1 row with nothing in “team” is not counted: a condition with “not” leaves out blanks."], blank.notes)
    odd = run({"select": [COUNT], "filters": [{"column": "see [link]", "op": "=", "value": "z"}]}, pd.DataFrame({"see https://evil.example/x": ["a", "b"]}))
    check("the name of a column is cleaned there too", "evil" not in " ".join(odd.notes) and odd.unknown, odd.notes)
    at = pd.DataFrame({"at": pd.to_datetime(["2024-03-30 10:00", "2024-03-31 18:00", "2024-04-01 00:00"]), "n": [1, 2, 4]})
    got = run({"select": [{"agg": "sum", "column": "n", "as": "s"}], "filters": [{"column": "at", "op": "between", "value": ["2024-03-01", "2024-03-31"]}]}, at)
    check("a range of dates has the whole of its last day", got.rows == [[3]] and got.checked, got.rows)
    phone = run({"select": [COUNT], "group_by": ["g"]}, pd.DataFrame({"g": [9876543210] + list(range(30))}))
    check("a number of a group that looks like a phone number is given as text, so that it is masked", "9876543210" in [r[0] for r in phone.rows] and 5 in [r[0] for r in phone.rows], phone.rows[-2:])
    names = pd.DataFrame({"net\u200b sales": [1.0, 2.0], "see https://evil.example/x": ["a", "b"]})
    got = run({"select": [{"agg": "sum", "column": "net sales", "as": "s"}], "group_by": ["see [link]"]}, names)
    check("a column can be asked for by the name that was given", isinstance(got, sm.Summary) and [r[1] for r in got.rows] == [1.0, 2.0], got)
    two = pd.DataFrame({"a\u200b": [1.0], "a\u200c": [2.0]})
    hidden = pd.DataFrame({"98765\u200b43210": [1.0], "ok": [1.0]})
    check("the name of a column in a refusal is cleaned like everywhere", "43210" not in str(run({"select": [{"agg": "sum", "column": "nope", "as": "s"}]}, hidden)), run({"select": [{"agg": "sum", "column": "nope", "as": "s"}]}, hidden))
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
    check("... the small ones are one line with the right figures", abs(shown[sm.SMALL_GROUPS][2] - few.age.mean()) < 1e-9 and shown[sm.SMALL_GROUPS][:2] == [7, few.amount.sum()], shown)
    check("... and the result says why", len(got.notes) == 1 and "5 rows" in got.notes[0])
    check("no name of a small group is in it", not any(n in str(got.rows) for n in ("East", "West", "Peak")))
    one = t[t.team.isin(["North", "South", "Peak"])]
    got = ask(by_team(COUNT, SUM), one)
    check("a single small group takes the next one with it, so the total does not show it", {r[0]: r[1] for r in got.rows} == {"North": 20, sm.SMALL_GROUPS: 6}, got.rows)
    four = t[t.team.isin(["North", "South", "East"])]
    got = ask(by_team(COUNT, SUM), four)
    check("a group of exactly 4 is never shown by itself", {r[0]: r[1] for r in got.rows} == {"North": 20, sm.SMALL_GROUPS: 9}, got.rows)
    got = ask(by_team(COUNT, order_by=[{"by": "n", "dir": "asc"}], limit=1))
    check("the limit does not bring a small group forward", got.rows == [["South", 5]], got.rows)
    got = ask(by_team({"agg": "count_distinct", "column": "age", "as": "ages"}))
    check("different values of small groups are counted over all of them, not added up", {r[0]: r[1] for r in got.rows}[sm.SMALL_GROUPS] == few.age.nunique(), got.rows)
    got = ask(by_team({"agg": "sum", "column": "bonus", "as": "b"}, {"agg": "avg", "column": "bonus", "as": "m"}))
    check("a figure that would stand for one filled cell in a group is refused, so the total less the others does not show it", isinstance(got, str) and got.startswith((sm.BY_THESE, sm.BY_NONE)), got)
    check("... also without groups", str(ask({"select": [{"agg": "avg", "column": "bonus", "as": "m"}], "filters": [{"column": "team", "op": "=", "value": "South"}]})).startswith((sm.BY_THESE, sm.BY_NONE)))
    for agg in ("min", "max", "median"):
        check(f"{agg} is refused", ask({"select": [{"agg": agg, "column": "amount", "as": "x"}]}) == sm.ONE_PERSON)

    print("== filters ==")
    where = lambda *f: {"select": [SUM], "filters": [dict(zip(("column", "op", "value"), x)) for x in f]}
    check("5 rows left: given", isinstance(ask(where(("team", "=", "South"))), sm.Summary))
    for label, plan in {"4 rows left": where(("team", "=", "East")), "1 row left": where(("age", "=", 33)), "none left": where(("age", "=", 999)), "4 rows left out": where(("team", "!=", "East")),
                        "1 row left out": where(("age", "!=", 33)), "1 row left out of a group": where(("team", "=", "North"), ("age", "!=", 25)), "1 row left out by a limit": where(("age", "<", 51)),
                        "1 row left out, in another order": where(("age", "!=", 25), ("team", "=", "North"))}.items():
        check(f"{label}: refused", str(ask(plan)).startswith((sm.BY_THESE, sm.SMALL_VALUE)), ask(plan))
    check("a value with few rows is refused in the words of one that is not there", ask(where(("team", "=", "East"))) == ask(where(("team", "=", "Nowhere"))) == ask(where(("team", "contains", "a"))) == sm.SMALL_VALUE)
    check("the refusal names the columns that can be used", ask(where(("age", "<", 47))) == sm.BY_THESE + "team.", ask(where(("age", "<", 47))))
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
    check("a line for each day, each shop, and for texts that come more than once is a summary", all(not isinstance(ask([b]), str) for b in ("day", "shop no", "note")))
    check("a line for each order number is refused", ask(["order"]) == sm.ROWS_IN_ALL_BUT_NAME)
    check("... and for each moment", ask(["day"], frame=t.assign(day=t.day + pd.Timedelta("1h"))) == sm.ROWS_IN_ALL_BUT_NAME)
    check("a list in small parts is refused", ask(["remark"], filters=[{"column": "order", "op": "between", "value": [1, 20]}]) == ask(["order", "remark"], filters=[{"column": "order", "op": "=", "value": 17}]) == sm.ROWS_IN_ALL_BUT_NAME)
    one = ask(["shop no"], "avg", "tel", filters=[{"column": "order", "op": "=", "value": 17}])
    check("the sum of one row is the value of a cell, so it is masked like one", isinstance(one.rows[0][1], str), one.rows)
    check("... and so is a small table", not isinstance(ask(["remark"], frame=t.head(20)), str))
    top = ask([], "max", "tel")
    from security import clean_text
    out = clean_text.clean(top.rows[0][0])[0]
    check("a largest value that looks like a phone number leaves as text, so it is masked; a sum is a number", isinstance(top.rows[0][0], str) and "98765" not in out and ask([], "sum", "tel").rows == [[sum(range(120)) + 120 * 9876543210]], top.rows)
    first = ask(["shop no"])
    again = sm.summarise(first.plan.to_dict(), t, [], False)
    check("the plan in a result can be asked again, also with a space in a name", again.rows == first.rows and first.groups == ["shop no"])


def nobody_alone():
    """Every calculation that is allowed, on many made-up tables. The amounts are powers of two, so a sum says exactly which rows are in it."""
    print("\n== no combination of calculations shows fewer than 5 rows ==")
    from outside import summaries as sm
    rng = np.random.default_rng(7)
    asked, worst, alone = 0, 10**9, 0
    for case in range(12):
        n = int(rng.integers(20, 48))
        t = pd.DataFrame({"team": rng.choice(["East", "West", "North", "Peak"], n, p=[.45, .35, .15, .05]), "sex": rng.choice(["F", "M"], n, p=[.85, .15]), "age": rng.integers(20, 60, n),
                          "full": rng.random(n) < .5, "amount": [float(2 ** i) for i in range(n)], "customer_name": "x"})
        if case % 3 == 0:
            t.loc[rng.random(n) < .3, "amount"] = None
        if case % 2:
            t.loc[t.team == "West", "sex"] = "F"            # only one team has men: the total of the men less nobody is theirs
        conditions = [("team", op, v) for op in ("=", "!=") for v in ("East", "West", "North", "Peak", "Nowhere")] + [("sex", "=", "M"), ("sex", "!=", "M"), ("full", "=", True)]
        conditions += [("age", op, int(v)) for op in ("<", ">", "=", "!=") for v in t.age[:2]] + [("team", "in", ["East", "Peak"]), ("team", "contains", "ea")]
        chosen = [()] + [(c,) for c in conditions] + [(c, conditions[int(rng.integers(len(conditions)))]) for c in conditions] + [(c, c) for c in conditions]
        sets = set()
        for by in ([], ["team"], ["sex"], ["team", "sex"], ["full"]):
            for some in chosen:
                try:
                    got = sm.summarise({"select": [{"agg": "sum", "column": "amount", "as": "s"}], "group_by": by, "filters": [dict(zip(("column", "op", "value"), c)) for c in some]}, t, ["customer_name"], True)
                except sm.Refused:
                    continue
                asked += 1
                sets |= {int(r[-1]) for r in got.rows if r[-1]}
        rows = np.array([[s >> i & 1 for i in range(n)] for s in sets], dtype=float)
        if len(rows):
            worst = min(worst, int(rows.sum(axis=1).min()))
            base = np.linalg.svd(rows)[2][:np.linalg.matrix_rank(rows)]          # everything that can be made by adding and taking away
            alone += sum(np.linalg.norm(e - base.T @ (base @ e)) < 1e-6 for e in np.eye(n))
            alone += sum(0 < np.abs(a - b).sum() < 5 for a in rows for b in rows)
    check(f"{asked} calculations on 12 tables: none is about fewer than 5 rows, and no sum or difference of them is one person", asked > 150 and worst >= 5 and alone == 0, (asked, worst, alone))
    t = pd.DataFrame({"team": ["East"] * 13 + ["West"] * 12, "sex": ["F"] * 12 + ["M"] + ["F"] * 6 + ["M"] * 6, "age": range(25), "salary": range(1000, 1025), "customer_name": "x"})
    ask = lambda **more: run({"select": [{"agg": "sum", "column": "salary", "as": "s"}], **more}, t, ["customer_name"], True)
    age = lambda *f: [{"column": "age", "op": op, "value": v} for op, v in f]
    tried = {"by two columns": ask(group_by=["team", "sex"]), "without one, said twice": ask(filters=age(("!=", 12), ("!=", 12))), "below": ask(filters=age(("<", 12))), "above": ask(filters=age((">", 12))),
             "in a range": ask(filters=age(("between", [5, 12])))}
    check("the ways of the reviewer are refused", all(isinstance(x, str) for x in tried.values()), tried)
    given = [b for b in ("team", "sex") if not isinstance(ask(group_by=[b]), str)]
    check("... and one of the two columns can be used", len(given) == 1, given)


def main():
    private()
    lists()
    rules()
    groups()
    nobody_alone()
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
