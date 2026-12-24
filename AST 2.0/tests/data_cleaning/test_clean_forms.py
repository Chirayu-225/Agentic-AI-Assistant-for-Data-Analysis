"""
test_clean_forms.py - the many ways to write one mistake (evaluation/clean_forms.py), and where one word ends and another begins.

  * words written in two ways are asked about, however they differ, and never joined without an answer
  * two values that differ on purpose are not even asked about
  * an answer about some words is not used for others

No database, no AI. Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_clean_forms
"""
from data_cleaning import clean_engine, clean_ops, clean_plan, findings
from data_cleaning.clean_plan import Known, Question
from evaluation import clean_forms

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def column(*texts, answers=None, known=Known()):
    """A file with a key and this column."""
    quote = lambda t: '"' + t.replace('"', '""') + '"'
    done = clean_engine.clean(("n,v\n" + "".join(f"r{i},{quote(t)}\n" for i, t in enumerate(texts))).encode(), "t.csv", answers or {}, known)
    assert done.verdict.ok, done.verdict
    crashed = [f.rule for f in done.plan.findings if f.result == findings.FAILED]
    if crashed:                                 # a rule that crashes asks nothing, which must not look like “nobody is asked”
        check(f"no rule crashes ({texts[-1]!r})", False, crashed)
    return done


def listed(done):
    return [clean_ops.cell_text(v) for v in done.result.columns["v"].values.tolist()] if done.result.columns["v"].kind == "text" else [str(v) for v in done.result.columns["v"].values.tolist()]


def asked(done, rule):
    return [q for q in done.plan.questions if q.rule == rule and q.column == "v"]


def yes(*texts, rules, known=Known()):
    """After a person said yes to every question of these rules, also the ones that come up on the way."""
    answers = {}
    for _ in range(4):
        done = column(*texts, answers=answers, known=known)
        more = {q.id: clean_forms._yes_to(q) for r in rules for q in asked(done, r)}
        if not more:
            break
        answers |= more
    return done


def the_forms(group):
    got = clean_forms.run([c for c in clean_forms.cases(1) if c[0] == group], way=lambda c: clean_forms.engine(c))
    s = clean_forms.sums(got)
    bad, ok = s[group, "defect"], s[group, "look_alike"]
    check(f"{group}: no form is left without a word", bad["silent"] == 0 and bad["n"] >= 15, clean_forms.render(got, True))
    check(f"{group}: nothing gets a wrong value, with an answer or without", bad["wrong"] == bad["wrong_then"] == ok["wrong"] == ok["wrong_then"] == 0, clean_forms.render(got, True))
    check(f"{group}: once answered, every cell is the truth", bad["right_then"] == bad["n"], clean_forms.render(got, True))
    check(f"{group}: correct data that looks like it is not asked about", ok["asked"] == 0 and ok["n"] >= 8, clean_forms.render(got, True))


def words():
    print("\n== words written in two ways ==")
    the_forms("words")
    base = ["Garden Tools"] * 12 + ["Toys and Games"] * 12
    for t in ("Garden-Tools", "garden_tools", "GardenTools", "GARDEN\u00a0TOOLS", "Gardn Tools", "Garden Tools;"):
        done = column(*base, t)
        check(f"{t!r} is asked about and stays as it is", len(asked(done, "spelling")) == 1 and listed(done)[-1] == t, asked(done, "spelling"))
        kept = column(*base, t, answers={asked(done, "spelling")[0].id: "keep"})
        check("... also when the answer is to keep it", listed(kept)[-1] == t and not asked(kept, "spelling"))
        check("... and is the usual word with the answer", listed(yes(*base, t, rules=["spelling"]))[-1] == "Garden Tools")
    for a, b in (("Grade A+", "Grade A-"), ("Grade A", "Grade A-"), ("C", "C++"), ("Model A-1001", "Model A1001"), ("Room 1-10", "Room 110"), ("X-S", "XS"), ("M/F", "MF"), ("Maße", "Masse"), ("Peñasco", "Penasco"), ("Billed", "Filled"),
                 ("Martin", "Martina"), ("Shirt", "Shirts"), ("Austria", "Australia"), ("Typical", "Atypical"), ("Import", "Export"), ("Sku ABX1", "Sku ABY1"), ("Type 4 A-B", "Type 4 AB"), ("نامه\u200cها", "نامهها"), ("Notes 10²", "Notes 102")):
        done = column(*[a] * 30, *[b] * 2, *["Something else"] * 5)
        check(f"{a} and {b} are two values, and nobody is asked", not asked(done, "spelling") and listed(done) == [a] * 30 + [b] * 2 + ["Something else"] * 5, asked(done, "spelling"))
    done = column(*["Inbound"] * 12, *["Imbound"] * 9)
    check("a word that is nearly as frequent is no slip", not asked(done, "spelling"))
    done = column(*["Inbound"] * 9, "Imbound")
    check("... and beside a word that is rare itself nobody can tell", not asked(done, "spelling"))
    texts = ["Stationery"] * 20 + ["STATIONERY"] * 3 + ["Stationrey"] * 2
    done = column(*texts)
    check("capital letters and a slip are two questions, each with its own words", sorted(q.count for q in asked(done, "spelling")) == [2, 3] and len({q.words for q in asked(done, "spelling")}) == 2, asked(done, "spelling"))
    check("... and with both answers it is one word", set(listed(yes(*texts, rules=["spelling"]))) == {"Stationery"})
    before = Known(answers=[{"rule": "spelling", "column": "v", "detail": [["Stationery", "STATIONERY"]], "choice": "join"}])
    check("... also when the files before wrote it the other way", set(listed(yes(*texts, rules=["spelling"], known=before))) == {"STATIONERY"}, listed(yes(*texts, rules=["spelling"], known=before)))
    head = lambda name, *texts: clean_engine.clean((f"n,{name}\n" + "".join(f"r{i},{t}\n" for i, t in enumerate(texts))).encode(), "t.csv")
    slips = lambda done: [q for q in done.plan.questions if q.rule == "spelling"]
    people = ["Ben Carter"] * 20 + ["Asha Rao"] * 20 + ["Ben Cartek"]
    check("two people with nearly the same name are two people", not slips(head("customer", *people)) and not slips(head("employee_name", *["Daniel"] * 20, "Danial", "Mia")))
    goods = ["Garden Tools"] * 20 + ["Frozen Food"] * 20 + ["Gardn Tools"]
    check("goods of two words are no people when the column says so", len(slips(head("product", *goods))) == 1)
    letters = "abcdefghijklmnopqrstuvwxy"
    many = [w for a in letters for w in [f"{a.upper()}orvental"] * 12 + [f"{a.upper()}orvenatl"]]
    done = column(*many)
    check("more than twenty slips: none is left out", sum(q.count for q in asked(done, "spelling")) == 25 and len(asked(done, "spelling")) == clean_plan.MOST_WORDS + 1, len(asked(done, "spelling")))
    check("... and each becomes its own word", set(listed(yes(*many, rules=["spelling"]))) == {f"{a.upper()}orvental" for a in letters})
    # an answer about many words is not used for two of them that were never one
    detail = [["TINNED", "Tinned"], ["TINED", "Tined"]]
    q = lambda *pairs: Question("spelling", "v", "", (), 1, detail=tuple(pairs))
    check("words that were joined with others are not joined with each other", not clean_plan._same(q(("Tined", "Tinned")), detail) and clean_plan._same(q(("TINED", "Tined")), detail) and clean_plan._same(q(("Tined", "TINED")), detail))
    texts = ["Tinned"] * 20 + ["Tined"]
    done = column(*texts, known=Known(answers=[{"rule": "spelling", "column": "v", "detail": detail, "choice": "join"}]))
    check("... in a file too: it is a question", len(asked(done, "spelling")) == 1 and listed(done) == texts, listed(done)[-1])


def yes_and_no():
    print("\n== yes and no ==")
    the_forms("yes_no")
    done = column(*["1"] * 40, *["0"] * 30, *["Yes"] * 4, *["No"] * 3)
    check("1 and 0 with some words: asked as yes and no, and not as numbers", [q.rule for q in done.plan.questions if q.column == "v"] == ["yes_no"] and listed(done)[-1] == "No", done.plan.questions)
    got = yes(*["1"] * 40, *["0"] * 30, *["Yes"] * 4, *["No"] * 3, rules=["yes_no"])
    check("... and read so with the answer", listed(got) == ["True"] * 40 + ["False"] * 30 + ["True"] * 4 + ["False"] * 3, listed(got))
    texts = ["yes"] * 20 + ["N"] * 20 + ["maybe"]
    done = column(*texts)
    check("one other word does not hide the question, and the card says what becomes of it", len(asked(done, "yes_no")) == 1 and "1 other value would be blank" in asked(done, "yes_no")[0].words, done.plan.questions)
    got = yes(*texts, rules=["yes_no"])
    check("... it is blank with its text beside it", listed(got)[-1] == "None" and got.result.columns["v_original"].values.tolist()[-1] == "maybe", listed(got))
    kept = column(*texts, answers={asked(done, "yes_no")[0].id: "keep"})
    check("“Keep as it is” leaves every text", listed(kept) == texts and not asked(kept, "yes_no"))
    for name, texts in (("one pair", ["Yes", "No"] * 20), ("one pair and capital letters", ["Yes", "no", "YES", "No"] * 10), ("south and north", ["S", "N"] * 20), ("votes", ["yes", "no", "Y", "abstain"] * 10), ("only yes", ["yes", "Y", "true"] * 10),
                        ("numbers", ["1", "0", "2", "3"] * 10), ("1 and 1.0", ["1", "0", "1.0"] * 10)):
        check(f"{name}: not a question about yes and no", not asked(column(*texts), "yes_no"))


def missing():
    print("\n== stand-ins for missing ==")
    the_forms("missing")
    towns = ["Pune", "Delhi", "Chennai"] * 10
    for t in ("Unknown", "(blank)", "???", "N.A."):
        done = column(*towns, t)
        check(f"{t} is asked about and stays", len(asked(done, "placeholder_text")) == 1 and listed(done)[-1] == t)
        check("... is blank with the answer", listed(yes(*towns, t, rules=["placeholder_text"])) == towns + [""])
        check("... and a value when that is the answer", listed(column(*towns, t, answers={asked(done, "placeholder_text")[0].id: "keep"}))[-1] == t)
    done = column(*towns, "N/A", "Unknown", "unknown")
    check("N/A and “unknown” are two questions: one can be missing and the other a value", len(asked(done, "placeholder_text")) == 2 and not asked(done, "spelling"), done.plan.questions)
    na = next(q for q in asked(done, "placeholder_text") if q.count == 1)
    check("... and the one about N/A is the same question as it was without the others", na.id == asked(column(*towns, "N/A"), "placeholder_text")[0].id)
    after = column(*towns, "N/A", "Unknown", "unknown", answers={q.id: "keep" if q.count == 2 else "blank" for q in asked(done, "placeholder_text")})
    check("... kept as a value, its two spellings are the next question", len(asked(after, "spelling")) == 1 and listed(after)[-3:] == ["", "Unknown", "unknown"], listed(after)[-3:])
    check("a column that holds nothing else is left alone", not asked(column(*["unknown", "?"] * 5), "placeholder_text"))
    check("a word inside of a longer text is no stand-in", not asked(column(*towns, "Unknown Pleasures", "missing dog", "x"), "placeholder_text"))
    codes = [f"{i:05d}" for i in range(7, 47)]
    done = column(*codes, "N/A", "-", "unknown")
    check("codes that stay text: N/A in them is asked about", [q.count for q in asked(done, "placeholder_text")] == [2, 1] and listed(done)[-3:] == ["N/A", "-", "unknown"], done.plan.questions)
    check("... and no code changes with the answer", listed(yes(*codes, "N/A", "-", "unknown", rules=["placeholder_text"])) == codes + ["", "", ""])
    ages = [str(20 + i % 50) for i in range(60)]
    for t in ("999", "999.0", "-999.00", "-9,999.00", "99999", "-99", "999999.99", "99999999"):
        done = column(*ages, t, t)
        check(f"{t} among ages is asked about, and stays a number until then", len(asked(done, "placeholder_number")) == 1 and float(listed(done)[-1]) == float(t.replace(",", "")), (done.plan.questions, listed(done)[-1]))
        check("... and is blank with the answer", listed(yes(*ages, t, t, rules=["placeholder_number"]))[-3:] == [str(float(ages[-1])), "nan", "nan"], listed(yes(*ages, t, t, rules=["placeholder_number"]))[-3:])
    prices = [str(100 + 37 * i) for i in range(60)]
    for name, texts in (("999 among prices up to 2,283", [*prices, "999", "999"]), ("99999 beside 90000", [*prices, "90000", "99999", "99999"]), ("-99 among gains and losses", [*prices, "-450", "-99", "-99"]), ("98 and 990", [*ages, "98", "990"])):
        check(f"{name}: nobody is asked", not asked(column(*texts), "placeholder_number"), column(*texts).plan.questions)
    days = [f"2025-{1 + i % 9:02d}-{10 + i % 18}" for i in range(60)]
    for t in ("1900-01-01", "1970-01-01", "1899-12-30"):
        done = column(*days, t)
        check(f"{t} among days of 2025 is asked about, and stays", len(asked(done, "placeholder_text")) == 1 and listed(done)[-1] != "None" and "NaT" not in listed(done)[-1], done.plan.questions)
        check("... and is blank with the answer", not any(asked(yes(*days, t, rules=["placeholder_text"]), "placeholder_text")) and yes(*days, t, rules=["placeholder_text"]).frame()["v"].isna().tolist() == [False] * 60 + [True])
    for name, texts in (("a birthday in 1970", [f"19{60 + i % 25}-03-{10 + i % 18}" for i in range(60)] + ["1970-01-01"]), ("a time of that day", [*days, "1970-01-01 08:15"]), ("another old day", [*days, "1931-05-07"])):
        check(f"{name}: no question about a stand-in", not asked(column(*texts), "placeholder_text"))


def main():
    words()
    yes_and_no()
    missing()
    print(f"\n{'ALL PASSED' if not FAIL else 'FAILED: ' + ', '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
