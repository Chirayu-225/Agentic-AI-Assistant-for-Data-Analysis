"""
test_clean_look.py - do the look-alikes (evaluation/clean_look.py) and the 40 questions (evaluation/clean_answers.py) measure what they claim?
Checked with hand-made results whose scores are known: one that does everything right, one that does nothing, one that asks about everything,
one that spoils values. Also: the files are the committed ones, and the frozen split stays behind its guard.
Run: python -m tests.evaluation.test_clean_look
"""
import collections
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile

import pandas as pd

from evaluation import clean_answers as ca
from evaluation import clean_look as cl
from evaluation import clean_score as cs

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


print("PART 1: the files")
dev, frozen = cl.cases("dev"), cl.cases("frozen")
check("every kind has its defect and its correct look-alike, equally often", all(sum(c.name == k and c.kind == w for c in dev) == cl.SEEDS for k in cl.KINDS for w in ("defect", "look_alike")))
check("the files and their truth are the committed ones", cl.verify() == [])
check("the two splits share no file and no column of the ordinary table that they could be tuned on", not {c.data for c in dev} & {c.data for c in frozen} and cl.SPLIT["dev"]["amount"] != cl.SPLIT["frozen"]["amount"])
check("a file is a pure function of kind, split and seed", cl.build("dev", "units", 3, True).data == cl.build("dev", "units", 3, True).data != cl.build("dev", "units", 4, True).data)
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "m.json")
    kept = json.load(open(cl.MANIFEST, encoding="utf-8"))
    kept["frozen"]["sha256"] = "0" * 64
    json.dump(kept, open(path, "w", encoding="utf-8"))
    check("a changed file is noticed, in its split", cl.verify(path) == ["frozen"])
of = {(c.name, c.kind): c for c in dev}
one = of["hundred_times", "defect"]
row, column = one.at[0]
line = one.data.decode().splitlines()[row + 1].split(",")
check("... 100 times too large", abs(float(line[list(one.truth).index(column)]) - 100 * float(one.truth[column][row])) < 0.01)

print("PART 2: hand-made results with known scores")


def table(case, change=lambda i, c, v: v, asks=()):
    names, seen = [], collections.Counter()
    for c in case.truth:
        k = cl.key(c)
        seen[k] += 1
        names.append(k if seen[k] == 1 else f"{k}_{seen[k]}")
    n = len(next(iter(case.truth.values())))
    return cl.Result({k: {i: change(i, c, case.truth[c][i]) for i in range(n) if i not in case.gone} for k, c in zip(names, case.truth)}, list(asks))


r = cl.score(dev, table)["sum"]
half = len(dev) // 2
check("the truth itself: every defect right, no look-alike touched", (r["defects"], r["right"], r["silent"], r["wrong"], r["asked"], r["false_questions"], r["changed"], r["crashed"]) == (half, half, 0, 0, 0, 0, 0, 0), r)
r = cl.score(dev, lambda c: table(c, asks=[("any", "", ())]))
free = (len(cl.KINDS) - len(cl.MAY_ASK)) * cl.SEEDS
check("a question about whole rows everywhere: every look-alike counts as a false question", r["sum"]["false_questions"] == r["sum"]["look_alikes"] == free, r["sum"])
check("... and the upper bound is 100%", r["sum"]["false_questions_upper"] == 1.0)
bad = lambda i, c, v: "77777"
r = cl.score(dev, lambda c: table(c, bad))["sum"]
check("every value spoiled: no look-alike is untouched", r["changed"] == half, r)
# deleting a total row and reading two equal-named columns cannot be spoiled by a value: only where the row is gone it stays right
check("... and a spoiled defect is wrong, never right", r["wrong"] + r["right"] == half and r["right"] == sum(bool(c.gone) for c in dev if c.kind == "defect"), r)


def shown(case, asks=()):
    """The file as it is."""
    import csv
    rows = list(csv.reader(io.StringIO(case.data.decode()), delimiter=";" if b";" in case.data.split(b"\n")[0] else ","))
    at = {c: j for j, c in enumerate(case.truth)}
    result = table(case, lambda i, c, v: rows[i + 1][at[c]], asks)
    for i in case.gone:
        for k, c in zip(result.cells, case.truth):
            result.cells[k][i] = rows[i + 1][at[c]]
    return result


same_already = {"two_sheets", "plain_codes", "same_names", "currencies"}      # nothing in the cells is wrong there: a reader has to spoil them first
left = [c for c in dev if c.kind == "defect" and c.name not in same_already]
odd = [(c.name, cl.judge(c, shown(c))) for c in left if cl.judge(c, shown(c))[0] != "silent"]
check("left as it is, and nothing said: every defect is silent", len(left) == 16 * cl.SEEDS and not odd, odd[:3])
check("a currency that is taken away is a wrong value", cl.judge(of["currencies", "defect"], table(of["currencies", "defect"], lambda i, c, v: v.split(" ")[-1] if c == "fee" else v))[0] == "wrong")
case = of["units", "defect"]
col = cl.key(case.at[0][1])
check("a question on the column makes it 'asked'", cl.judge(case, shown(case, [("unit", col, ())]))[0] == "asked")
check("a question on another column does not", cl.judge(case, shown(case, [("unit", "price", ())]))[0] == "silent")
check("a question on other rows does not", cl.judge(case, shown(case, [("unit", col, (0,))]))[0] == "silent")
check("... on the rows of the defect it does", cl.judge(case, shown(case, [("unit", col, (case.at[0][0],))]))[0] == "asked")
first = case.at[0]
check("one cell of the defect with a wrong value is 'wrong', whatever is asked", cl.judge(case, table(case, lambda i, c, v: "1" if (i, c) == first else v, [("unit", col, ())]))[0] == "wrong")
check("one cell left out is not 'right'", cl.judge(case, table(case, lambda i, c, v: "" if (i, c) == first else v))[0] == "silent")
ok = of["units", "look_alike"]
check("one changed cell of a look-alike is damage", cl.judge(ok, table(ok, lambda i, c, v: "5000000" if (i, c) == ok.at[0] else v))[0] == "changed")
check("numbers compare by value, codes by their text", cl.same("12", "12.0") and not cl.same("12", "012") and not cl.same("012", "12") and cl.same("2025-01-02 00:00:00", "2025-01-02"))


def crash(case):
    raise ValueError("no")


r = cl.score(dev[:4], crash)
check("a crash counts as neither right nor untouched", r["sum"]["crashed"] == 4 and r["sum"]["right"] == 0 and "crashed" in cl.render(r, "x"))
check("0 false questions of all look-alikes proves the goal of 2% with 95% certainty", cs.wilson(0, free)[1] <= 0.02, cs.wilson(0, free))

print("PART 3: the 40 questions")
check("there are 40", sum(map(len, ca.PLANS.values())) == 40)
small = [c for c in ca.cases("dev") if len(c[3]) <= 300]
check("three kinds of table are among the small ones", {c[1] for c in small} == set(ca.PLANS))
ca.VARIANTS.update(truth=lambda data, truth: (truth, ()), half=lambda data, truth: (truth.iloc[: len(truth) // 2].reset_index(drop=True), ()), none=lambda data, truth: crash(None))
r = ca.score("dev", ["truth", "half", "none"], small)
n = sum(len(ca.PLANS[c[1]]) for c in small)
check("the clean table answers everything right", r["truth"]["right"] == r["truth"]["asked"] == n and r["truth"]["silent_share"] == 0, r["truth"])
check("half of the rows, and nothing said: wrong answers without a notice", r["half"]["silent"] > n / 2 and r["half"]["noticed"] == 0 and r["half"]["right"] + r["half"]["silent"] + r["half"]["refused"] == n, r["half"])
check("a file that cannot be read answers nothing, and that is counted", r["none"]["crashed"] == n and r["none"]["wrong_share"] is None)
from data_cleaning import findings
ask = findings.Finding("date_order@1", findings.FOUND, "order_date", 3, "x", True)
check("a point on a column that is used gives a notice, on another column none", ca.noticed([ask], {"order_date"}) and not ca.noticed([ask], {"amount"}))
check("... on whole rows always, and a check that could not run too", ca.noticed([ask._replace(column="")], {"amount"}) and ca.noticed([findings.Finding("units@1", findings.FAILED)], {"amount"}))
check("... and nothing that waits for nobody", not ca.noticed([ask._replace(waits=False)], {"order_date"}))
check("equal answers: any order of rows, numbers by value, not more or fewer rows", ca.equal([("a", 1), ("b", 2.0)], [("b", 2), ("a", 1.0)]) and not ca.equal([("a", 1)], [("a", 1), ("b", 2)]) and not ca.equal([("a", 1)], [("a", 1.01)]))
check("a missing group is not the word nan", ca.equal([(float("nan"), 1)], [(None, 1)]))
plan = ca.PLANS["orders"][10][1]
check("the columns a question uses: what it adds up and what it filters by", ca.used(plan) == {"amount", "order_date"})
for name in ("truth", "half", "none"):
    ca.VARIANTS.pop(name)

print("PART 4: the frozen split")
calls = []
real = cs.more
cs.more = lambda adapter, split: calls.append((adapter, split)) or ("look and answers", {"look_alikes": {"right": 1}})
try:
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "runs.jsonl")
        now = dt.datetime(2026, 1, 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cs.main(["--adapter", "app", "--frozen", "--profile", "mini"], git=lambda: ("a" * 40, 3), log_path=log, now=now, manifest_check=lambda: True)
        check("uncommitted changes: refused, and nothing of the look-alikes runs", code == 2 and not calls and not os.path.exists(log))
        with contextlib.redirect_stdout(out):
            code = cs.main(["--adapter", "app", "--frozen", "--profile", "mini"], git=lambda: ("a" * 40, 0), log_path=log, now=now, manifest_check=lambda: True)
        check("a frozen run of the app scores both, once, and logs the sums", code == 0 and calls == [("app", "frozen")] and cs.read_log(log)[0]["look_alikes"] == {"right": 1}, calls)
    cs.more, before = real, cl.verify
    committed = io.StringIO()
    made = cs.cb.build("mini", splits=("frozen",))
    with tempfile.TemporaryDirectory() as d:                # the guard itself, with files of the bench that fit
        kept, cs.cb.DEFAULT_MANIFEST = cs.cb.DEFAULT_MANIFEST, os.path.join(d, "manifest.json")
        with open(cs.cb.DEFAULT_MANIFEST, "w", encoding="utf-8") as f:
            json.dump(made, f)
        try:
            cl.verify = lambda *a: ["frozen"]
            with contextlib.redirect_stdout(committed):
                code = cs.main(["--adapter", "app", "--frozen", "--profile", "mini"], git=lambda: ("a" * 40, 0), log_path=os.path.join(d, "runs.jsonl"), now=now)
        finally:
            cl.verify, cs.cb.DEFAULT_MANIFEST = before, kept
        check("changed look-alikes: a frozen run is refused, and nothing is logged", code == 2 and "MANIFEST" in committed.getvalue() and not os.path.exists(os.path.join(d, "runs.jsonl")), committed.getvalue())
finally:
    cs.more = real
way, ca_score = cl.WAYS["app"], ca.score
cl.WAYS["app"], ca.score = (lambda *a, **k: 1 / 0), lambda *a, **k: {}
real_render, ca.render = ca.render, lambda *a, **k: ""
try:
    printed = {split: cs.more("app", split)[0] for split in ("dev", "frozen")}
finally:
    cl.WAYS["app"], ca.score, ca.render = way, ca_score, real_render
named = {split: text.count("ZeroDivisionError") for split, text in printed.items()}
check("single cases that crashed are printed for the dev split and never for the frozen one", named["dev"] > 0 and named["frozen"] == 0 and "cases crashed" in printed["frozen"], named)
out = io.StringIO()
with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
    try:
        cl.main(["--split", "frozen"])
        refused = False
    except SystemExit:
        refused = True
check("the look-alikes alone have no way to the frozen split", refused and "frozen" not in cl.WAYS)

print("\nALL PASSED" if not FAIL else f"\n{len(FAIL)} FAILED: {FAIL}")
sys.exit(1 if FAIL else 0)
