"""
clean_answers.py - does cleaning make answers right, and is a wrong answer ever given without a notice? (section 16 of docs/design/cleaning-engine.md)

    python -m evaluation.clean_answers [--variants raw,app]       the dev split; clean_score --frozen has the other one

40 fixed questions, written as closed query plans, so no model takes part: sums, averages, counts, groups, months and the largest five. The true
answer is computed from the clean table of the benchmark. The same plan then runs on the table that each way of cleaning gives:

    right       the same rows and figures
    refused     the plan does not fit the table (a column of text cannot be added up): no figure is shown
    noticed     another answer, and a line beside it says that a point is open on a column it uses, or on whole rows
    silent      another answer, and nothing beside it. The goal is 0
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import statistics
import sys
from typing import Callable, Optional

from evaluation import clean_bench as cb

_s = lambda agg, column, name="v": {"agg": agg, "column": column, "as": name}
_g = lambda *names: [{"column": n} for n in names]
_top = lambda n=5: {"order_by": [{"by": "v", "dir": "desc"}], "limit": n}
_f = lambda column, op, value=None: {"column": column, "op": op, **({} if value is None else {"value": value})}


def _plan(select, filters=(), group=(), **more) -> dict:
    return {"version": 1, "select": [*_g(*group), *select], "filters": list(filters), "group_by": list(group), **more}


PLANS = {
    "orders": [
        ("total amount", _plan([_s("sum", "amount")])), ("average amount", _plan([_s("avg", "amount")])), ("orders", _plan([_s("count", "*")])), ("items sold", _plan([_s("sum", "quantity")])),
        ("largest unit price", _plan([_s("max", "unit_price")])), ("average discount", _plan([_s("avg", "discount")])), ("customers", _plan([_s("count_distinct", "customer_id")])),
        ("amount by region", _plan([_s("sum", "amount")], group=["region"])), ("orders by category", _plan([_s("count", "*")], group=["category"])), ("amount by status", _plan([_s("sum", "amount")], group=["status"])),
        ("amount in 2024", _plan([_s("sum", "amount")], [_f("order_date", "between", ["2024-01-01", "2024-12-31"])])), ("orders in March 2025", _plan([_s("count", "*")], [_f("order_date", "between", ["2025-03-01", "2025-03-31"])])),
        ("orders without notes", _plan([_s("count", "*")], [_f("notes", "is_null")])), ("the five customers with the highest amount", _plan([_s("sum", "amount")], group=["customer"], **_top())),
        ("cancelled orders", _plan([_s("count", "*")], [_f("status", "=", "Cancelled")])), ("last order", _plan([_s("max", "order_date")]))],
    "staff": [
        ("people", _plan([_s("count", "*")])), ("payroll", _plan([_s("sum", "salary")])), ("average salary", _plan([_s("avg", "salary")])), ("median salary", _plan([_s("median", "salary")])),
        ("average rating", _plan([_s("avg", "rating")])), ("salary by department", _plan([_s("sum", "salary")], group=["department"])), ("people by department", _plan([_s("count", "*")], group=["department"])),
        ("people who left", _plan([_s("count", "end_date")])), ("started in 2020", _plan([_s("count", "*")], [_f("start_date", "between", ["2020-01-01", "2020-12-31"])])), ("highest salary", _plan([_s("max", "salary")])),
        ("average rating by department", _plan([_s("avg", "rating")], group=["department"])), ("salary above 100,000", _plan([_s("count", "*")], [_f("salary", ">", 100000)]))],
    "inventory": [
        ("things on hand", _plan([_s("sum", "on_hand")])), ("average cost", _plan([_s("avg", "unit_cost")])), ("items", _plan([_s("count", "*")])), ("on hand by warehouse", _plan([_s("sum", "on_hand")], group=["warehouse"])),
        ("the five items with most on hand", _plan([_s("sum", "on_hand")], group=["item"], **_top())), ("largest cost", _plan([_s("max", "unit_cost")])), ("total weight", _plan([_s("sum", 0)])), ("average of the second measure", _plan([_s("avg", 1)])),
        ("below the reorder level", _plan([_s("count", "*")], [_f("on_hand", "<", 20)])), ("warehouses", _plan([_s("count_distinct", "warehouse")])), ("cost by warehouse", _plan([_s("avg", "unit_cost")], group=["warehouse"])), ("last count", _plan([_s("max", "last_counted")]))],
}
MOST_ROWS = 6000                # the largest tables add time, not another kind of mistake


def cases(split: str) -> list:
    """[(id, family, the file, the clean table, the names of the two measures of an inventory)]"""
    return [_case(s) for s in cb.specs_for("full", split) if s.n_rows <= MOST_ROWS]


def _case(spec):
    import pandas as pd
    files, doc = cb.build_case(spec)
    truth = pd.read_csv(io.BytesIO(files["truth.csv"]), dtype=str, keep_default_na=False).iloc[:, 1:]
    for c in doc["meta"]["columns"]:
        s = truth[c["name"]].where(truth[c["name"]] != "")
        if c["kind"] in ("money", "int", "pct", "unit"):
            s = pd.to_numeric(s)
        elif c["kind"] == "date":
            s = pd.to_datetime(s).astype("datetime64[ns]")
        elif c["kind"] == "bool":
            s = s.map({"true": True, "false": False})
        truth[c["name"]] = s
    return spec.case_id, spec.family, files["data.csv"], truth, [c["name"] for c in doc["meta"]["columns"] if c["kind"] == "unit"]


def _fitted(plan: dict, measures: list) -> dict:
    """The names of the measures (weight, volume ...) differ from file to file: 0 and 1 stand for them."""
    return {**plan, "select": [{**i, "column": measures[i["column"]]} if isinstance(i.get("column"), int) else i for i in plan["select"]]}


def answer(plan: dict, table) -> Optional[list]:
    from analysis.query_plan import PlanError, PlanExecutionError, execute_plan, validate_plan
    try:
        frame = execute_plan(validate_plan(plan, table), table).frame
    except (PlanError, PlanExecutionError):
        return None
    return [tuple(r) for r in frame.itertuples(index=False, name=None)]


def _cell(v):
    import pandas as pd
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return ""
    if isinstance(v, str) or hasattr(v, "isoformat"):
        return str(v)
    return float(v)


def equal(a: list, b: list) -> bool:
    same = lambda x, y: math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-6) if isinstance(x, float) and isinstance(y, float) else x == y
    left, right = (sorted(([_cell(v) for v in r] for r in rows), key=lambda r: [str(v) for v in r]) for rows in (a, b))
    return len(left) == len(right) and all(len(p) == len(q) and all(map(same, p, q)) for p, q in zip(left, right))


def used(plan: dict) -> set:
    return {i["column"] for i in [*plan["select"], *plan["filters"]] if i.get("column") not in (None, "*")} | set(plan["group_by"])


def noticed(found, columns: set) -> bool:
    """As the app decides it (data_cleaning/notice.py): the line is strong when it touches what was used, or when a check could not run."""
    from data_cleaning import notice
    state = notice._packed(found)
    about = notice.Notice(open=tuple(notice.Open(*o) for o in state["open"]), failed=tuple(state["failed"])).about(columns)
    return bool(about and about["strong"])


def raw(data: bytes, truth):
    """1. The file as pandas reads it, without any cleaning and without any notice."""
    import pandas as pd
    table = pd.read_csv(io.BytesIO(data), on_bad_lines="skip")
    table.columns = [str(c).strip().lower().replace(" ", "_") for c in table.columns]
    return table, ()


def app(data: bytes, truth):
    """2. The app as it answers questions today."""
    from evaluation.clean_adapter_app import table
    _, out, found, _, _ = table(data)
    return out, found


def engine(data: bytes, truth):
    """3. The new pipeline with automatic fixes only."""
    from evaluation.clean_adapter_engine import cleaned
    done = cleaned(data)
    return done.frame(), done.plan.as_findings()


VARIANTS: dict[str, Callable] = {"raw": raw, "app": app, "engine": engine}


def score(split: str, variants: Optional[list] = None, all_cases: Optional[list] = None) -> dict:
    out = {}
    all_cases = cases(split) if all_cases is None else all_cases
    for name in variants or VARIANTS:
        n = {"asked": 0, "right": 0, "refused": 0, "noticed": 0, "silent": 0, "crashed": 0}
        errors, examples = [], []
        for case_id, family, data, truth, measures in all_cases:
            log = io.StringIO()
            try:
                with contextlib.redirect_stdout(log):
                    table, found = VARIANTS[name](data, truth)
            except Exception as e:  # noqa: BLE001 - a file that cannot be used gives no answer
                n["asked"] += len(PLANS[family])
                n["crashed"] += len(PLANS[family])
                examples.append((case_id, "", f"{type(e).__name__}: {e}"[:120]))
                continue
            for question, plan in PLANS[family]:
                plan = _fitted(plan, measures)
                want, got = answer(plan, truth), answer(plan, table)
                n["asked"] += 1
                if want is None:
                    raise AssertionError(f"the question does not fit the clean table: {family}, {question}")
                if got is None:
                    n["refused"] += 1
                elif equal(want, got):
                    n["right"] += 1
                else:
                    kind = "noticed" if noticed(found, used(plan)) else "silent"
                    n[kind] += 1
                    if len(want) == len(got) == 1 and len(want[0]) == 1 and isinstance(_cell(want[0][0]), float) and isinstance(_cell(got[0][0]), float) and _cell(want[0][0]):
                        errors.append(abs(_cell(got[0][0]) - _cell(want[0][0])) / abs(_cell(want[0][0])))
                    if kind == "silent":
                        examples.append((case_id, question, f"{str(got[:1])[:60]} for {str(want[:1])[:60]}"))
        shown = n["asked"] - n["refused"] - n["crashed"]
        out[name] = {**n, "wrong_share": round((n["noticed"] + n["silent"]) / shown, 4) if shown else None, "silent_share": round(n["silent"] / shown, 4) if shown else None,
                     "median_error": round(statistics.median(errors), 5) if errors else 0.0, "examples": examples}
    return out


def render(r: dict, title: str, examples: bool) -> str:
    lines = [f"== answers: 40 questions @ {title} ==", f"{'way':<10}{'asked':>6}{'right':>7}{'refused':>9}{'noticed':>9}{'silent':>8}{'crashed':>9}{'wrong':>8}{'silent':>8}{'median error':>14}"]
    for name, v in r.items():
        p = lambda x: "-" if x is None else f"{x:.1%}"
        lines.append(f"{name:<10}{v['asked']:>6}{v['right']:>7}{v['refused']:>9}{v['noticed']:>9}{v['silent']:>8}{v['crashed']:>9}{p(v['wrong_share']):>8}{p(v['silent_share']):>8}{v['median_error']:>13.2%}")
        if examples:
            lines += [f"    {c} | {q} | {why}" for c, q, why in v["examples"][:12]] if name != "raw" else []
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="40 fixed questions on the benchmark tables")
    ap.add_argument("--variants", default=",".join(VARIANTS))
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    r = score("dev", a.variants.split(","))
    print(render(r, "dev", True))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
