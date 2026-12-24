"""
test_clean_second_attack.py - what the second attack found in recipes, first lines and the texts beside a column (docs/build-report-cleaning.md, "Second
attack"). What it found through the routes and in the database is in tests/api/test_cleaning_second_attack.py.

  * many words that were joined stay different words in the next file
  * an answer about some cells is not repeated for many more of them, nor for the opposite question
  * an answer releases only what its question was about: not another currency
  * a new sheet, a text that became a number, and few numbers of another size are said
  * a first row of data is never taken for the names without a question, and its cells never reach the AI as names
  * the text beside a private column is private

Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_clean_second_attack
"""
import random
import sys
import time
import timeit

import pandas as pd

from data_cleaning import clean_ai, clean_engine, clean_plan, clean_recipe
from security import pii_redaction, private_columns, sending
from tests.data_cleaning.test_clean_attack import FAIL, book, check, of


def decided(data, picks, name="f.csv"):
    answers = {}
    for _ in range(4):
        done = clean_engine.clean(data, name, answers)
        new = {q.id: picks[q.rule] for q in done.plan.questions if q.rule in picks}
        if not new:
            break
        answers |= new
    return clean_engine.clean(data, name, answers), answers


def after(first, picks, second, name="f.csv"):
    """-> (the first file, the second one with the recipe of the first, what is expected)"""
    one, answers = decided(first, picks, name)
    rules, expected = clean_recipe.make(one, answers)
    known = clean_plan.Known(rules, expected["columns"])
    table, known = clean_recipe._read(second, name, {}, known, None)
    return one, clean_engine.with_plan(second, "0" * 64, table, clean_plan.plan(table, {}, known=known)), expected


rules = lambda done: [q.rule for q in done.plan.questions]
carried = lambda done: [q.rule for q, _ in done.plan.carried]
values = lambda done, name: done.result.columns[name].values.tolist()


def main():
    print("== an answer from the file before ==")
    words = ["alpha", "bravo", "charly", "delta", "echoes", "foxtrot", "golfer", "hotel", "india", "juliet", "kilos", "limas", "mikes", "novem", "oscar", "papas", "quebec", "romeo", "sierra", "tango",
             "uniform", "victor", "whisky", "xrays", "yankee"]
    many = of("id,city", *(f"{n * 100 + i},{w if i else w.upper()}" for n, w in enumerate(words) for i in range(6)))
    one, two, _ = after(many, {"spelling": "join"}, many)
    check("25 words that were joined: the next file has 25 words too", sorted(set(values(one, "city"))) == sorted(words) and values(two, "city") == values(one, "city"), sorted(set(values(two, "city"))))
    turned = of("id,city", *(f"{n * 100 + i},{w.upper() if i else w}" for n, w in enumerate(words) for i in range(6)))
    _, two, _ = after(many, {"spelling": "join"}, turned)
    check("... written as before, also when the other way is more frequent now", sorted(set(values(two, "city"))) == sorted(words), sorted(set(values(two, "city"))))
    percents = of("id,rate", *(f"{i},{(i % 5 + 1) / 2}%" for i in range(40)), "41,0.7", "42,0.9")
    plain = of("id,rate", *(f"{i},{0.05 + (i % 9) * 0.05:.2f}" for i in range(40)), "41,5%", "42,10%")
    _, two, _ = after(percents, {"percent_or_number": "read"}, plain)
    check("plain numbers among percentages, and percentages among plain numbers, are two questions", "percent_or_number" in rules(two) and not carried(two), (rules(two), carried(two)))
    _, two, _ = after(percents, {"percent_or_number": "read"}, percents)
    check("... and the same one is answered as before", carried(two) == ["percent_or_number"], (rules(two), carried(two)))
    few = of("customer,amount", *(f"c{i},{i + 10}" for i in range(39)), "Total,5", "c77,8")
    fifteen = of("customer,amount", *(f"c{i},{i + 10}" for i in range(30)), *(f"Total,{i * 7 + 3}" for i in range(15)), "c77,8")
    _, two, _ = after(few, {"total_label": "aside"}, fifteen)
    check("one row called Total was set aside: 15 of 46 are asked about", "total_label" in rules(two) and len(two.result.aside) == 0, (rules(two), len(two.result.aside)))
    _, two, _ = after(few, {"total_label": "aside"}, few)
    check("... and one again is not", carried(two) == ["total_label"] and len(two.result.aside) == 1, rules(two))
    signs = lambda without: of("id,amount", *(f"{i},{'' if i >= 100 - without else '₹'}{i * 10 + 100}" for i in range(100)))
    _, two, _ = after(signs(3), {"no_currency": "same"}, signs(45))
    check("3 amounts without a currency were rupees: 45 are asked about", "no_currency" in rules(two), rules(two))
    scale = lambda *last: of("id,rate", *(f"{i},{(i % 20 + 1) / 100}" for i in range(95)), *(f"{96 + i},{x}" for i, x in enumerate(last)))
    _, two, _ = after(scale(15, 12, 8), {"percent_scale": "scale"}, scale(3, 4, 2))
    check("a percent scale is asked about in each file", "percent_scale" in rules(two) and values(two, "rate")[-3:] == [3, 4, 2], (rules(two), values(two, "rate")[-3:]))

    print("\n== what holds a file ==")
    rupee, euro = of("id,amount", *(f"{i},₹{i * 10 + 100}" for i in range(40))), of("id,amount", *(f"{i},€{i * 10 + 100}" for i in range(40)), "41,-")
    one, answers = decided(rupee, {})
    _, expected = clean_recipe.make(one, answers)
    two, _ = decided(euro, {"dash": "blank"})
    held = clean_recipe.compare(expected, two, (), {("dash", "amount")})
    check("an answer about a dash does not turn euros into rupees", [r.get("what") for r in held] == ["the currency"], held)
    days = lambda f: of("id,day", *(f"{i},{f.format(d=i % 12 + 13, m=i % 9 + 1)}" for i in range(40)))
    one, answers = decided(days("{d:02d}/{m:02d}/2026"), {})
    _, expected = clean_recipe.make(one, answers)
    two, _ = decided(days("{m:02d}/{d:02d}/2026"), {})
    check("the other order of day and month holds it, and only an answer about the order releases it",
          clean_recipe.compare(expected, two, (), {("dash", "day"), ("spelling", "day")}) and not clean_recipe.compare(expected, two, (), {("date_order", "day")}), clean_recipe.compare(expected, two))
    check("... also when both are in one column: an answer about the currency does not settle the decimal sign",
          clean_recipe._written({"kind": "number", "decimal": "point", "currency": "€"}, {"kind": "number", "decimal": "comma", "currency": "₹", "blank": 0}, {"currency"}) == "the decimal sign")
    october, codes = [["id", "amount"]] + [[i, i * 3 + 1] for i in range(30)], [["code", "n"]] + [[f"c{i}", i] for i in range(50)]
    _, two, expected = after(book({"Oct": october, "Codes": codes}), {"sheet": "sheet:Oct"}, book({"Oct": october, "Nov": [["id", "amount"]] + [[i, i * 5 + 2] for i in range(30)], "Codes": codes}), "f.xlsx")
    found = clean_recipe.compare(expected, two)
    check("a new sheet beside the one that was chosen holds the file, with its name", two.table.layout.params["sheet"] == "Oct" and {"code": "sheets", "names": ["Nov"]} in found, found)
    check("... until a person says which one is right", not clean_recipe.compare(expected, two, (), {("sheet", "")}))
    nine = lambda by: of("id,amount", *(f"{i},{(i * 10 + 100) * by}.5" for i in range(9)))
    _, two, expected = after(nine(1), {}, nine(1000))
    check("nine numbers that are 1000 times larger", [r["code"] for r in clean_recipe.compare(expected, two)] == ["size"], clean_recipe.compare(expected, two))
    _, two, expected = after(of("id,dept", *(f"{i},{'00' if i % 2 else 'A'}{i % 4}" for i in range(40))), {}, of("id,dept", *(f"{i},{i % 4 + 1}" for i in range(40))))
    check("codes that are numbers now are said", any("`dept` was text" in s for s in clean_recipe._said(expected, two, [])), clean_recipe._said(expected, two, []))
    kept = clean_recipe.without([{"rule": "spelling", "column": "Ward", "detail": [], "choice": "join"}, {"rule": "date_order", "column": "Ward", "detail": [], "choice": "day"}],
                                {"columns": [{"name": "Ward", "values": ["Birth"]}, {"name": "area", "values": ["North"]}]}, (), {private_columns.names_hash("ward")})
    check("the words of a column that is private in another file of the table are not learned", [a["rule"] for a in kept[0]] == ["date_order"] and kept[1]["columns"] == [{"name": "Ward"}, {"name": "area", "values": ["North"]}], kept)

    print("\n== time ==")
    r = random.Random(3)
    word = lambda n: "".join(r.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(n))
    old, new = [word(20) for _ in range(200)], [word(20) for _ in range(900)]
    known = clean_plan.Known(columns=[{"name": "w", "kind": "text", "values": old}])
    slip = old[7][:9] + "#" + old[7][10:]
    data = of("id,w", *(f"{i},{w}" for i, w in enumerate([*new, slip] * 3)))
    start = time.perf_counter()
    done = clean_engine.clean(data, "f.csv", {}, known)
    took = time.perf_counter() - start
    check("900 new words beside 200 known ones take seconds and not a minute", took < 20, took)
    check("... and the one that is nearly a known one is found", [q.detail for q in done.plan.questions if q.rule == "spelling"] == [("like", slip)], done.plan.questions)
    apart = [(word(20), word(20)) for _ in range(3000)]
    alike = [(a[:7] + word(13), a[:7] + word(13)) for a, _ in apart]                  # these are compared letter by letter
    times = lambda pairs: min(timeit.repeat(lambda: [clean_plan._near(a, b) for a, b in pairs], number=1, repeat=5))
    ratio = times(alike) / times(apart)
    check("words that have nothing in common are not compared letter by letter", ratio > 6, ratio)
    whole = lambda a, b: clean_plan._near(a, b)
    check("one letter apart, two in a long word", whole("bengalooru", "bengaluru") and whole("mumbai", "mumbay") and whole("xaharashtrz", "maharashtra") and not whole("mumbai", "dubai") and not whole("maharashtra", "mxhxrxshtra"))

    print("\n== a first row that is data ==")
    people = ["Asha Rao", "Ben Okafor", "Cleo Lind", "Dan Weiss"]
    line = lambda i: f"{people[i % 4]},p{i}@example.com,0{i % 9 + 1}/0{i % 7 + 1}/2026,South"
    waits = lambda data: next((q for q in clean_engine.clean(data, "f.csv").plan.questions if q.rule == "structure" and q.detail == ("header",)), None)
    check("a mail address above mail addresses: which line holds the names is asked", waits((line(3) + "\n" + "\n".join(line(i) for i in range(40)) + "\n").encode()) is not None)
    check("an amount above amounts too", waits(("Asha Rao,1250.50,North\n" + "\n".join(f"{people[i % 4]},{i * 7 + 3}.25,South" for i in range(40)) + "\n").encode()) is not None)
    check("... and a row of words with one amount or one address, which looks like names in every other way", all(waits((first + "".join(f"{i * 31},{i * 2},{i * 3 + 1},{last(i)}\n" for i in range(40))).encode()) is not None
          for first, last in (("North,South,East,1250.50\n", lambda i: f"{i * 7}.25"), ("Asha Rao,North,Lead,asha@example.com\n", lambda i: f"p{i}@example.com"))))
    check("years, small numbers and days above numbers are names", all(waits(of(f"shop,area,lead,{head}", *(f"x{i},north {i},lead {i},{i * 7}" for i in range(40)))) is None
          for head in ("2026", "3", "01/05/2026")))
    done = clean_engine.clean((line(3) + "\n" + "\n".join(line(i) for i in range(40)) + "\n").encode(), "f.csv")
    cards = [{"question": q.id, "rule": q.rule, "column": q.column, "choices": [{"key": c.key} for c in q.choices]} for q in done.plan.questions]
    columns = clean_ai.evidence(clean_plan.Look(done.table))
    check("... and until it is answered nothing of the file goes to the AI", clean_ai.packet(columns, cards, False) == (None, None) and clean_ai.packet(columns, [c for c in cards if c["rule"] != "structure"], False)[0] is not None)

    print("\n== the text beside a private column ==")
    names = ["bonus", "bonus_original", "Bonus Original 2", "bonus_currency", "bonus_original_original", "original", "currency", "area_original"]
    with sending.rules(sending.Rules(frozenset({"bonus"}))):
        got = pii_redaction.personal_columns(names)
        table = private_columns.private_columns(pd.DataFrame({n: ["x", "y"] for n in names}))
    check("is private with it, and others are not", got == names[:5] and table == names[:5], (got, table))
    with sending.rules(sending.Rules()):
        check("beside a column with the name of a person", pii_redaction.withheld_columns(["customer_name_original", "city_name_original"]) == ["customer_name_original"])
        check("... also when only the name of the column itself says so", pii_redaction.withheld_columns(["account_name", "account_name_original", "name_original", "account_original"]) == ["account_name", "account_name_original", "name_original"])
        table = private_columns.private_columns(pd.DataFrame({"contact": ["a@example.com", "b@example.com"], "contact_original": ["ask Zed", "x"], "area_original": ["x", "y"]}))
        check("beside a column that holds addresses", table == ["contact", "contact_original"], table)
        table = private_columns.private_columns(pd.DataFrame({"info": ["a@example.com", "b@example.com"], "info_original": ["ask Zed", "x"], "area_original": ["x", "y"]}))
        check("... whose own name says nothing", table == ["info", "info_original"], table)
    with sending.rules(sending.Rules(public=frozenset({"customer name"}))):
        check("... and public when an owner said so of the column", pii_redaction.withheld_columns(["customer_name", "customer_name_original"]) == [])
    print("\nALL PASSED" if not FAIL else f"\n{len(FAIL)} FAILED: {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
