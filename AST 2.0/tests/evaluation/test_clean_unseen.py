"""
test_clean_unseen.py - does the scorer of the unseen test set (evaluation/clean_unseen.py) say what is true? Tried with small tables whose scores are known.
It holds no score of the set itself: that was measured once and is in docs/build-report-cleaning.md.
Run: python -m tests.evaluation.test_clean_unseen
"""
import contextlib
import io
import json
import os
import tempfile

from evaluation import clean_unseen as cu

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def case(group, kind, shown, truth, marked):
    return {"id": f"{group}-{kind}", "group": group, "kind": kind, "form": "by hand", "header": ["no", "what"], "rows": [[f"r{i}", t] for i, t in enumerate(shown)], "column": "what", "truth": truth, "marked": marked}


def main():
    c = cu.cells
    check("the truth is right, also as another way to write the same number or yes", [c("5.0", "5", "x", False), c("True", "true", "Y", False), c("", "", "n/a", False)] == ["right"] * 3)
    check("what is left is asked about or silent", [c("PUNE", "Pune", "PUNE", True), c("PUNE", "Pune", "PUNE", False), c("", "true", "si", False), c("1200.0", "", "1,200.00", False)] == ["asked", "silent", "silent", "silent"])
    check("any other value is wrong", [c("Delhi", "Pune", "PUNE", True), c("False", "true", "Y", True), c("7", "", "999", True)] == ["wrong"] * 3)
    towns = ["Pune", "Delhi"] * 12
    found = cu.judge(case("words", "defect", [*towns, "PUNE", "PUNE"], [*towns, "Pune", "Pune"], [24, 25]))
    check("a word that is asked about: each of its cells, and right once answered", found["now"] == {"asked": 2} and found["then"] == {"right": 2} and found["damage"] == found["damage_then"] == 0, found)
    missed = cu.judge(case("words", "defect", [*towns, "Poona"], [*towns, "Pune"], [24]))
    check("one that nobody finds is silent, before and after", missed["now"] == {"silent": 1} == missed["then"], missed)
    half = cu.judge(case("words", "defect", [*towns, "PUNE", "Poona"], [*towns, "Pune", "Pune"], [24, 25]))
    check("a question about one cell is none about another", half["now"] == {"asked": 1, "silent": 1}, half)
    clean = cu.judge(case("words", "correct", towns, towns, []))
    asked = cu.judge(case("words", "correct", [*towns, "PUNE"], [*towns, "PUNE"], []))
    check("a correct column without a question, and one with a false one", clean["questions"] == [] and asked["questions"] == ["spelling"] and asked["damage_then"] == 1, (clean, asked))
    s = cu.summary([found, missed, half, clean, asked, {"group": "words", "kind": "defect", "id": "x", "form": "", "crashed": "E"}])["words"]
    check("the sums", (s["defect"]["cases"], s["defect"]["cases_found_whole"], s["defect"]["cases_found_partly"], s["defect"]["cases_missed"], s["defect"]["crashed"], s["defect"]["cells"], s["defect"]["asked"], s["defect"]["silent"], s["defect"]["cases_right_then"],
                       s["correct"]["cases"], s["correct"]["false_questions"], s["correct"]["damage_then"]) == (4, 1, 1, 1, 1, 5, 3, 2, 1, 2, 1, 1), s)
    with tempfile.TemporaryDirectory() as d:
        path, out = os.path.join(d, "s.json"), os.path.join(d, "o.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([case("words", "defect", [*towns, "Größe, \"L\""], [*towns, "x"], [24])], f, ensure_ascii=False)
        with contextlib.redirect_stdout(io.StringIO()):
            cu.main(["--set", path, "--json", out])
        with open(out, encoding="utf-8") as f:
            check("it reads a set and writes its result, with quotes and other letters", json.load(f)["cases"][0]["now"] == {"silent": 1})
    print(f"\n{'ALL PASSED' if not FAIL else 'FAILED: ' + ', '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
