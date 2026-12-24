"""
test_report_counts.py - the cleaning report and the Data Quality Agent report agree, and both name columns and counts.

The contradiction this guards against: the agent said "40 missing values filled from other rows that prove the value"
while the cleaning report still said 'state' had 40 missing values "nothing was filled in". Both were counted at
different steps: the cleaning step leaves the blanks, then the agent fills them from 'city'. The agent's count is
true; the cleaning report's wording went stale. Now:
  * every cleaning action names its column(s) and a row count ("dropped 1 fully-empty column" names the column)
  * a missing-values action says only what that step did, never "nothing was filled in"
  * the agent returns the blanks left per column in its final table, and its own summary (counts, one row per column,
    flag columns, details), so the two reports can show counts after cleaning
  * cleaning blanks - agent fills = blanks left, column by column
  * "saved as a new version" is said once

Run: python -m tests.data_cleaning.test_report_counts       (no model: the model and the sandbox are stubs)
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
    from data_cleaning import cleaning_agent
    from execution import sandbox_limits
    from llm import llm_provider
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

    # ── the agent report ─────────────────────────────────────────────────────
    def fake(prompt, temperature=0.1, primary="", session_id="", max_tokens=2048):
        if "Defects to fix" in prompt:
            return "REASONING:\n- state: checked\n```python\ncleaned_df = df.copy()\n```"
        return "COLUMN: state\nTYPE: missing_values\nEVIDENCE: blanks\nACTION: look\n"
    llm_provider.llm_with_fallback = fake
    sandbox_limits.run_sandboxed = lambda code, d, include_charts=False, timeout_seconds=20, **k: SimpleNamespace(
        success=True, produced=True, value=d.assign(amount_was_blank=d["amount"].isna()), error=None)
    with contextlib.redirect_stdout(io.StringIO()):
        agent = cleaning_agent.run_cleaning_agent(data, "orders.csv", "s", on_applied=lambda t: None)
    s = agent.get("summary") or {}
    after = agent.get("missingAfter") or {}
    filled = {}
    for f in agent["fill"]["filled"]:
        filled[f["column"]] = filled.get(f["column"], 0) + f["count"]

    check("agent: the summary is there", bool(s), str(agent.get("error")))
    check("agent: 'state' had 40 blanks filled from 'city' (this claim is the true one)",
          filled.get("state") == 40 and any(r["column"] == "state" and r["rows"] == 40 and "city" in r["change"]
                                             for r in s.get("columns", [])), str(s.get("columns")))
    check("agent: 'state' has no blanks left in its table", after.get("state") == 0, str(after))
    for col, n in missing.items():
        check(f"both reports agree on '{col}': {n} blank after cleaning - {filled.get(col, 0)} filled = {after.get(col)} left",
              n - filled.get(col, 0) == after.get(col), f"{n} - {filled.get(col, 0)} != {after.get(col)}")
    check("agent: the counts line adds up", s.get("filled") == agent["fill"]["totalFilled"] and s.get("repaired") == 6,
          str({k: s.get(k) for k in ("filled", "repaired")}))
    rows = {r["column"]: r for r in s.get("columns", [])}
    check("agent: weight row says 6 values read in one unit",
          rows.get("weight", {}).get("rows") == 6 and "in one unit" in rows["weight"]["change"], str(rows.get("weight")))
    # Accepted design, section 6: these two are questions now. The counts have to be as right as before, in "reported".
    said = {r["column"]: r for r in s.get("reported", [])}
    check("agent: order_date is reported with 6 future dates, and is not in the table of changes",
          said.get("order_date", {}).get("rows") == 6 and "after today" in said["order_date"]["text"] and "order_date" not in rows, str(said.get("order_date")))
    check("agent: discount_pct is reported with 30 values of another scale, and is not in the table of changes",
          said.get("discount_pct", {}).get("rows") == 30 and "100 times" in said["discount_pct"]["text"] and "discount_pct" not in rows, str(said.get("discount_pct")))
    check("agent: the flag column is listed with a meaning",
          [f["column"] for f in s.get("flags", [])] == ["amount_was_blank"] and all(f["meaning"] for f in s["flags"]),
          str(s.get("flags")))
    check("agent: the longer text (evidence, examples) is in details, not in the table",
          s.get("details") and all(len(r["change"]) < 80 for r in s["columns"]))
    check("agent: the summary says that the table is saved", s.get("saved") is True)
    check("agent: the message says so once, not twice",
          agent["message"].count("saved as a new version") == 1 and "minutes" not in agent["message"], agent["message"])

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
