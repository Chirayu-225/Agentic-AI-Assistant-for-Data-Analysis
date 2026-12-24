"""
clean_unseen.py - a test set for the three weak spots that was made by somebody who did not know the cleaning.

    python -m evaluation.clean_unseen [--set FILE] [--json FILE]

A separate agent made eval_data/clean_unseen/cases.json with nothing but a description of the three kinds of mistake: it saw no code, no list of words and
no other benchmark file. This scorer was written before anybody had looked at the set. It was run once, and nothing was changed because of the result
(docs/build-report-cleaning.md). Whoever changes the rules after having read the forms needs another set: this one is no blind test any more.

Each marked cell is judged by itself, first as the table is without any answer, and then after a person said yes to every question about the column:
    right     the cell is the truth
    asked     it is as it was (or blank), and an open question is about this cell
    silent    it is as it was (or blank), and nothing says so
    wrong     it has a value that is neither the truth nor the one from the file
For a correct column: any question about it is a false one, and any cell with another value is damage.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from evaluation.clean_look import same

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SET = os.path.join(HERE, "eval_data", "clean_unseen", "cases.json")
ROUNDS = 4                      # an answer can bring the next question


def as_csv(case: dict) -> bytes:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([case["header"], *case["rows"]])
    return out.getvalue().encode("utf-8")


def _yes(q) -> str:
    """What a person says who agrees that something is wrong."""
    keys = [c.key for c in q.choices if c.key != "keep"]
    return "blank" if "blank" in keys else keys[0] if keys else "keep"


def unchanged(value: str, shown: str) -> bool:
    """1200.5 is what "1,200.50" says, and True what "TRUE" says."""
    return same(value, shown.strip()) or same(value, shown.replace(",", "").strip()) or value in ("True", "False", "true", "false") and value.lower() == shown.strip().lower()


def cells(value: str, truth: str, shown: str, asked: bool) -> str:
    if same(value, truth) or truth in ("true", "false") and value.lower() == truth:
        return "right"
    if value == "" or unchanged(value, shown):
        return "asked" if asked else "silent"
    return "wrong"


def judge(case: dict) -> dict:
    from evaluation.clean_adapter_engine import cleaned
    from evaluation.clean_adapter_legacy import cell_text
    data, at, truth = as_csv(case), case["header"].index(case["column"]), case["truth"]
    shown, marked = [r[at] for r in case["rows"]], set(case["marked"])
    out: dict = {"id": case["id"], "group": case["group"], "kind": case["kind"], "form": case["form"]}

    def look(done) -> tuple:
        name = done.plan_names[at]
        values = dict(zip(done.result.rows.tolist(), map(cell_text, done.frame()[name])))
        return name, [values.get(i, "") for i in range(len(shown))], [q for q in done.plan.questions if q.column == name]
    try:
        done, answers = cleaned(data), {}
        name, values, questions = look(done)
        about = lambda i: any(not q.rows or i in q.rows for q in questions)
        out["questions"] = sorted(q.rule for q in questions)
        out["now"] = dict(Counter(cells(values[i], truth[i], shown[i], about(i)) for i in marked))
        out["damage"] = sum(cells(v, truth[i], shown[i], False) == "wrong" for i, v in enumerate(values) if i not in marked)
        for _ in range(ROUNDS):
            more = {q.id: _yes(q) for q in look(done)[2]}
            if not more:
                break
            answers |= more
            done = cleaned(data, answers=answers)
        values = look(done)[1]
        out["then"] = dict(Counter(cells(values[i], truth[i], shown[i], False) for i in marked))
        out["damage_then"] = sum(not same(v, truth[i]) and not unchanged(v, shown[i]) for i, v in enumerate(values) if i not in marked)
    except Exception as e:  # noqa: BLE001 - a crash is a result
        out["crashed"] = f"{type(e).__name__}: {e}"[:200]
    return out


def summary(results: list) -> dict:
    out: dict = {}
    for r in results:
        s = out.setdefault(r["group"], {"defect": Counter(), "correct": Counter()})[r["kind"]]
        s["cases"] += 1
        if "crashed" in r:
            s["crashed"] += 1
            continue
        s["damage"] += r["damage"]
        s["damage_then"] += r["damage_then"]
        if r["kind"] == "correct":
            s["false_questions"] += bool(r["questions"])
            continue
        n, found = sum(r["now"].values()), r["now"].get("right", 0) + r["now"].get("asked", 0)
        s["cells"] += n
        s.update({k: r["now"].get(k, 0) for k in ("right", "asked", "silent", "wrong")})
        s.update({f"{k}_then": v for k, v in r["then"].items()})
        s["cases_found_whole" if found == n else "cases_found_partly" if found else "cases_missed"] += 1
        s["cases_right_then"] += r["then"].get("right", 0) == n
    return {g: {k: dict(v) for k, v in s.items()} for g, s in out.items()}


def render(results: list) -> str:
    lines = [f"{'':<9}{'cases':>6}{'whole':>7}{'partly':>8}{'missed':>8}   | {'cells':>6}{'right':>7}{'asked':>7}{'silent':>8}{'wrong':>7}   | answered: {'cases right':>11}{'cells wrong':>13}   | other cells changed: {'now':>4}{'answered':>10}   | correct: {'cases':>5}{'asked':>7}{'changed':>9}{'answered':>10}"]
    for g, s in summary(results).items():
        d, c = Counter(s["defect"]), Counter(s["correct"])
        lines.append(f"{g:<9}{d['cases']:>6}{d['cases_found_whole']:>7}{d['cases_found_partly']:>8}{d['cases_missed']:>8}   | {d['cells']:>6}{d['right']:>7}{d['asked']:>7}{d['silent']:>8}{d['wrong']:>7}   |           "
                     f"{d['cases_right_then']:>11}{d['wrong_then']:>13}   |                      {d['damage']:>4}{d['damage_then']:>10}   |          {c['cases']:>5}{c['false_questions']:>7}{c['damage']:>9}{c['damage_then']:>10}")
    crashed = [r for r in results if "crashed" in r]
    return "\n".join([*lines, f"crashed: {len(crashed)}", *(f"  {r['id']}: {r['crashed']}" for r in crashed[:5])])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The unseen test set for words, yes and no, and stand-ins for missing")
    ap.add_argument("--set", default=SET)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    with open(a.set, encoding="utf-8") as f:
        every = json.load(f)
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(judge, every, chunksize=8))
    print(render(results))
    if a.json:
        with open(a.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"summary": summary(results), "cases": results}, f, indent=1, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
