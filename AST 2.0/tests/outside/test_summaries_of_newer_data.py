"""
test_summaries_of_newer_data.py - calculations an AI program outside of the app asks for on the files of a regular table with people.

  * on made-up tables, every calculation on every file: no sum or difference of the answers is about fewer than 5 people
  * a file that differs in 1 to 4 rows from an earlier one gives nothing for that figure; the order of rows and the form of numbers do not count

Run from the "AST 2.0" folder:   python -m tests.outside.test_summaries_of_newer_data
"""
import numpy as np
import pandas as pd

from tests.outside.test_summaries import COUNT, FAIL, check, run


def regular_table():
    """The same for the files of a regular table: people come, go and get another salary, and every file is asked everything."""
    print("\n== no combination of calculations on the files of a regular table shows fewer than 5 rows ==")
    from outside import summaries as sm
    rng = np.random.default_rng(11)
    asked, later, worst, alone = 0, 0, 10**9, 0
    for case in range(8):
        sm._known.clear()
        n = int(rng.integers(24, 30))
        number = iter(range(n, 52))
        one = lambda i: {"team": rng.choice(["East", "West", "North"], p=[.5, .42, .08]), "sex": rng.choice(["F", "M"], p=[.6, .4]), "amount": i, "customer_name": "x"}
        files = [pd.DataFrame([one(i) for i in range(n)])]
        for step in range(3):
            now = files[-1].copy()
            how = (2, 4, 0, 2, 1, 4, 2, 3)[(case * 3 + step) % 8]
            if how in (0, 3):                                               # one or two come
                now = pd.concat([now, pd.DataFrame([one(next(number)) for _ in range(1 + how // 3)])], ignore_index=True)
            if how == 1:                                                    # somebody gets another salary
                now.loc[int(rng.integers(len(now))), "amount"] = next(number)
            if how == 2:                                                    # six come, into one team
                now = pd.concat([now, pd.DataFrame([{**one(next(number)), "team": "East"} for _ in range(6)])], ignore_index=True)
            if how == 3:                                                    # ... and one goes
                now = now.drop(index=int(rng.integers(n))).reset_index(drop=True)
            files.append(now.sample(frac=1, random_state=case).reset_index(drop=True) if how == 4 else now)
        sets = set()
        ready = [f.assign(amount=[float(2 ** int(a)) for a in f.amount]) for f in files]
        earlier = [((case, i), lambda f=f: f) for i, f in enumerate(ready)]
        for i, f in enumerate(ready):
            for by in ([], ["team"], ["sex"], ["team", "sex"]):
                for some in ([], [("team", "=", "East")], [("team", "!=", "East")], [("team", "!=", "North")], [("sex", "=", "M")], [("team", "=", "West"), ("sex", "=", "F")]):
                    plan = {"select": [{"agg": "sum", "column": "amount", "as": "s"}], "group_by": by, "filters": [dict(zip(("column", "op", "value"), c)) for c in some]}
                    try:
                        got = sm.summarise(plan, f, ["customer_name"], True, earlier[:i])
                    except sm.Refused:
                        continue
                    asked, later = asked + 1, later + (i > 0)
                    sets |= {int(r[-1]) for r in got.rows if r[-1]}
        rows = np.array([[s >> i & 1 for i in range(52)] for s in sets], dtype=float)
        if len(rows):
            worst = min(worst, int(rows.sum(axis=1).min()))
            base = np.linalg.svd(rows)[2][:np.linalg.matrix_rank(rows)]
            alone += sum(np.linalg.norm(e - base.T @ (base @ e)) < 1e-6 for e in np.eye(52))
            alone += sum(0 < np.abs(a - b).sum() < 5 for a in rows for b in rows)
    check(f"{asked} calculations, {later} of them on later files: none is about fewer than 5 rows, and no sum or difference of them is about one person", asked > 60 and later > 15 and worst >= 5 and alone == 0, (asked, later, worst, alone))

    first = pd.DataFrame({"team": ["East"] * 12 + ["West"] * 10, "sex": ["F", "M"] * 11, "salary": [1000.0 + i * i for i in range(22)], "customer_name": "x"})
    paid = {"select": [{"agg": "sum", "column": "salary", "as": "s"}]}
    seen = [("a", lambda: first)]

    def ask(plan, table, before=seen):
        sm._known.clear()
        return run(plan, table, ["customer_name"], True) if before is None else run_after(plan, table, before)

    def run_after(plan, table, before):
        try:
            return sm.summarise(plan, table, ["customer_name"], True, before)
        except sm.Refused as e:
            return str(e)
    more = lambda k, **what: pd.concat([first, pd.DataFrame([{"team": "East", "sex": "F", "salary": 5000.0 + i, "customer_name": "x", **what} for i in range(k)])], ignore_index=True)
    check("one person more than in the file before: nothing is given, neither the sum nor the number", ask(paid, more(1)) == ask({"select": [COUNT]}, more(1)) == sm.CHANGED_LITTLE and not isinstance(ask(paid, more(1), None), str))
    check("four more: refused, five more: given", ask(paid, more(4)) == sm.CHANGED_LITTLE and isinstance(ask(paid, more(5)), sm.Summary))
    raised = first.assign(salary=first.salary.where(first.index != 3, 9999.0))
    check("one salary changed: its sum is refused, the number of rows is given", ask(paid, raised) == sm.CHANGED_LITTLE and isinstance(ask({"select": [COUNT]}, raised), sm.Summary))
    check("the same rows in another order and as whole numbers are the same", isinstance(ask({**paid, "group_by": ["team"], "select": [{"column": "team"}, *paid["select"]]}, first.sample(frac=1, random_state=1).assign(salary=lambda t: t.salary.astype("int64"))), sm.Summary))
    apart = pd.concat([more(5), pd.DataFrame([{"team": "West", "sex": "M", "salary": 1.0, "customer_name": "x"}])], ignore_index=True)
    check("five more in one team and one in the other: the whole, but not by team", isinstance(ask(paid, apart), sm.Summary) and str(ask({**paid, "filters": [{"column": "team", "op": "=", "value": "West"}]}, apart)).startswith((sm.BY_THESE, sm.BY_NONE)))
    check("a column that the file before did not have cannot be used", str(ask({**paid, "group_by": ["floor"]}, more(5).assign(floor=["1", "2", "3"] * 9))).startswith((sm.BY_THESE, sm.BY_NONE)))
    between = [("a", lambda: first), ("b", lambda: more(1))]
    check("every earlier file counts, not only the last one", ask(paid, pd.concat([more(1), more(5).tail(5)], ignore_index=True), between) != sm.CHANGED_LITTLE and ask(paid, first.iloc[1:], [("x", lambda: first), ("y", lambda: more(8))]) == sm.CHANGED_LITTLE)


def main():
    regular_table()
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
