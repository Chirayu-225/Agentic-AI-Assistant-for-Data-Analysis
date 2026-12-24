"""
test_clean_attack.py - what a separate agent found when it attacked the cleaning, each finding as a test (docs/build-report-cleaning.md, "First attack").

  * no value changes its meaning without a word: codes with a point, 16 digits with a sign or groups, telephone numbers, percentages beside amounts,
    amounts without a currency, times with an offset or a fraction, dates in two orders
  * nothing goes without a word: rows above the names, formulas without a result, errors of Excel, copies that only look alike once they are read
  * an answer about one sheet is none about another, and more than 5,000 rows or texts are no reason to forget an answer
  * the second computation notices a wrong text table: rows, cells, names, lines that were set aside
  * a small file cannot take all the memory or time

Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_clean_attack
"""
import io
import re
import sys
import time
from dataclasses import replace

import numpy as np

from data_cleaning import clean_apply, clean_check, clean_engine, clean_ops, clean_plan, text_table
from data_cleaning.clean_ops import Op
from ingestion import workbook

FAIL = []


def check(label, ok, detail=""):
    print(("[OK] " if ok else "[FAIL] ") + label + ("" if ok else f" - {str(detail)[:600]}"), flush=True)
    if not ok:
        FAIL.append(label)


def of(head, *rows) -> bytes:
    return (head + "\n" + "\n".join(rows) + "\n").encode()


def book(sheets: dict, change=None) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    if change:
        change(wb)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


clean = lambda data, answers=None, name="f.csv": clean_engine.clean(data, name, answers)


def column(c, name):
    return [clean_ops.cell_text(v) for v in clean_check._plain(c.result.columns[name])]


def waits(c, rule=None):
    return [q for q in c.plan.questions if rule in (None, q.rule)]


def said(c, rule):
    return [f for f in c.plan.findings if f.rule == rule]


def values():
    print("== values keep their meaning ==")
    c = clean(of("hs,qty", "0101.21,5", "0102.90,6", "0101.210,2"))
    check("0101.21 is a code", column(c, "hs") == ["0101.21", "0102.90", "0101.210"], column(c, "hs"))
    long = ["-1234567890123456789", "-1234567890123456788", "+1234567890123456788"]
    c = clean(of("ref,x", *(f"{t},1" for t in long)))
    check("16 digits or more with a sign stay different", column(c, "ref") == long, column(c, "ref"))
    c = clean(of("ref,x", '"1,234,567,890,123,456,789",1', '"1,234,567,890,123,456,788",2'))
    check("... and with groups", len(set(column(c, "ref"))) == 2)
    c = clean(of("ref,x", *(f"{t},1" for t in ("1234567890123456781", "1234567890123456782", "none", "unknown", "7"))))
    check("... and beside words", len(set(column(c, "ref"))) == 5 and c.result.columns["ref"].kind == "text", column(c, "ref"))
    c = clean(of("x,y", "0.30000000000000004,1", "0.1,2", "1.5E5,3"))
    check("a long fraction is still a number", column(c, "x") == ["0.30000000000000004", "0.1", "150000"], column(c, "x"))
    phones = ["+44 123 456 789", "+44 123 456 780", "+1 202 555 0100"]
    c = clean(of("name,phone", *(f"{n},{t}" for n, t in zip("abc", phones))))
    check("a telephone number is no quantity", column(c, "phone") == phones, column(c, "phone"))
    grouped = ["+44 123 456 789", "+44 123 456 780", "+91 987 654 321"]
    c = clean(of("name,phone", *(f"{n},{t}" for n, t in zip("abc", grouped))))
    check("... also when every one has groups of three", column(c, "phone") == grouped, column(c, "phone"))
    c = clean(of("item,discount", *(f"i{i},{10 + i % 5}%" for i in range(45)), *(f"j{i},{500 + i}" for i in range(55))))
    check("percentages beside plain amounts: a question, and the column waits", len(waits(c, "percent_or_number")) == 1 and waits(c, "percent_or_number")[0].count == 55 and c.result.columns["discount"].kind == "text", waits(c))

    print("== a currency that is missing ==")
    few = of("item,amount", *(f"i{i},${i + 10}" for i in range(48)), "x,200", "y,300")
    c = clean(few)
    q = waits(c, "no_currency")
    check("two amounts without the sign wait, the others are read", len(q) == 1 and q[0].count == 2 and column(c, "amount")[:2] == ["10", "11"] and column(c, "amount")[-2:] == ["", ""] and column(c, "amount_original")[-2:] == ["200", "300"], (q, column(c, "amount")[-3:]))
    check("“they are $ too”: read, and nothing is beside", column(clean(few, {q[0].id: "same"}), "amount")[-2:] == ["200", "300"] and "amount_original" not in clean(few, {q[0].id: "same"}).result.columns)
    check("“leave blank”: blank, with the text beside", column(clean(few, {q[0].id: "blank"}), "amount_original")[-2:] == ["200", "300"])
    check("“keep as it is”: the same, as long as they are few", column(clean(few, {q[0].id: "keep"}), "amount")[-2:] == ["", ""])

    print("== times ==")
    at = ["2026-03-05T10:00:00Z", "2026-03-05T10:00:00+05:30", "2026-03-05T23:30:00-08:00", "2026-03-05T10:00:00"]
    c = clean(of("id,at", *(f"{i},{t}" for i, t in enumerate(at))))
    check("the local time is read as written", column(c, "at") == ["2026-03-05T10:00:00", "2026-03-05T10:00:00", "2026-03-05T23:30:00", "2026-03-05T10:00:00"], column(c, "at"))
    check("... and the text with its offset stays beside it, only where there is one", column(c, "at_original") == [*at[:3], ""], list(c.result.columns))
    check("... which is said, and not counted as unread", said(c, "offset") and said(c, "offset")[0].count == 3 and all(e.unread == 0 for e in c.result.effects.values()))
    c = clean(of("id,at", "1,2026-03-05 10:00:00.123", "2,2026-03-05 10:00:00.987654", "3,05/03/2026 10:00:00.5", "4,13/03/2026 10:00:00"))
    check("a fraction of a second is kept", column(c, "at") == ["2026-03-05T10:00:00.123000", "2026-03-05T10:00:00.987654", "2026-03-05T10:00:00.500000", "2026-03-13T10:00:00"], column(c, "at"))
    c = clean(of("id,at", "1,2026-03-05 10:00:00.1234567", "2,2026-03-05 10:00:00.1234560"))
    check("... and what a date cannot hold stays beside it", column(c, "at_original") == ["2026-03-05 10:00:00.1234567", ""], list(c.result.columns))
    rows = [f"{i},2026-01-{i % 28 + 1:02d}" for i in range(1, 97)] + ["97,13/02/2026", "98,02/13/2026", "99,03/04/2026"]
    c = clean(of("id,day", *rows))
    check("dates in two orders: none is read while the question waits", len(waits(c, "date_order")) == 1 and column(c, "day")[-3:] == ["", "", ""] and column(c, "day_original")[-3:] == ["13/02/2026", "02/13/2026", "03/04/2026"], column(c, "day")[-3:])
    check("... and it is one question, not also “not a date”", not waits(c, "unread_text") and not said(c, "unread_text"), (waits(c), said(c, "unread_text")))
    c = clean(of("item,amount", "a,1.200", "b,3.450", "c,2.100"))
    check("1.200 has two readings: it is said which one was used", len(said(c, "thousands")) == 1)


def rows():
    print("\n== rows ==")
    data = of("name,amount,day", 'Asha,"1,200",2026-03-05', "Asha,1200,05 Mar 2026", "Asha,1200,2026-03-05", "Ben,7,2026-03-06", "Ben,7,2026-03-06", "Cleo,5,2026-03-07")
    q = waits(clean(data), "exact_copies")[0]
    c = clean(data, {q.id: "drop"})
    check("copies: exactly as many rows go as the card says", q.count == 1 and c.result.rows.tolist() == [0, 1, 2, 3, 5] and c.verdict.ok, (q.count, c.result.rows, c.verdict))
    c = clean(of("bob,7", "ann,9", "name,score", "cat,8", "dan,6", "eve,5", "fay,4"))
    lines = {a[0]: a[1] for a in c.table.aside}
    q = [q for q in waits(c, "structure") if q.id == clean_plan.HEADER]
    check("rows above the names that look like data: a question, and they are counted", lines == {1: "above_names", 2: "above_names"} and len(q) == 1 and "2 rows" in q[0].words, (lines, q))
    back = clean(of("bob,7", "ann,9", "name,score", "cat,8", "dan,6", "eve,5", "fay,4"), {q[0].id: "header:0"} if q else {})
    check("... and “no line” brings every one of them back", len(back.result.rows) == 7 and back.verdict.ok, len(back.result.rows))
    c = clean(of("Sales report,,", "Period,2025,", "name,score,town", *(f"cat,{i},Pune" for i in range(20))))
    check("a title and a line about the file are no data: no question", not waits(c, "structure") and len(c.result.rows) == 20, waits(c))
    c = clean(of("a,b,c"))
    check("names and no rows: nothing is wrong", c.verdict.ok and not [f for f in c.plan.findings if f.result == "failed"], c.plan.findings)
    many = of("supplier,item,amount", *(f"Total,i{i},{i * 7 + 3}" for i in range(5100)), *(f"Shell,j{i},{i}" for i in range(900)))
    q = waits(clean(many), "total_label")[0]
    c = clean(many, {q.id: "aside"})
    check("5,100 rows can be set aside by one answer", len(c.result.rows) == 900 and c.verdict.ok, (len(c.result.rows), c.verdict))
    texts = of("id,x", *(f"{i},{i / 100 + 1:.2f}%" for i in range(5200)), *(f"{i},{i + 1}" for i in range(110000)))
    began = time.monotonic()
    c = clean(texts)
    check("5,200 different texts that wait: the column is read all the same", c.result.columns["x"].kind == "number" and waits(c, "percent_or_number")[0].count == 5200, waits(c))
    print(f"     {time.monotonic() - began:.1f} s")


def sheets():
    print("\n== sheets ==")
    jan = [["id", "day"]] + [[i, f"0{i % 9 + 1}/0{i % 7 + 1}/2026"] for i in range(1, 30)]
    feb = [["id", "day"]] + [[i, f"0{i % 8 + 1}/0{i % 5 + 1}/2026"] for i in range(1, 20)]
    data = book({"Jan": jan, "Feb": feb})
    c = clean(data, name="s.xlsx")
    q = waits(c, "date_order")[0]
    other = clean(data, {q.id: "day", clean_plan.SHEET: "sheet:Feb"}, "s.xlsx")
    check("the answer about a sheet is none about another one", len(waits(other, "date_order")) == 1 and other.table.layout.params["sheet"] == "Feb", other.plan.answered)
    there = waits(other, "date_order")[0]
    both = clean(data, {q.id: "day", clean_plan.SHEET: "sheet:Feb", there.id: "month"}, "s.xlsx")
    check("... which has its own answer", next(o for o in both.ops if o.name == "parse_date").params["order"] == "month")
    again = clean(data, {q.id: "day", clean_plan.SHEET: "sheet:Jan", there.id: "month"}, "s.xlsx")
    check("... and the first one still counts when somebody goes back", next(o for o in again.ops if o.name == "parse_date").params["order"] == "day")
    first = clean(data, name="s.xlsx")
    step = next(o for o in clean(data, {clean_plan.SHEET: "sheet:Feb"}, "s.xlsx").ops if o.name not in ("use_layout", "name_columns"))
    elsewhere = {clean_plan.step_of(step, other.table.place): clean_plan.OFF}
    from data_cleaning import clean_recipe
    check("a step taken back on another sheet does not go into the recipe of this one", not [a for a in clean_recipe.make(first, elsewhere)[0] if a["rule"] == "step"] and [a for a in clean_recipe.make(first, {clean_plan.step_of(step): clean_plan.OFF})[0] if a["rule"] == "step"])
    no_names = [["2026-01-05", 5], ["2026-01-06", 6], ["2026-01-07", 7]]
    data = book({"A": [["x", "y"]] + [[i, i] for i in range(9)], "B": no_names})
    c = clean(data, {clean_plan.SHEET: "sheet:B"}, "s.xlsx")
    q = next(q for q in c.plan.questions if q.rule == "structure")
    c = clean(data, {clean_plan.SHEET: "sheet:B", q.id: "header:0"}, "s.xlsx")
    check("the line of the names is one question of each sheet", q.id != clean_plan.HEADER and len(c.result.rows) == 3, (q.id, len(c.result.rows)))

    def spoil(wb):
        ws = wb["Jan"]
        ws["B3"], ws["B4"] = "=1/0", "#DIV/0!"
        ws["B4"].data_type = "e"
        ws["B5"], ws["B6"] = 0.00001, 1e20
    numbers = [["id", "n"]] + [[i, i * 1.5] for i in range(1, 30)]
    c = clean(book({"Jan": numbers}, spoil), name="s.xlsx")
    check("a formula without a result is said", [q.count for q in waits(c, "structure")] == [1], waits(c))
    check("an error is there as a text, and then blank by a step that one sees", c.table.cells[1][2] == "#DIV/0!" and any(o.name == "set_blank" for o in c.ops) and c.verdict.ok, (c.table.cells[1][:5], c.verdict))
    check("very small and very large numbers are numbers", column(c, "n")[3:5] == ["1e-05", "1e+20"], column(c, "n")[3:5])


def the_check():
    print("\n== the second computation looks at the text table ==")
    again = lambda data, c, table: clean_check.check(data, table, c.ops, clean_apply.run(table, c.ops)).status
    data = book({"S": [["id", "amount"], [1, 10], [2, 20.5], [3, 30], [4, 40]]})
    c = clean(data, name="f.xlsx")
    t = c.table
    wrong = [x.copy() for x in t.cells]
    wrong[1][0] = "999999"
    check("a workbook that is right", c.verdict.ok, c.verdict)
    check("... a cell that it does not hold", again(data, c, replace(t, cells=wrong)) == "differs")
    check("... a row that is missing", again(data, c, replace(t, cells=[x[:-1] for x in t.cells], lines=t.lines[:-1])) == "differs")
    data = b"id,amount,cost\n1,10,7\n2,20,8\n3,30,9\n"
    c = clean(data)
    t = c.table
    fewer = {"cells": [x[1:] for x in t.cells], "lines": t.lines[1:]}
    ops = [o if o.name != "name_columns" else Op("name_columns", (), {"names": ["id", "cost", "amount"]}) for o in c.ops]
    check("the names of two columns exchanged", clean_check.check(data, t, ops, clean_apply.run(t, ops)).status == "differs")
    check("... already in the text table", again(data, c, replace(t, names=["id", "cost", "amount"])) == "differs")
    both = [o if o.name != "name_columns" else Op("name_columns", (), {"names": ["id", "cost", "amount"]}) for o in c.ops]
    moved = replace(t, names=["id", "cost", "amount"])
    check("... and in the list too, so that both agree with each other and not with the file", clean_check.check(data, moved, both, clean_apply.run(moved, both)).status == "differs")
    for reason in ("footer_note", "total_row", "repeated_header", "extra_field", "possible_shift", "above_names", "nonsense"):
        check(f"a good row set aside as {reason}", again(data, c, replace(t, **fewer, aside=[(2, reason, None)])) == "differs")
    check("a good row called blank", again(data, c, replace(t, **fewer, blank=[2])) == "differs")
    data = b"id,at\n1,2026-03-05\n2,2026-03-06\n"
    c = clean(data)
    moved = {**c.result.columns, "at": clean_apply.Column("date", c.result.columns["at"].values + np.timedelta64(999, "ns"))}
    check("dates moved by 999 ns", clean_check.check(data, c.table, c.ops, c.result._replace(columns=moved)).status == "differs")
    check("a wrong name for the texts beside", clean_check.check(data, c.table, c.ops, c.result._replace(sides={"at": "nope"})).status == "differs")
    check("a mark at a row that nobody asked for", clean_check.check(data, c.table, c.ops, c.result._replace(marks=[(0, "x")])).status == "differs")
    check("three letters are not a currency", clean_check._split("ABC 12") and None in clean_check._split("ABC 12")[2])


def limits():
    print("\n== files that want to break it ==")
    def far(wb):
        wb["S"]["XFD1048576"] = 1
    data = book({"S": [["a", "b"], [1, 2]]}, far)
    began = time.monotonic()
    try:
        clean(data, name="s.xlsx")
        told = ""
    except text_table.Unreadable as e:
        told = str(e)
    check(f"{len(data) // 1024} KB with a value in the last cell of the sheet: a sentence", "million cells" in told and time.monotonic() - began < 5, told)
    from ingestion import file_reader
    try:
        file_reader.read_tabular_file(data, "s.xlsx")
        told = ""
    except Exception as e:  # noqa: BLE001
        told = str(e)
    check("... also where the rest of the app reads files", "million cells" in told, told)
    keep, workbook.MOST_UNPACKED = workbook.MOST_UNPACKED, 1000
    try:
        clean(book({"S": [["a"], [1]]}), name="s.xlsx")
        told = ""
    except text_table.Unreadable as e:
        told = str(e)
    finally:
        workbook.MOST_UNPACKED = keep
    check("a workbook that unpacks to far more than its size: a sentence", "far larger inside" in told, told)
    odd = book({"S": [["a", "b"], [1, "=1/0"], [2, 3]]})
    usual = workbook.look(odd)
    keep, workbook._usual = workbook._usual, lambda *a: (_ for _ in ()).throw(workbook._Unusual())
    try:
        check("the quick way of looking and the exact one find the same", workbook.look(odd) == usual and usual.sheets["S"].formulas == [(2, 2)], usual)
    finally:
        workbook._usual = keep
    began = time.monotonic()
    clean(of("a,b", *("1" + " " * 20000 + "x,2" for _ in range(20))))
    check("long runs of spaces take no time", time.monotonic() - began < 5, time.monotonic() - began)
    c = clean(of("a," + "n" * 3000 + "," + "n" * 3000, "1,2,3", "4,5,6"))
    check("a name of 3,000 letters is cut and said, and the names stay different", c.verdict.ok and max(map(len, c.result.columns)) < 220 and len(c.result.columns) == 3 and said(c, "names"), (c.verdict, [len(n) for n in c.result.columns]))
    try:
        clean(b"a,b\n1\x00,2\n3,4\n")
        told = ""
    except text_table.Unreadable as e:
        told = str(e)
    check("characters that are no text: a sentence", "no text" in told, told)
    wide = of("a,b", *(f"{i},x" for i in range(20000)), "7," + "y" * 200_000)
    began = time.monotonic()
    check("one very long cell does not make the others long", clean(wide).verdict.ok and time.monotonic() - began < 20)

    print("\n== letters ==")
    asks = lambda text, encoding: any(q.detail == ("encoding",) for q in clean(text.encode(encoding)).plan.questions)
    check("Russian read as Western letters: a question", asks("город,сумма\nМосква,5\nТула,6\n", "cp1251"))
    check("... Greek", asks("πόλη,ποσό\nΑθήνα,5\nΠάτρα,6\n", "cp1253"))
    for good in ("city,amount\nZürich,5\nMünchen,6\nOslo,7\n", "nom,prix\nCafé crème,5€\nThé à la menthe,6€\nPâté,7€\n", "name,note\nIñaki,“fine”\nÅsa,it’s ok\nJosé,5 £\n"):
        check(f"... not for {good.split()[1][:9]}", not asks(good, "cp1252"))


def main():
    for part in (values, rows, sheets, the_check, limits):
        part()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
