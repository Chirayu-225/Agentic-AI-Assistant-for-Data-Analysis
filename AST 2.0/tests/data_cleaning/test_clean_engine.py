"""
test_clean_engine.py - the closed list of operations, the code that applies it, and the second computation (step 4 of docs/design/cleaning-engine.md).

  * every operation gives the table that is written down here by hand, and the check agrees
  * for every operation, one cell too many, too few or wrong is stopped, and so is one row, a wrong effect, and a list that is not the one that was shown
  * the check shares nothing with the code it checks, and both read the same numbers and dates out of 60,000 made-up texts
  * the same file and the same list give the same table, whatever order the list is in; a step taken off gives the table from before
  * the raw bytes never change, every line of the file is counted once, and no value is lost without its text beside it
  * what is certain is done, what has two readings waits, and an answer is all it takes

No database, no AI. Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_clean_engine
"""
import ast
import hashlib
import io
import itertools
import os
import random

import numpy as np
import pandas as pd

from data_cleaning import clean_apply, clean_check, clean_engine, clean_ops, clean_versions, findings, text_table
from data_cleaning.clean_ops import ROW, Effect, Op

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def raises(kind, f):
    try:
        f()
    except kind:
        return True
    return False


def values(result):
    return {n: [clean_ops.cell_text(v) for v in clean_check._plain(c)] for n, c in result.columns.items()}


FILE = b"""id,name,amount,sold,paid,mass,code,qty,price,total,note
1, Ann ,"1,200",03/04/2026,yes,2 kg,7,2,10,20,a
2,Bob,N/A,25/04/2026,no,500 g,12,3,5,15,
3,bob,300-,26/04/2026,yes,3,123,4,2.5,,c
3,bob,300-,26/04/2026,yes,3,123,4,2.5,,c
4,Eve,x9,27/04/2026,no,1 kg,9,100,30,3000,d
"""
NUMBER = lambda c: Op("parse_number", (c,), {"decimal": "."})
# (the operation, what has to be there before it, what the columns are afterwards, the raw rows that are left)
BY_HAND = {
    "trim": (Op("trim", ("name",)), [], {"name": ["Ann", "Bob", "bob", "bob", "Eve"]}, None),
    "set_blank": (Op("set_blank", ("amount",), {"tokens": ["N/A"]}), [], {"amount": ["1,200", "", "300-", "300-", "x9"]}, None),
    "parse_number": (NUMBER("amount"), [], {"amount": ["1200", "", "-300", "-300", ""], "amount_original": ["", "N/A", "", "", "x9"]}, None),
    "parse_date": (Op("parse_date", ("sold",), {"order": "day"}), [], {"sold": ["2026-04-03", "2026-04-25", "2026-04-26", "2026-04-26", "2026-04-27"]}, None),
    "parse_bool": (Op("parse_bool", ("paid",), {"yes": ["yes"], "no": ["no"]}), [], {"paid": ["true", "false", "true", "true", "false"]}, None),
    "convert_unit": (Op("convert_unit", ("mass",), {"to": "kg", "units": ["g", "kg"]}), [], {"mass": ["2", "0.5", "3", "3", "1"]}, None),
    "pad_left": (Op("pad_left", ("code",), {"width": 4}), [], {"code": ["0007", "0012", "0123", "0123", "0009"]}, None),
    "map_values": (Op("map_values", ("name",), {"mapping": {"bob": "Bob"}}), [], {"name": [" Ann ", "Bob", "Bob", "Bob", "Eve"]}, None),
    "scale": (Op("scale", ("qty",), {"factor": "0.01", "where": [{"column": "qty", "op": ">", "value": 50}]}), [NUMBER("qty")], {"qty": ["2", "3", "4", "4", "1"]}, None),
    "swap_columns": (Op("swap_columns", ("qty", "price"), {"where": [{"column": ROW, "op": "in", "value": [4]}]}), [NUMBER("qty"), NUMBER("price")],
                     {"qty": ["2", "3", "4", "4", "30"], "price": ["10", "5", "2.5", "2.5", "100"]}, None),
    "blank_cells": (Op("blank_cells", ("qty",), {"where": [{"column": ROW, "op": "in", "value": [0, 4]}]}), [NUMBER("qty")], {"qty": ["", "3", "4", "4", ""]}, None),
    "set_aside_rows": (Op("set_aside_rows", (), {"where": [{"column": "note", "op": "blank"}], "reason": "not_data"}), [], {"id": ["1", "3", "3", "4"]}, [0, 2, 3, 4]),
    "drop_copies": (Op("drop_copies"), [], {"id": ["1", "2", "3", "4"]}, [0, 1, 2, 4]),
    "fill": (Op("fill", ("total",), {"rule": {"kind": "product", "from": ["qty", "price"]}}), [NUMBER("qty"), NUMBER("price"), NUMBER("total")], {"total": ["20", "15", "10", "10", "3000"]}, None),
    "keep_text": (Op("keep_text", ("code",)), [], {"code": ["7", "12", "123", "123", "9"]}, None),
    "flag": (Op("flag", (), {"where": [{"column": "note", "op": "blank"}], "reason": "look here"}), [], {"note": ["a", "", "c", "c", "d"]}, None),
}
MONEY = b"id,amount\n1,$5\n2,EUR 7\n3,9\n4,-$2.50\n5,maybe\n"


def spoiled(result, name, row, value):
    columns = dict(result.columns)
    new = columns[name].values.copy()
    new[row] = value
    columns[name] = columns[name]._replace(values=new)
    return result._replace(columns=columns)


def other(column, row):
    """A value of the same kind that is not the one that is there."""
    v = column.values[row]
    if column.kind == "number":
        return 77777.0
    if column.kind == "date":
        return np.datetime64("1999-01-01", "us")
    return (not v if isinstance(v, bool) else True) if column.kind == "yes_no" else "something else"


def the_operations():
    print("\n== every operation, by hand ==")
    table = text_table.read(FILE, "t.csv")
    raw = clean_apply.run(table, [])
    base = values(raw)
    names = set(clean_ops.OPERATIONS) - {"use_layout", "name_columns", "split_currency"}
    check("each operation of the closed list is tried", set(BY_HAND) == names, set(BY_HAND) ^ names)
    for name, (op, first, want, rows) in BY_HAND.items():
        ops = [*first, op]
        done = clean_apply.run(table, ops)
        got = values(done)
        verdict = clean_check.check(FILE, table, ops, done)
        check(f"{name}: the values are those written down", all(got[c] == v for c, v in want.items()), {c: got[c] for c in want})
        check(f"{name}: the rows too", done.rows.tolist() == (rows or [0, 1, 2, 3, 4]), done.rows.tolist())
        touched = set(want) | set(op.columns) | {c for o in first for c in (*o.columns, *(x for x in got if x.startswith(o.columns[0] + "_original")))}
        if rows is None:
            check(f"{name}: nothing else changed", all(got[c] == base[c] for c in base if c not in touched))
        check(f"{name}: the second computation agrees", verdict.ok, verdict)
        # what a wrong application would leave behind
        column = next(iter(want))
        before = clean_apply.run(table, first)
        changed = [i for i in range(len(done.rows)) if rows is None and got[column][i] != values(before)[column][i]]
        if changed:
            check(f"{name}: one cell wrong is stopped", clean_check.check(FILE, table, ops, spoiled(done, column, changed[0], other(done.columns[column], changed[0]))).status == "differs")
            left = other(done.columns[column], changed[-1]) if done.columns[column].kind != before.columns[column].kind else before.columns[column].values[changed[-1]]
            check(f"{name}: one cell too few is stopped", clean_check.check(FILE, table, ops, spoiled(done, column, changed[-1], left)).status == "differs")
        spare = next(c for c in ("note", "id") if c not in touched)
        check(f"{name}: one cell too many is stopped", clean_check.check(FILE, table, ops, spoiled(done, spare, 0, "zz")).status == "differs")
        short = done._replace(columns={n: c._replace(values=c.values[1:]) for n, c in done.columns.items()}, rows=done.rows[1:])
        check(f"{name}: one row too few is stopped", clean_check.check(FILE, table, ops, short).status == "differs")
        twice = done._replace(columns={n: c._replace(values=np.concatenate([c.values, c.values[-1:]])) for n, c in done.columns.items()}, rows=np.append(done.rows, done.rows[-1]))
        check(f"{name}: one row too many is stopped", clean_check.check(FILE, table, ops, twice).status == "differs")
        if done.aside:
            r, why = done.aside[0]
            kept = np.sort(np.append(done.rows[1:], r))
            check(f"{name}: a row set aside in place of another is stopped", clean_check.check(FILE, table, ops, done._replace(rows=kept, aside=[(int(done.rows[0]), why), *done.aside[1:]])).status == "differs")
            check(f"{name}: another reason than the real one is stopped", clean_check.check(FILE, table, ops, done._replace(aside=[(r, "other"), *done.aside[1:]])).status == "differs")
        effect = done.effects[op.id]
        for field, value in (("changed", effect.changed + 1), ("changed", effect.changed - 1), ("aside", effect.aside + 1), ("unread", effect.unread + 1), ("cells", "0" * 64), ("sum_after", "1")):
            odd = Effect(**{**effect.to_dict(), field: value})
            check(f"{name}: an effect with another `{field}` ({value if isinstance(value, int) else '..'}) is stopped",
                  clean_check.check(FILE, table, ops, done._replace(effects={**done.effects, op.id: odd})).status == "differs"
                  and clean_check.check(FILE, table, ops, done, {**done.effects, op.id: odd}).status == "differs")
        check(f"{name}: a step that nobody was shown is stopped", clean_check.check(FILE, table, ops, done, {k: v for k, v in done.effects.items() if k != op.id}).status == "differs")
        again = Op.from_dict(op.to_dict())
        check(f"{name}: written down and read back, it is the same", again == op and again.id == op.id and clean_ops.sentence(op) != "")
        check(f"{name}: another version of it is refused", raises(clean_ops.Invalid, lambda: Op.from_dict({**op.to_dict(), "v": op.version + 1})))
    table = text_table.read(MONEY, "m.csv")
    op = Op("split_currency", ("amount",), {"decimal": "."})
    done = clean_apply.run(table, [op])
    got = values(done)
    check("split_currency: amount and currency", got["amount"] == ["5", "7", "9", "-2.5", ""] and got["amount_currency"] == ["$", "EUR", "", "$", ""] and got["amount_original"][4] == "maybe", got)
    check("split_currency: the second computation agrees", clean_check.check(MONEY, table, [op], done).ok)
    check("split_currency: a wrong currency is stopped", clean_check.check(MONEY, table, [op], spoiled(done, "amount_currency", 0, "EUR")).status == "differs")
    check("one currency for a column that has two loses no text", values(clean_apply.run(table, [Op("parse_number", ("amount",), {"decimal": ".", "currency": "$"})]))["amount_original"] == ["", "EUR 7", "", "", "maybe"])


def the_list():
    print("\n== the list is closed ==")
    bad = [("clip", ("a",), {}), ("impute", ("a",), {}), ("parse_number", ("a",), {"decimal": ";"}), ("parse_number", ("a", "b"), {}), ("scale", ("a",), {"factor": "0.01"}),
           ("scale", ("a",), {"factor": "nan", "where": [{"column": "a", "op": ">", "value": 1}]}), ("trim", ("a",), {"code": "import os"}), ("map_values", ("a",), {"mapping": {}}),
           ("set_aside_rows", (), {"where": []}), ("set_aside_rows", (), {"where": [{"column": "a", "op": "like", "value": "x"}], "reason": "x"}), ("fill", ("a",), {"rule": {"kind": "median", "from": ["b"]}}),
           ("convert_unit", ("a",), {"to": "kg", "units": ["cm"]}), ("trim", (), {}), ("use_layout", ("a",), {})]
    for name, columns, params in bad:
        check(f"{name} {params} is refused", raises(clean_ops.Invalid, lambda: Op(name, columns, params)))
    two = [NUMBER("a"), Op("keep_text", ("a",))]
    check("two types for one column are refused", raises(clean_ops.Invalid, lambda: clean_ops.in_order(two)))
    check("a column that is not there is refused, with the step that wanted it", raises(clean_apply.CannotRun, lambda: clean_apply.run(text_table.read(FILE, "t.csv"), [Op("trim", ("nobody",))])))


def the_check():
    print("\n== the check is independent ==")
    with open(os.path.join(ROOT, "data_cleaning", "clean_check.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    used = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    allowed = {"__future__", "csv", "datetime", "decimal", "io", "re", "collections", "typing", "data_cleaning.clean_ops", "python_calamine"}         # the last one opens a workbook, and is not of the app
    check("clean_check.py imports the operations, and nothing else of the app", used == allowed, used ^ allowed)
    with open(os.path.join(ROOT, "data_cleaning", "clean_ops.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    ours = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module.split(".")[0] == "data_cleaning"]
    check("... and the operations import no code that applies them", not ours, ours)

    table = text_table.read(FILE, "t.csv")
    ops = [NUMBER("amount")]
    done = clean_apply.run(table, ops)
    verdict = clean_check.check(FILE, table, ops, None)
    check("a check that cannot run says so, and is not taken for a good one", verdict.status == "could not check" and not verdict.ok)
    check("a result with a column that no step made is stopped", clean_check.check(FILE, table, ops, done._replace(columns={**done.columns, "more": done.columns["id"]})).status == "differs")
    check("... and one without a column", clean_check.check(FILE, table, ops, done._replace(columns={n: c for n, c in done.columns.items() if n != "note"})).status == "differs")
    lost = {n: c for n, c in done.columns.items() if n != "amount_original"}
    check("... and one that lost the texts that could not be read", clean_check.check(FILE, table, ops, done._replace(columns=lost)).status == "differs")
    where = done.rows.copy()
    where[-1] += 1
    check("a row that says it is another line of the file is stopped", clean_check.check(FILE, table, ops, done._replace(rows=where)).status == "differs")
    check("a row that is set aside and not named is stopped", clean_check.check(FILE, table, ops, done._replace(aside=[*done.aside, (0, "copy")])).status == "differs")
    check("a table that is not what the file says is stopped", clean_check.check(FILE.replace(b"Eve", b"Eva"), table, ops, done).status == "differs")
    check("a line that nobody counted is stopped", clean_check.check(FILE + b"9,Zoe,1,1/1/2026,no,1,1,1,1,1,z\n", table, ops, done).status == "differs")
    real = clean_apply._RUN["parse_number"]
    clean_apply._RUN["parse_number"] = lambda s, op: real(s, Op("parse_number", op.columns, {**op.params, "unread": ["1,200"]}))
    try:
        got = clean_engine.replay(FILE, "t.csv", [table.layout, *ops], hashlib.sha256(FILE).hexdigest())
    finally:
        clean_apply._RUN["parse_number"] = real
    check("a fault in the applying code is found by the engine, which then gives no table", got.verdict.status == "differs" and raises(ValueError, got.frame), got.verdict)

    rng, odd, n = random.Random(7), [], 0

    def same(kind, text, params, a, b):
        x, y = a(text, params), b(text, params)
        x = x.to_pydatetime() if hasattr(x, "to_pydatetime") else x
        if x != y:
            odd.append((kind, text, x, y))
    bodies = ["5", "0", "0.5", ".5", "12,50", "1,200", "1,20,000", "12,34,567.50", "1.234,56", "1 200", "1'300", "1,2", "00123", "1E5", "1.5E5", "2.5e-3", "1200", "-5", "12.", "1,200,", "0,5", "1.200.300", "٣"]
    left = ["", "", "₹", "Rs.", "Rs ", "$", "US$", "€", "INR ", "- ", "(", "+", "₹ -", "-₹", "(₹", "A$", "x", "EURO ", "CHF "]
    right = ["", "", ")", "-", " -", "%", " lakh", " Cr", " crore", "mn", " INR", "€", " kg", " lakh INR", "%)", " M", "."]
    for decimal, coin, percent, words in itertools.product(".,", ["", "INR", "$", "EUR"], [False, True], [False, True]):
        p = NUMBER("x").params | {"decimal": decimal, "currency": coin, "percent": percent, "words": words}
        for text in {rng.choice(left) + rng.choice(bodies) + rng.choice(right) for _ in range(1100)}:
            same("number", text, p, clean_apply.number, clean_check.number)
            n += 1
    parts, joints = ["3", "03", "12", "13", "25", "31", "2026", "1999", "26", "99", "5", "0", "202", "Mar", "march", "Sept", "May", "jun.", "Foo"], ["-", "/", ".", " ", ", ", "' ", "'", "", "st ", "th, "]
    clocks = ["", "", "", " 10:30", "T10:30:00", " 10:30:15.5", " 1:05 PM", " 13:05 pm", " 25:00", "T10:30:00Z", "T10:30+05:30"]
    for order, first, months in itertools.product(["day", "month", "none"], [0, 1930, 1950], [False, True]):
        p = {"order": order, "first_year": first, "month_year": months}
        for _ in range(1500):
            text = rng.choice(parts) + "".join(rng.choice(joints) + rng.choice(parts) for _ in range(rng.randint(0, 2))) + rng.choice(clocks)
            same("date", text, p, clean_apply.date, clean_check.date)
            n += 1
    p = {"to": "kg", "units": ["g", "kg"]}
    for body, gap, unit in itertools.product([*bodies, "-3.5", "(4)"], ["", " "], ["", "g", "kg", "KG", "mm", "t"]):
        same("unit", body + gap + unit, p, clean_apply.measure, clean_check.measure)
        n += 1
    check(f"two readers that share no code agree on {n:,} texts", n > 50000 and not odd, (n, len(odd), odd[:4]))


def the_same_again():
    print("\n== the same file and the same list ==")
    sha, kept = hashlib.sha256(FILE).hexdigest(), bytes(FILE)
    one = clean_engine.clean(FILE, "t.csv")
    ops = [*one.ops, *(BY_HAND[k][0] for k in ("map_values", "set_aside_rows"))]
    digest = lambda c: hashlib.sha256(c.frame().to_csv(index=False).encode() + c.digest.encode()).hexdigest()
    first = clean_engine.replay(FILE, "t.csv", ops, sha)
    for i in range(4):
        mixed = random.Random(i).sample(ops, len(ops))
        again = clean_engine.replay(FILE, "t.csv", [Op.from_dict(o.to_dict()) for o in mixed], sha)
        check(f"the list in another order ({i + 1}) gives the same table", again.verdict.ok and digest(again) == digest(first))
    check("the raw bytes are what they were", FILE == kept and hashlib.sha256(FILE).hexdigest() == sha)
    wrong = clean_engine.replay(FILE + b"\n", "t.csv", ops, sha)
    check("another file under the same name is refused", not wrong.verdict.ok and "not the one" in wrong.verdict.problems[0][1])

    step = BY_HAND["set_aside_rows"][0]
    back = clean_versions.without(FILE, "t.csv", sha, first.ops, step.id)
    before = clean_engine.replay(FILE, "t.csv", [o for o in ops if o != step], sha)
    check("a step taken off gives exactly the table from before it", digest(back.cleaned) == digest(before) and not back.also and len(back.cleaned.result.rows) == 5)
    price = Op("scale", ("price",), {"factor": "10", "where": [{"column": "price", "op": ">", "value": 0}]})
    ops = [text_table.read(FILE, "t.csv").layout, NUMBER("price"), price, BY_HAND["trim"][0]]
    back = clean_versions.without(FILE, "t.csv", sha, ops, NUMBER("price").id)
    check("what depends on it is named and goes with it, and the rest stays", back.also == [price] and [o.name for o in back.cleaned.ops] == ["use_layout", "trim"] and back.cleaned.verdict.ok, back.also)
    check("how the file is read cannot be taken off", raises(clean_versions.NotSaved, lambda: clean_versions.without(FILE, "t.csv", sha, ops, ops[0].id)))


def clean(text, answers=None, name="t.csv"):
    data = text if isinstance(text, bytes) else text.encode()
    done = clean_engine.clean(data, name, answers)
    if not done.verdict.ok:
        check(f"the check agrees with {data[:40]!r}", False, done.verdict)
    return done


def column(name, *cells, answers=None):
    quoted = [f'"{c}"' if "," in c else c for c in cells]
    return clean(f"n,{name},z\n" + "".join(f"r{i},{c},z{i}\n" for i, c in enumerate(quoted)), answers)


def asked(done, rule=None):
    return [q for q in done.plan.questions if rule in (None, q.rule)]


def the_decisions():
    print("\n== what is certain, and what waits ==")
    listed = lambda done, c: values(done.result)[c]
    for texts, want in ((["1,20,000", "95"], ["120000", "95"]), (["1.234,56", "12,50"], ["1234.56", "12.5"]), (["(1,200)", "300-"], ["-1200", "-300"]), (["1.2 lakh", "5"], ["120000", "5"]), (["₹5", "Rs. 7"], ["5", "7"])):
        done = column("v", *texts)
        check(f"{texts} has one reading and is read", listed(done, "v") == want and not asked(done), (listed(done, "v"), asked(done)))
    for texts, rule in ((["1,2", "2,3", "1,3"], "decimal_sign"), (["€1.234", "€2.500"], "decimal_sign"), (["03/04/2026", "05/06/2026"], "date_order"), (["25/04/2026", "04/25/2026"], "date_order"), (["$5", "EUR 5"], "currencies"),
                        (["15/08/47", "20/01/52"], "date_reading")):
        done = column("v", *texts)
        check(f"{texts} has two readings, stays text and is asked about", listed(done, "v") == texts and len(asked(done, rule)) == 1, (listed(done, "v"), asked(done)))
        for choice in (c for c in asked(done, rule)[0].choices if c.key != "keep"):
            after = column("v", *texts, answers={asked(done, rule)[0].id: choice.key})
            check(f"... “{choice.words}” settles it", not asked(after, rule) and listed(after, "v") != texts, listed(after, "v"))
        after = column("v", *texts, answers={asked(done, rule)[0].id: "keep"})
        check("... and so does “Keep as it is”, which leaves the text", not asked(after, rule) and listed(after, "v") == texts)
        after = column("v", *texts, answers={asked(done, rule)[0].id: "something else"})
        check("... an answer that was not offered is none", len(asked(after, rule)) == 1)
    q = asked(column("v", "03/04/2026", "05/06/2026"))[0]
    check("the order that was chosen is the one that is used", [listed(column("v", "03/04/2026", "05/06/2026", answers={q.id: k}), "v")[0] for k in ("day", "month")] == ["2026-04-03", "2026-03-04"])
    done = column("v", "00123", "00456")
    check("codes stay text, and it is said", listed(done, "v") == ["00123", "00456"] and [f.rule for f in done.plan.findings] == ["codes"])
    done = column("v", *map(str, range(1, 40)), "tbd")
    check("one text among 39 numbers: blank, with the text beside it, and said", listed(done, "v")[-1] == "" and listed(done, "v_original")[-1] == "tbd" and [f.rule for f in done.plan.findings] == ["unread_text"])
    done = column("v", "1", "2", "3", "tbd", "none yet")
    check("two of five: a question, and until then text", listed(done, "v")[0] == "1" and done.result.columns["v"].kind == "text" and len(asked(done, "unread_text")) == 1)
    done = column("v", *map(str, range(1, 40)), "-")
    check("a dash among numbers is blank beside its text until somebody says what it means", listed(done, "v")[-1] == "" and listed(done, "v_original")[-1] == "-" and len(asked(done, "dash")) == 1)
    zero = column("v", *map(str, range(1, 40)), "-", answers={asked(done, "dash")[0].id: "zero"})
    check("... and zero when that is the answer", listed(zero, "v")[-1] == "0" and "v_original" not in zero.result.columns)
    done = column("v", *["Pune", "Delhi"] * 5, "PUNE", "N/A")
    check("words are never joined or taken away without an answer", listed(done, "v")[-2:] == ["PUNE", "N/A"] and {q.rule for q in asked(done)} == {"spelling", "placeholder_text"}, asked(done))
    after = column("v", *["Pune", "Delhi"] * 5, "PUNE", "N/A", answers={q.id: q.choices[0].key for q in asked(done)})
    check("... with the answers they are", listed(after, "v")[-2:] == ["Pune", ""] and not asked(after))
    for a, b in (("A+", "A-"), ("C", "C++"), ("C", "C#"), ("Peña", "Pena"), ("मुंबई", "मुंबईं"), ("B2B", "B2-B"), ("S.", "S")):
        done = column("v", *[a] * 4, *[b] * 3, "Other")
        check(f"{a} and {b} are not even asked about", not asked(done, "spelling") and listed(done, "v") == [a] * 4 + [b] * 3 + ["Other"])
    done = clean("n,v\nr0,1\nr0,1\n")
    check("copies are asked about and stay", len(done.result.rows) == 2 and len(asked(done, "exact_copies")) == 1)
    check("... and go with the answer", len(clean("n,v\nr0,1\nr0,1\n", {asked(done, "exact_copies")[0].id: "drop"}).result.rows) == 1)

    book = io.BytesIO()
    with pd.ExcelWriter(book) as w:
        pd.DataFrame({"code": range(9), "name": [f"n{i}" for i in range(9)]}).to_excel(w, sheet_name="Codes", index=False)
        pd.DataFrame({"sold": ["a", "b"], "amount": [1.234, 2.5]}).to_excel(w, sheet_name="Sales", index=False)
    done = clean(book.getvalue(), name="b.xlsx")
    after = clean(book.getvalue(), {asked(done, "sheet")[0].id: "sheet:Sales"}, "b.xlsx")
    check("which sheet is asked, and the answer is used", list(done.result.columns) == ["code", "name"] and list(after.result.columns) == ["sold", "amount"] and listed(after, "amount") == ["1.234", "2.5"] and not asked(after, "sheet"))
    done = clean("Asha,3\nBen,5\nCara,7\nDev,9\n")
    header = asked(done, "structure")
    check("which line holds the names is asked, and “no line” is an answer", len(header) == 1 and len(clean("Asha,3\nBen,5\nCara,7\nDev,9\n", {header[0].id: "header:0"}).result.rows) == 4, header)

    done = clean("n,v\n1,5\n2,6\n3\n4,7,8,9\n\nTotal,18\n")
    t, r = done.table, done.result
    check("every line of the file is counted once", sorted([1, *t.lines.tolist(), *(a[0] for a in t.aside), *t.blank]) == list(range(1, 8)), (t.lines, t.aside, t.blank))
    frame = done.frame()
    check("the table carries what was found, the raw row of every row and its list", [f.rule for f in findings.of(frame)] and len(frame.attrs["source_rows"]) == len(frame) and done.digest in frame.attrs["cleaning"])
    check("no question holds a value of a row", all("7,8,9" not in q.words for q in done.plan.questions))

    from data_cleaning import clean_plan
    real = clean_plan._copies
    clean_plan._copies = lambda s: 1 / 0
    try:
        done = column("v", "1", "2")
    finally:
        clean_plan._copies = real
    check("a rule that crashes is named, and the others go on", [f.rule for f in done.plan.findings if f.result == findings.FAILED] == ["exact_copies"] and listed(done, "v") == ["1", "2"], done.plan.findings)


def main():
    the_operations()
    the_list()
    the_check()
    the_same_again()
    the_decisions()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
