"""
test_cleaning_realworld.py — dev-set reproductions of the cleaning gaps the
held-out eval exposed (eval_data/heldout/). Deliberately uses DIFFERENT data
from the held-out files, so these fixes are tested on the general problem,
not tuned to the held-out answers.

Run: python -m tests.data_cleaning.test_cleaning_realworld
"""
import sys

import numpy as np
import pandas as pd

from data_cleaning.cleaning import rule_based_clean

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


print("PART 1 — mixed currency formats in one column")
df = pd.DataFrame({
    "order_no": ["A1", "A2", "A3", "A4", "A5", "A6"],
    "fee": ["₹1,20,000.50", "Rs 2,500", "INR 300", "1500", "(₹2,000)", "Rs. 75.25"],
})
c, log = rule_based_clean(df)
check("money column becomes numeric", pd.api.types.is_numeric_dtype(c["fee"]), str(c["fee"].tolist()))
check("lakh separators parsed (₹1,20,000.50 → 120000.5)", c["fee"].iloc[0] == 120000.5, str(c["fee"].iloc[0]))
check("Rs / INR prefixes stripped", list(c["fee"].iloc[1:4]) == [2500, 300, 1500], str(c["fee"].tolist()))
check("accounting negative (₹2,000) → -2000", c["fee"].iloc[4] == -2000, str(c["fee"].iloc[4]))
check("sum is right", abs(c["fee"].sum() - (120000.5 + 2500 + 300 + 1500 - 2000 + 75.25)) < 1e-6)

print("\nPART 2 — total rows are excluded")
df = pd.DataFrame({"branch": ["Pune", "Nagpur", "Nashik", "Grand Total"], "sales": [10, 20, 30, 60]})
c, log = rule_based_clean(df)
check("Grand Total row removed", len(c) == 3 and c["sales"].sum() == 60, str(c.to_dict("list")))
df = pd.DataFrame({"name": ["Total Care Plan", "Basic"], "price": [10, 5]})
c, _ = rule_based_clean(df)
check("a real value that merely contains 'Total' is kept", len(c) == 2)

print("\nPART 3 — spelling variants merge, distinct values don't")
df = pd.DataFrame({
    "city": ["Pune", "pune", "PUNE ", "Mumbai", "Mumbai", "mumbai", "Pu.", "Delhi", "Delhi", "Delhi"],
    "tier": ["Gold", "gold", "Silver", "Silver", "Gold", "GOLD", "Silver", "Bronze", "Bronze", "Gold"],
    "units": range(10),
})
c, log = rule_based_clean(df)
check("case/space variants merged", set(c["city"]) == {"Pune", "Mumbai", "Delhi", "Pu."}, str(sorted(set(c["city"]))))
# Accepted design, proof 20: "S." may be Support as well as Sales, so an abbreviation is never joined with a longer word.
check("a dotted abbreviation stays what it is ('Pu.' is not taken for 'Pune')", (c["city"] == "Pune").sum() == 3 and c["city"].iloc[6] == "Pu.")
check("tier variants merged", set(c["tier"]) == {"Gold", "Silver", "Bronze"}, str(set(c["tier"])))
df = pd.DataFrame({"city": ["M.", "Mumbai", "Mysuru", "Mumbai", "Mysuru", "Delhi"]})
c, _ = rule_based_clean(df)
check("ambiguous abbreviation ('M.' could be Mumbai or Mysuru) left alone", "M." in set(c["city"]))
df = pd.DataFrame({"note": [f"customer said {i} things" for i in range(40)]})
c, _ = rule_based_clean(df)
check("free text is not treated as a category", c["note"].nunique() == 40)

print("\nPART 4 — mixed date formats")
df = pd.DataFrame({"shipped": ["2025-11-02", "14 Dec 2025", "2025/12/31", "Jan 5, 2026", "2026-01-20"]})
c, log = rule_based_clean(df)
check("column becomes datetime", pd.api.types.is_datetime64_any_dtype(c["shipped"]), str(c["shipped"].tolist()))
check("every format parsed", c["shipped"].notna().all() and c["shipped"].dt.year.tolist() == [2025, 2025, 2025, 2026, 2026])
df = pd.DataFrame({"code": ["AX-12", "BX-99", "CX-07", "DX-31"]})
c, _ = rule_based_clean(df)
check("codes are not mistaken for dates", not pd.api.types.is_datetime64_any_dtype(c["code"]))

print("\nPART 5 — percentages keep their unit")
df = pd.DataFrame({"margin": ["12%", "8%", "15%", "5%"]})
c, _ = rule_based_clean(df)
check("12% → 12 (percent points, not 0.12)", c["margin"].tolist() == [12, 8, 15, 5], str(c["margin"].tolist()))

print("\nPART 6 — missing values are not invented")
df = pd.DataFrame({"days": [10.0, None, 30.0, None], "owner": ["Asha", "Ravi", None, "Asha"]})
c, log = rule_based_clean(df)
check("blank numbers stay blank (no median fill)", int(c["days"].isna().sum()) == 2, str(c["days"].tolist()))
check("blank text stays blank (no 'Unknown')", int(c["owner"].isna().sum()) == 1 and "Unknown" not in set(c["owner"].dropna()))
check("log says where the blanks are", any("missing value" in l for l in log))

print("\nPART 7 — repeated records")
df = pd.DataFrame({
    "claim_id": ["C1", "C2", "C3", "C2", "C4"],
    "dept": ["Finance", "Legal", "Ops", "LEGAL", "Ops"],
    "kind": ["Taxi", "Hotel", "Meals", None, "Taxi"],
    "amount": ["100", "250", "40", "250", "60"],
})
c, log = rule_based_clean(df)
# Accepted design, proof 14 and answer 14: rows with one key are never joined alone. They are kept and said.
check("same claim submitted twice (a blank cell differs) stays as two rows", len(c) == 5 and (c["claim_id"] == "C2").sum() == 2, str(c.to_dict("list")))
check("... and the log says so", any("'claim_id'" in l and "KEPT" in l for l in log), str(log))
check("both copies are unchanged", c.loc[c["claim_id"] == "C2", "kind"].iloc[0] == "Hotel" and pd.isna(c.loc[c["claim_id"] == "C2", "kind"].iloc[1]))
df = pd.DataFrame({"employee_id": [7, 7, 8], "amount": [10, 20, 30]})
c, _ = rule_based_clean(df)
check("a non-unique ID (one employee, many claims) never triggers removal", len(c) == 3)
df = pd.DataFrame({"claim_id": ["C1", "C1"], "amount": ["100", "999"]})
c, _ = rule_based_clean(df)
check("same ID with conflicting values is NOT silently dropped", len(c) == 2)

print("\nPART 8 — one date convention per column (found in review)")
d = pd.DataFrame({"inv": list("ABCD"), "billed": ["04/02/2025", "11/02/2025", "28/02/2025", "03/03/2025"]})
c, log = rule_based_clean(d)
check("DD/MM column is read day-first for EVERY value",
      [str(x)[:10] for x in c["billed"]] == ["2025-02-04", "2025-02-11", "2025-02-28", "2025-03-03"], str(c["billed"].tolist()))
d = pd.DataFrame({"inv": list("ABC"), "billed": ["02/04/2025", "02/28/2025", "03/03/2025"]})
c, _ = rule_based_clean(d)
check("MM/DD column is read month-first for EVERY value",
      [str(x)[:10] for x in c["billed"]] == ["2025-02-04", "2025-02-28", "2025-03-03"], str(c["billed"].tolist()))
d = pd.DataFrame({"inv": list("AB"), "billed": ["04/02/2025", "11/02/2025"]})
c, log = rule_based_clean(d)
# Accepted design, answer 2: when both orders are possible the column stays text until somebody says which one it is.
check("a fully ambiguous column is not guessed: it stays text AND is flagged", c["billed"].tolist() == ["04/02/2025", "11/02/2025"]
      and any("'billed'" in l and "not guessed" in l for l in log), str((c["billed"].tolist(), log)))
d = pd.DataFrame({"inv": list("ABC"), "billed": ["28/02/2025", "02/28/2025", "01/01/2025"]})
c, log = rule_based_clean(d)
check("a column mixing both conventions is left as text and flagged",
      not pd.api.types.is_datetime64_any_dtype(c["billed"]) and any("mixes day-first" in l for l in log))

print("\nPART 9 — duplicates are kept and reported unless removal is requested")
t = pd.DataFrame({"sku": ["S1", "S1", "S2"], "qty": [2, 2, 1], "price": [50, 50, 80]})
c, log = rule_based_clean(t)
check("identical sales rows are kept (revenue unchanged)", (c.qty * c.price).sum() == 280, str(c.to_dict("list")))
check("and reported", any("exact copies" in l for l in log), str(log))
c, _ = rule_based_clean(t, drop_exact_duplicates=True)
check("removed when explicitly requested", len(c) == 2)

print("\nPART 10 — mixed currencies and non-numeric values are flagged, not hidden")
m = pd.DataFrame({"id": list("ABCD"), "fee": ["₹500", "€500", "₹250", "€100"]})
c, log = rule_based_clean(m)
check("mixed ₹/€ column is not converted to one number column", not pd.api.types.is_numeric_dtype(c["fee"]))
check("and its values are untouched (no '€500' rewritten as '₹500')", c["fee"].tolist() == ["₹500", "€500", "₹250", "€100"], str(c["fee"].tolist()))
check("and a warning names the currencies", any("mixes currencies" in l for l in log), str(log))
p = pd.DataFrame({"id": list("ABCDEFGHIJ"), "paid": ["10", "20", "30", "40", "50", "60", "70", "80", "on hold", "N/A"]})
c, log = rule_based_clean(p)
check("'on hold' keeps its text in a side column", "paid_original" in c.columns and c["paid_original"].iloc[8] == "on hold", str(c.columns.tolist()))
check("a real blank marker ('N/A') is NOT copied to the side column", pd.isna(c["paid_original"].iloc[9]))
check("the log names the non-numeric value", any("on hold" in l for l in log), str(log))

print()
if FAIL:
    print(f"DONE — {len(FAIL)} FAILURE(S): {FAIL}")
    sys.exit(1)
print("DONE — all checks passed.")
