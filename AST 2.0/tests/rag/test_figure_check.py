"""
test_figure_check.py - every number in a document answer is looked up in the passages it cites.

  * the same figure written another way is found; a converted, rounded or rescaled one is not (thousands against millions)
  * the unit is part of the figure: %, the scale word and the currency
  * each line is compared with the passages that line cites, not with the whole document
  * the instruction to copy figures exactly is in both prompts, and the check travels with answers and insights
  * a failing check never costs the user the answer

Run from the "AST 2.0" folder:   python -m tests.rag.test_figure_check     (no model, no network)
"""
import contextlib
import types

from rag.figure_check import check_figures

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


REPORT = ("[Page 7]\nRevenue was 61,300 (USD thousands) in FY2025, up 12% from 54,700 (USD thousands). Headcount was 412. "
          "Marketing cost $4.5 million. The change was -5%. Three sites closed.")
TABLE = "Segment results (USD millions)\nRetail 61.3  Wholesale 20.1\nMargin (%) 14.2 9.8"


def look(answer, *passages):
    return check_figures(answer, [{"passage": i, "text": t} for i, t in enumerate(passages or (REPORT,), start=1)])


def main():
    print("== found ==")
    for answer in [
        "Revenue was 61,300 (USD thousands) [Passage 1].", "Revenue was 61300 thousand USD [Passage 1].",
        "In USD thousands, revenue rose to 61,300 from 54,700 [Passage 1].", "Revenue rose 12 percent [Passage 1].",
        "Marketing cost $4.5M [Passage 1].", "- **Headcount:** 412 people [Passage 1]", "It fell 5% [Passage 1].",
        "3 sites closed [Passage 1].", "1. Headcount was 412 [Passage 1]",
    ]:
        check(answer, look(answer) == {"status": "found", "missing": []}, look(answer))
    check("a unit in the table's heading counts", look("Retail made 61.3 million at a 14.2% margin [Passage 1].", TABLE)["status"] == "found")
    check("an ISO date and a written one", look("Due 1 November 2024 [Passage 1].", "Due 2024-11-01")["status"] == "found")
    check("Indian grouping", look("Paid ₹1,00,000 [Passage 1].", "paid Rs. 100000 in full")["status"] == "found")
    check("a range shares its unit", look("It was 54,700 thousand [Passage 1].", "from 54,700 to 61,300 thousand")["status"] == "found")
    check("a space as the separator", look("Total 61,300 [Passage 1].", "Total 61 300")["status"] == "found")

    print("\n== not found ==")
    for answer, missing in {
        "Revenue was $61.3 M [Passage 1].": ["$61.3 M"],                       # thousands retold as millions
        "Revenue was $61.3 million [Passage 1].": ["$61.3 million"],
        "Revenue was 61,300 million [Passage 1].": ["61,300 million"],         # the right number on the wrong scale
        "Revenue was $61,300 [Passage 1].": ["$61,300"],                       # the scale left out
        "Revenue rose 12 [Passage 1].": ["12"],                                # the % left out
        "Headcount was 412% [Passage 1].": ["412%"],
        "Headcount was 412 million [Passage 1].": ["412 million"],             # another number's "million" is no excuse
        "Marketing cost €4.5 million [Passage 1].": ["€4.5 million"],
        "Headcount was 412, or 413 with contractors [Passage 1].": ["413"],
        "Revenue grew by 6,600 (USD thousands) [Passage 1].": ["6,600 (USD thousands)"],    # worked out, not copied
        "It is on page 7 [Passage 1].": ["7"],                                 # the page mark is ours, not the document's
    }.items():
        got = look(answer)
        check(answer, got == {"status": "missing", "missing": missing}, got)
    check("61.3 million from a table with no unit", look("Retail made 61.3 million [Passage 1].", "Retail 61.3")["status"] == "missing")
    check("a figure named twice is listed once", look("It was 99 [Passage 1].\n- 99 again [Passage 1]")["missing"] == ["99"])

    print("\n== which passage ==")
    got = look("- Headcount was 412 [Passage 2]\n- Margin was 14.2% [Passage 2]", REPORT, TABLE)
    check("a figure from another passage than the cited one", got["missing"] == ["412"], got)
    check("two cited passages are both searched", look("412 people, 14.2% margin [Passage 1, 2]", REPORT, TABLE)["status"] == "found")
    check("a range of passages", look("412 people, 14.2% margin [Passages 1-2]", REPORT, TABLE)["status"] == "found")
    check("a line without a citation uses the answer's other ones", look("Headcount: 412.\n- closed sites [Passage 1]")["status"] == "found")

    print("\n== nothing to say ==")
    for label, answer in {"no number": "Costs rose [Passage 1].", "no citation": "Headcount was 412.", "a citation of nothing": "412 [Passage 9]",
                          "names like Q4, FY2025 and A4": "In Q4 of FY2025 it was printed on A4 [Passage 1].", "empty": ""}.items():
        check(label, look(answer) is None, look(answer))

    print("\n== in the product ==")
    from rag import rag_engine as engine, rag_service
    for name, prompt in {"answers": engine.build_rag_prompt("q", ["p"], "d"), "insights": engine.build_insight_extraction_prompt(["p"], "d")}.items():
        check(f"{name}: the prompt asks for exact figures", '"61,300 (USD thousands)", not "$61.3 M"' in prompt and "Never convert, round, rescale" in prompt)
    engine.retrieve_with_scores = lambda *a, **k: [(REPORT, 0.1)]
    engine.open_collection = lambda d, owner: contextlib.nullcontext(types.SimpleNamespace(get=lambda include: {"documents": [REPORT]}))
    engine.llm_chat_call = lambda *a, **k: "Revenue was $61.3 M [Passage 1]."
    a, i = rag_service.answer_question("d", "q", "n", "u"), rag_service.get_insights("d", "n", "u")
    want = {"status": "missing", "missing": ["$61.3 M"]}
    check("the answer is shown, with its figure check", a["success"] and a["answer"].startswith("Revenue") and a["figureCheck"] == want, a)
    check("insights too", i["success"] and i["figureCheck"] == want, i)
    from rag import figure_check
    figure_check.check_figures = lambda *a: 1 / 0
    a = rag_service.answer_question("d", "q", "n", "u")
    check("a failing check leaves the answer alone", a["success"] and a["figureCheck"] is None, a)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
