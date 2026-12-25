"""
test_report_counts.py - the cleaning report names columns and counts, and says only what that step did.

  * every cleaning action names its column(s) and a row count ("dropped 1 fully-empty column" names the column)
  * a missing-values action says only what that step did, never "nothing was filled in"
  * after "Fill with Unknown" the blanks left are counted again, column by column

Run: python -m tests.data_cleaning.test_report_counts       (no model)
"""
import contextlib
import io
import os
from types import SimpleNamespace

import numpy as np
import pandas as pd

FAIL = []
CITIES = [("Pune", "MH"), ("Mumbai", "MH"), ("Nagpur", "MH"), ("Austin", "TX"), ("Dallas", "TX"), ("Houston", "TX"),
          ("Fresno", "CA"), ("Oakland", "CA"), ("Denver", "CO"), ("Boulder", "CO"), ("Tampa", "FL"), ("Miami", "FL"),
          ("Reno", "NV"), ("Salem", "OR"), ("Boise", "ID"), ("Akron", "OH"), ("Dayton", "OH"), ("Tucson", "AZ"),
          ("Mesa", "AZ"), ("Provo", "UT")]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def messy_orders() -> bytes:
    rng = np.random.default_rng(7)
    n = 200
    ci = [i % 20 for i in range(n)]
    q = rng.integers(1, 12, n)
    p = rng.choice([19.99, 45.5, 120.0, 250.0, 9.75], n)
    df = pd.DataFrame({
        "order_id": [f"ORD-{i:05d}" for i in range(1, n + 1)],
        "order_date": (pd.Timestamp("2025-01-01") + pd.to_timedelta(rng.integers(0, 600, n), unit="D")).strftime("%Y-%m-%d"),
        "city": [CITIES[c][0] for c in ci], "state": [CITIES[c][1] for c in ci],
        "quantity": q, "unit_price": p, "amount": np.round(q * p, 2),
        "discount_pct": rng.choice([0.0, 0.05, 0.1, 0.15], n), "notes": [None] * n,
    })
    blank_state = [i for c in range(20) for i in [j for j in range(n) if ci[j] == c][:2]]
    df.loc[blank_state, "state"] = None                                 # 40 blanks that 'city' proves
    df.loc[range(3, n, 10), "amount"] = None                            # 20 blanks quantity x unit_price proves
    df.loc[range(0, 60, 2), "discount_pct"] = rng.choice([5, 10, 15], 30)
    df.loc[[7, 33, 71, 102, 150, 188], "order_date"] = "2099-05-01"     # 6 future dates
    df["weight"] = [f"{2 + i % 7}.5 kg" for i in range(n)]
    df.loc[range(0, 24, 4), "weight"] = "2500 g"                        # 6 weights in another unit
    buf = io.BytesIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


def main():
    from analysis.profile_service import get_cleaning_report
    from storage import cache_layer, session_cache

    os.environ.pop("CACHE_ENABLED", None)
    cache_layer.clear_all()
    session_cache.clear()
    data = messy_orders()

    # ── the cleaning report ──────────────────────────────────────────────────
    with contextlib.redirect_stdout(io.StringIO()):
        clean = get_cleaning_report(data, "orders.csv")
    actions = clean.get("actions") or []
    check("cleaning: one action per log line", len(actions) == len(clean["log"]), f"{len(actions)} vs {len(clean['log'])}")
    dropped = [a for a in actions if a["text"].startswith("dropped")]
    check("cleaning: the dropped empty column is named", dropped and dropped[0]["columns"] == ["notes"], str(dropped))
    check("cleaning: ... with its row count", dropped and dropped[0]["rows"] == 200, str(dropped))
    check("cleaning: every action names a column or is about whole rows, and has a row count where one exists",
          all((a["columns"] or a["text"]) and (a["rows"] is not None or not a["columns"]) for a in actions), str(actions))
    missing = {a["columns"][0]: a["rows"] for a in actions if a.get("kind") == "missing"}
    check("cleaning: 'state' has 40 blanks after the cleaning step", missing.get("state") == 40, str(missing))
    check("cleaning: no action claims nothing was filled in",
          not any("nothing was filled" in a["text"] for a in actions), str([a["text"] for a in actions]))
    check("cleaning: the frozen log text itself is unchanged", any("nothing was filled in" in l for l in clean["log"]))

    # ── a number in a sentence that is no count ──────────────────────────────
    session_cache.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        few = get_cleaning_report(b'code,price\n00123,"12,50"\n00456,"8,90"\n', "small.csv")
    price = [a for a in few["actions"] if a["columns"] == ["price"]]
    check("cleaning: the example (12,50) in a sentence is not taken for 1,250 rows", price and all(a["rows"] == 2 for a in price), str(price))
    from data_cleaning.clean_actions import _count
    told = {"3 value(s) in 'day' aren't dates": 3, "Removed 1,204 exact duplicate row(s), as requested": 1204, "Excluded 2 total/summary row(s)": 2, "Replaced 7 sentinel string null(s) in 'x'": 7,
            "'price' was left as text: its numbers can be thousands (1,200) or decimals (1.2)": None, "'price' use both 12.50 and 12,50": None}
    check("cleaning: a count is a number of rows, values or cells", all(_count(t) == n for t, n in told.items()), str({t: _count(t) for t in told}))

    # ── after "Fill with Unknown" ────────────────────────────────────────────
    from data_cleaning.fill_service import run_fill

    session_cache.clear()
    buf = io.BytesIO()
    pd.DataFrame({"order": range(30), "segment": [None] * 7 + ["a", "b"] * 11 + ["a"]}).to_csv(buf, index=False)
    with contextlib.redirect_stdout(io.StringIO()):
        done = run_fill(buf.getvalue(), "seg.csv", "s-fill", "local://seg", unknown_columns=["segment"])
    by_col = {}
    for f in done["filled"]:
        by_col[f["column"]] = by_col.get(f["column"], 0) + f["count"]
    left = done.get("missingAfter") or {}
    check("fill: 7 blanks labelled \"Unknown\" and none left in that column",
          by_col.get("segment") == 7 and left.get("segment") == 0, str((by_col, left)))
    check("fill: the per-column counts add up to the table's null count",
          sum(left.values()) == done["after"]["nullValues"], str((left, done["after"])))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
