"""
test_silent_changes.py - no reading and no cleaning step changes what a file says without saying so.

Each check is one proof of section 3 of docs/design/cleaning-engine.md: a few made-up rows that used to come out with another
meaning. They go through the app's own reader and rule cleaner (and, for 3b, the value checks of the Data Quality Agent). The
numbers are those of the design. Case 28 (a file over 50 MB) is about what an answer says and is tested with the answers.

No LLM, no network. Run: python -m tests.data_cleaning.test_silent_changes
"""
import datetime as dt
import io
import math
import random
import unicodedata

import pandas as pd

from data_cleaning import findings, value_validators
from data_cleaning.cleaning import _category_key, rule_based_clean
from data_cleaning.date_text import read_dates
from data_cleaning.fill_missing import fill_derived
from ingestion.file_reader import read_tabular_file

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def app(text, name="t.csv"):
    """-> (table, log, findings), as the app reads and cleans an upload."""
    raw = read_tabular_file(text if isinstance(text, bytes) else text.encode("utf-8"), name)
    table, log = rule_based_clean(raw, na_policy="safe")
    return table, log, findings.of(table)


def column(name, *values):
    """A file with an id that says nothing, and one column."""
    quoted = ('"' + v + '"' if "," in v else v for v in values)
    return app(f"n,{name}\n" + "".join(f"r{i},{v}\n" for i, v in enumerate(quoted)))


def listed(s):
    return [None if pd.isna(v) else v for v in s]


def is_text(s):
    return pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s)


def said(log, col):
    return any(f"'{col}'" in line for line in log) and not any("looks clean" in line for line in log)


def waits(found, col=None):
    return [f for f in found if f.waits and (col is None or f.column == col)]


def main():
    print("== 3a: codes and long numbers ==")
    for name in ("dept_code", "zip", "c1"):
        t, log, _ = column(name, "00123", "00456")
        check(f"1. {name}: 00123 keeps its zeros", listed(t[name]) == ["00123", "00456"], listed(t[name]))
    t, log, _ = column("dept_code", "00123", "00456")
    check("1. ... and the log says that it stays text", said(log, "dept_code") and any("zeros in front" in x for x in log), log)
    t, _, _ = column("payment_ref", "1234567890123456789", "1234567890123456788", "")
    check("2. two payments with 19 digits stay two", listed(t["payment_ref"]) == ["1234567890123456789", "1234567890123456788", None], listed(t["payment_ref"]))
    for name in ("sku", "c1"):
        t, _, _ = column(name, "1E5", "2E3")
        check(f"3. {name}: 1E5 is not 100000", listed(t[name]) == ["1E5", "2E3"], listed(t[name]))
    t, _, _ = column("reading", "1.5E5", "2.25E3")
    check("3. ... but 1.5E5 is a number in scientific form", listed(t["reading"]) == [150000.0, 2250.0], listed(t["reading"]))

    print("\n== 3a: numbers and money ==")
    t, log, found = column("price", "12,50", "1.234,56")
    check("4. a decimal comma is not read as 1250", listed(t["price"]) == ["12,50", "1.234,56"], listed(t["price"]))
    check("4. ... it is said, and waits", said(log, "price") and len(waits(found, "price")) == 1, log)
    t, log, found = column("choices", "1,2", "2,3")
    check("5. a list is not read as a number", listed(t["choices"]) == ["1,2", "2,3"] and said(log, "choices") and waits(found, "choices"), (listed(t["choices"]), log))
    t, log, found = column("amount", "999999", "500000", "250000")
    check("6. 999999 stays, so the sum is right", t["amount"].sum() == 1749999, t["amount"].sum())
    check("6. ... and it is said that it may stand for missing", said(log, "amount") and waits(found, "amount"), log)
    for v in ("-999", "-9999", "9999999"):
        t, log, found = column("amount", v, "5", "7")
        check(f"6. the same for {v}", listed(t["amount"])[0] == float(v) and waits(found, "amount"), listed(t["amount"]))
    t, log, found = column("amount", "AUD 100", "CAD 100", "$100", "AED 100")
    check("7. four currencies are not one number", is_text(t["amount"]) and listed(t["amount"]) == ["AUD 100", "CAD 100", "$100", "AED 100"], listed(t["amount"]))
    check("7. ... and all four are named", any(all(c in x for c in ("AUD", "CAD", "AED", "$")) for x in log) and waits(found, "amount"), log)
    t, log, found = column("discount", "5%", "10%", "0.15", "approx 5%", "tbd", "8%")
    kept = [c for c in t.columns if c.startswith("discount_original")]
    check("8. no text of a percentage is lost", kept and listed(t[kept[0]]) == [None, None, "0.15", "approx 5%", "tbd", None], t.to_dict("list"))
    check("8. ... and 0.15 among percentages is not read as 0.15%", listed(t["discount"]) == [5.0, 10.0, None, None, None, 8.0] and waits(found, "discount"), listed(t["discount"]))
    t, log, found = column("amount", "100", "-", "-")
    check("16. a dash is blank, its text is kept, and it is said", listed(t["amount"]) == [100.0, None, None] and listed(t["amount_original"]) == [None, "-", "-"]
          and any(f.rule == "dash" and f.count == 2 and f.waits for f in found), (t.to_dict("list"), log))
    t, log, _ = column("amount", "100", "200", "300", "400", "1.2 lakh")
    check("17. 1.2 lakh is 1,20,000", listed(t["amount"]) == [100.0, 200.0, 300.0, 400.0, 120000.0], listed(t["amount"]))
    t, _, _ = column("amount", "3 crore", "4 mn", "2 bn", "1.1 lakh")
    check("17. ... crore, mn and bn too, exactly", listed(t["amount"]) == [3e7, 4e6, 2e9, 110000.0], listed(t["amount"]))
    t, _, _ = column("amount", "500 Cr", "5 M", "3 Cr")
    check("17. ... but Cr and M have several meanings and stay text", listed(t["amount"]) == ["500 Cr", "5 M", "3 Cr"], listed(t["amount"]))
    t, log, found = column("price", "€1.234", "€2.500")
    check("a point after € can be thousands: a question", listed(t["price"]) == ["€1.234", "€2.500"] and waits(found, "price"), listed(t["price"]))
    t, log, _ = column("price", "1,200", "3,450")
    check("only 1,200 and 3,450: read as thousands, and said (answer 4)", listed(t["price"]) == [1200, 3450] and any("twelve hundred" in x for x in log), (listed(t["price"]), log))
    t, _, found = app('n;price\nr0;1,200\nr1;3,450\n')
    check("... the same in a file with semicolons is a question", listed(t["price"]) == ["1,200", "3,450"] and waits(found, "price"), listed(t["price"]))
    t, _, found = app('n,price,rate\nr0,"1,200","12,5"\nr1,"3,450","7,25"\n')
    check("... and beside a column with a decimal comma", listed(t["price"]) == ["1,200", "3,450"] and waits(found, "price"), listed(t["price"]))

    print("\n== 3a: dates ==")
    t, _, _ = column("opened", "05/03/2026 14:30", "25/03/2026 09:05:10")
    check("9. the time of day stays", [str(v) for v in t["opened"]] == ["2026-03-05 14:30:00", "2026-03-25 09:05:10"], listed(t["opened"]))
    t, log, found = column("born", "15/08/47", "20/01/52")
    check("10. nobody is born in 2047", listed(t["born"]) == ["15/08/47", "20/01/52"] and said(log, "born") and waits(found, "born"), (listed(t["born"]), log))
    t, _, _ = column("born", "15/08/47", "20/01/1952")
    check("10. ... with 1952 beside it, it is 1947", [v.year for v in t["born"]] == [1947, 1952], listed(t["born"]))
    t, _, _ = column("sold", "15/08/25", "20/01/26")
    check("10. ... and 25 is 2025", [v.year for v in t["sold"]] == [2025, 2026], listed(t["sold"]))
    t, log, found = column("sold", "03/04/2026", "05/06/2026", "01/02/2026")
    check("11. a date with two readings is not guessed", listed(t["sold"]) == ["03/04/2026", "05/06/2026", "01/02/2026"], listed(t["sold"]))
    check("11. ... it is said, waits, and nothing is assumed", said(log, "sold") and waits(found, "sold") and not any("ASSUMED" in x for x in log), log)
    t, _, _ = column("sold", "05/05/2026", "06/06/2026")
    check("11. ... 05/05 is one day either way", [str(v)[:10] for v in t["sold"]] == ["2026-05-05", "2026-06-06"], listed(t["sold"]))
    t, _, _ = column("sold", "2026-03-31T23:30:00-05:00", "2026-03-30T10:00:00-05:00")
    check("a sale near midnight stays on its local day", [str(v)[:10] for v in t["sold"]] == ["2026-03-31", "2026-03-30"], listed(t["sold"]))

    got = read_dates(pd.Series(["2026-03-31T23:30:00-05:00", "2026-04-01T00:15:00+05:30"])).values
    check("... also when the reader takes it as a date", [str(v)[:16] for v in got] == ["2026-03-31 23:30", "2026-04-01 00:15"], listed(got))

    print("\n== 3a: rows ==")
    t, log, found = app("supplier,litres\nTotal,900\nShell,100\nBP,50\nTotal,800\n")
    check("12. a supplier called Total stays", t["litres"].sum() == 1850 and len(t) == 4, t.to_dict("list"))
    check("12. ... and it is said", any("Total" in x and "KEPT" in x for x in log) and waits(found), log)
    lines = [f"S{i},100" for i in range(30)] + ["Total,800", "S30,100", "S31,100", "S32,100"]
    t, _, _ = app("supplier,litres\n" + "\n".join(lines) + "\n")
    check("13. normal rows after a supplier called Total stay", t["litres"].sum() == 4100 and len(t) == 34, (t["litres"].sum(), len(t)))
    t, log, _ = app("branch,litres\nPune,10\nNagpur,20\nNashik,30\nTotal,60\n")
    check("12. ... a total that is the sum of its rows is set aside, and said", t["litres"].sum() == 60 and any("total" in x.lower() for x in log), t.to_dict("list"))
    t, log, found = app("invoice_id,amount,paid_on\nI1,500,2026-01-05\nI1,500,\nI2,600,2026-01-20\n")
    check("14. a paid and an unpaid line of one invoice stay two", t["amount"].sum() == 1600 and len(t) == 3, t.to_dict("list"))
    check("14. ... and it is said", said(log, "invoice_id") and waits(found, "invoice_id"), log)
    t, log, found = app("n,qty,amount\n" + "".join(f"{i},{i},{100 + i}\n" for i in range(1, 30)) + "30,1,200\n30,30,1,200\n")
    check("15. a line with a comma too many is never counted with a part of its value", 1.0 not in set(t["amount"]) and len(t) == 30, (listed(t["amount"])[-2:], len(t)))
    check("15. ... and it is said, and waits", any("Left out 1 row" in x for x in log) and waits(found), log)

    print("\n== 3a: names and words ==")
    t, log, _ = column("province", "Nan", "Tak", "Phrae", "Nan", "")
    check("18. Nan is a province of Thailand", listed(t["province"]) == ["Nan", "Tak", "Phrae", "Nan", None], listed(t["province"]))
    book = io.BytesIO()
    with pd.ExcelWriter(book) as w:
        pd.DataFrame({"sold": ["a", "b"], "amount": [1, 2]}).to_excel(w, sheet_name="Sales 2026", index=False)
        pd.DataFrame({"code": range(50), "name": [f"n{i}" for i in range(50)]}).to_excel(w, sheet_name="Code list", index=False)
    t, log, found = app(book.getvalue(), "book.xlsx")
    check("19. which of two sheets is used is said, with the other one", any("Code list" in x and "Sales 2026" in x for x in log) and any(f.rule == "sheet" and f.waits for f in found), log)
    book = io.BytesIO()
    pd.DataFrame({"code": ["00123", "00456"], "n": ["7", "8"], "x": [1.5, None]}).to_excel(book, index=False)
    t, _, _ = app(book.getvalue(), "one.xlsx")
    check("1. the same in Excel: a cell with the text 00123 keeps its zeros, and the text 7 is a number", listed(t["code"]) == ["00123", "00456"] and listed(t["n"]) == [7, 8], t.to_dict("list"))
    t, _, _ = column("dept", "S.", "Sales", "Sales", "Ops", "Ops", "S.")
    check("20. S. is not taken for Sales", listed(t["dept"]).count("S.") == 2 and listed(t["dept"]).count("Sales") == 2, listed(t["dept"]))

    print("\n== the key for spelling variants ==")
    apart = [("A+", "A-"), ("C", "C++"), ("C", "C#"), ("C++", "C#"), ("Peña", "Pea"), ("Peña", "Pena"), ("Plan 1.5", "Plan 15"), ("O+", "O-"), ("B2B", "B2-B"),
             ("1-2", "1 2"), ("मुंबई", "मुंबईं"), ("दिल्ली", "दिल्लि"), ("北京", "北京市"), ("Ünal", "ünal"), ("Straße", "Strasse"), ("S.", "S"), ("U.S.", "US"), ("AT&T", "ATT"),
             (">50", "<50"), ("50%", "50"), ("Yes!", "Yes?"), ("Москва", "Москва́"), ("É", "E")]
    for a, b in apart:
        check(f"'{a}' and '{b}' never merge", _category_key(a) != _category_key(b), (_category_key(a), _category_key(b)))
        t, _, _ = column("kind", *([a] * 4 + [b] * 3 + ["Other"] * 3))
        check(f"... nor in a table", listed(t["kind"]) == [a] * 4 + [b] * 3 + ["Other"] * 3, listed(t["kind"]))
    for a, b in [("Mid Market", " mid-market "), ("North", "NORTH"), ("Pvt Ltd", "pvt  ltd"), ("North", "North."), ("in_progress", "In Progress")]:
        check(f"'{a}' and '{b}' are one", _category_key(a) == _category_key(b))
    check("one letter written in two ways in Unicode is one", _category_key("Peña") == _category_key(unicodedata.normalize("NFD", "Peña")))

    print("\n== 3b: the Data Quality Agent ==")
    today = dt.date(2026, 12, 24)
    rng = random.Random(1)
    names = ["".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=11)) for _ in range(38)] + ["Rohan Mehta", "Rohan Mehra"]
    people = pd.DataFrame({"name": names, "city": [f"Town {i}" for i in range(38)] + ["Pune"] * 2})
    out, rep = value_validators.validate_values(people, today=today)
    check("21. two people with similar names stay two", len(out) == 40 and [e["rule"] for e in rep["reported"]] == ["near_duplicate_rows"] and not rep["entries"], rep["reported"])
    gender = pd.DataFrame({"team": [f"T{i}" for i in range(38)] + ["X", "X"], "gender": ["Male", "Female"] * 20})
    check("21. rows that differ in Male and Female stay two", len(value_validators.validate_values(gender, today=today)[0]) == 40)
    stock = pd.DataFrame({"stock_change": [float(i % 9 + 1) for i in range(39)] + [-4.0], "unit_price": [50.5] * 39 + [-50.5]})
    out, rep = value_validators.validate_values(stock, today=today)
    check("22. a stock movement and a credit note stay", out.equals(stock) and {e["column"] for e in rep["reported"]} == {"stock_change", "unit_price"}, rep["reported"])
    visits = pd.DataFrame({"appointment_date": pd.to_datetime(["2026-05-01"] * 39 + ["2027-02-03"])})
    a = value_validators.validate_values(visits, today=today)[0]
    b = value_validators.validate_values(visits, today=dt.date(2027, 2, 4))[0]
    check("23. the same file gives one result, whatever day it is", a.equals(visits) and b.equals(visits))
    deals = pd.DataFrame({"size": [f"{i % 7 + 1} M" for i in range(20)] + ["3 MM", "4 MM"]})
    out, rep = value_validators.validate_values(deals, today=today)
    check("24. millions are not metres", out.equals(deals) and not rep["entries"], listed(out["size"])[-2:])
    growth = pd.DataFrame({"growth_rate": [0.05 + (i % 30) / 100 for i in range(40)] + [2.0]})
    out, rep = value_validators.validate_values(growth, today=today)
    check("25. growth of 200% stays, and is reported", out.equals(growth) and rep["reported"] and all(e["column"] == "growth_rate" for e in rep["reported"]), rep["reported"])
    orders = pd.DataFrame({"qty": [float(i % 5 + 1) for i in range(60)] + [2.0, 2.0], "price": [100.0 + i for i in range(60)] + [100.0, 100.0]})
    orders["amount"] = orders.qty * orders.price
    orders.loc[60, "amount"], orders.loc[61, "amount"] = 180.0, float("nan")
    near = []
    out, filled = fill_derived(orders, near)
    check("26. a rule that one row breaks fills nothing", math.isnan(out["amount"][61]) and not filled and near and "not on all" in near[0]["reason"], (out["amount"][61], near))
    whole = orders.drop(index=60)
    check("26. ... one that holds on every row still does", fill_derived(whole)[0]["amount"][61] == 200.0)

    print("\n== 3c: when something breaks ==")
    real = value_validators._RULES
    value_validators._RULES = tuple((c, r, (lambda *a: 1 / 0) if c == "units" else f) for c, r, f in real)
    try:
        _, rep = value_validators.validate_values(deals, today=today)
    finally:
        value_validators._RULES = real
    check("27. a rule that crashes is named, not taken for 'nothing found'", rep["failed"] == ["units"] and any(f.result == findings.FAILED for f in rep["findings"]), rep["failed"])
    check("27. ... and every rule has a result", {f.rule for f in rep["findings"]} == {c for c, _, _ in real}, {f.rule for f in rep["findings"]})
    t, log, _ = app("Amount,amount\n1,10\n2,20\n")
    check("29. Amount and amount are two columns, and it is said", list(t.columns) == ["amount", "amount_2"] and any("same name" in x for x in log), (list(t.columns), log))
    big = b"Report of March\n\nid,name,amount\n" + b"".join(b"%d,somebody with a long name to fill the file,%d.5\n" % (i, i) for i in range(1, 105000))
    raw = read_tabular_file(big, "big.csv")
    check("30. a file over 5 MB: it is said that its structure was not checked", len(big) > 5 * 1024 * 1024 and any("not looked for" in x for x in raw.attrs.get("reader_notes", []))
          and [f.result for f in findings.of(raw)] == ["skipped"], raw.attrs.keys())
    t, log, _ = app("a,b\n0,2,\n1,4,\n2,6,\n")
    check("... and a comma at the end of every line but the first adds no column", list(t.columns) == ["a", "b"] and listed(t["a"]) == [0, 1, 2], t.to_dict("list"))
    t, log, _ = app("a,b\n1,2,9\n3,4,8\n5,6,7\n")
    check("a header with one name too few does not move the values under the wrong names", t.shape[1] == 3 and listed(t["a"]) == [1, 3, 5] and listed(t["b"]) == [2, 4, 6], t.to_dict("list"))

    print("\n== 3d: what was right stays right ==")
    for values in (["$100", "S$100", "A$100"], ["$100", "A$100", "$50"], ["$100", "USD 100", "$50"], ["¥100", "CNY 100", "JPY 100"], ["₹100", "$100", "₹50"]):
        t, log, _ = column("amount", *values)
        check(f"{values} stays text, and the log does not say that all is clean", listed(t["amount"]) == values and said(log, "amount"), (listed(t["amount"]), log))
    t, _, _ = column("amount", "₹1,20,000", "₹12,34,567.50", "₹(1,200)", "₹95")
    check("lakh grouping and negatives are read", listed(t["amount"]) == [120000.0, 1234567.5, -1200.0, 95.0], listed(t["amount"]))
    t, _, _ = column("amount", "1,200,000", "(1,200)", "300-", "1 200", "1'300")
    check("million grouping, spaces and apostrophes too", listed(t["amount"]) == [1200000.0, -1200.0, -300.0, 1200.0, 1300.0], listed(t["amount"]))
    t, _, _ = column("country", "NA", "IN", "US", "NA")
    check("the country code NA is kept", listed(t["country"]) == ["NA", "IN", "US", "NA"], listed(t["country"]))
    t, _, _ = column("sold", "01/13/2026", "03/04/2026")
    check("one date that shows the order decides for the column", [str(v)[:10] for v in t["sold"]] == ["2026-01-13", "2026-03-04"], listed(t["sold"]))
    t, log, found = column("city", "Pune", "Delhi", "Agra")
    check("a clean file is called clean, and nothing waits", log == ["✓ No issues detected — dataset looks clean"] and not waits(found), (log, found))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
