"""
clean_forms.py - the many ways to write one mistake, for the three kinds that the frozen run found least often: words written in two ways, yes and no
written in several ways, and stand-ins for "missing". Each beside correct data that only looks like it.

    python -m evaluation.clean_forms [--silent]        what is asked, and what the table is once a person said yes

Only development files. There is no frozen part here, and the forms were chosen from what spreadsheets and exports commonly hold: nothing in them comes
from the frozen words of clean_bench.py. They were made after the frozen run, so its scores do not measure what was changed because of them.

A case is judged twice, as in clean_look.py. As it is: a defect has to be right or asked about, and a look-alike untouched. And answered: every open
question about the column is answered with its first choice, and then every cell has to be the truth.
"""
from __future__ import annotations

import argparse
import sys

from evaluation.clean_look import Base, Case, _csv, as_result, judge

SEEDS = 3
ANSWERED = ("spelling", "yes_no", "placeholder_text", "placeholder_number", "unread_text", "dash", "negative", "future_dates")
GOODS = ["Garden Tools", "Health & Beauty", "Frozen Food", "Stationery", "Musical Instruments"]
TOWNS = ["München", "Zürich", "Orléans", "Malmö", "Göteborg"]


def _put(b, name, truth, change, k=5, only=lambda v: True):
    """`change` for k of the cells that can have it."""
    can = [i for i in range(3, b.n - 3) if only(truth[i])]
    odd = sorted(b.r.sample(can, min(k, len(can))))
    shown = list(truth)
    for i in odd:
        shown[i] = change(truth[i])
        assert shown[i] != truth[i], (name, truth[i])
    b.column(name, truth, shown, odd)


def _words(change, only=lambda v: True, among=GOODS):
    return lambda b: _put(b, "department", [b.r.choice(among) for _ in range(b.n)], change, only=only)


def _slip(kind):
    """One slip of the hand inside a word."""
    def change(v):
        at = len(v) // 2
        while not (v[at].isalpha() and v[at + 1].isalpha() and v[at] != v[at + 1]):
            at -= 1
        return {"lost": v[:at] + v[at + 1:], "twice": v[:at] + v[at] + v[at:], "exchanged": v[:at] + v[at + 1] + v[at] + v[at + 2:], "wrong": v[:at] + ("x" if v[at] != "x" else "z") + v[at + 1:]}[kind]
    return change


def _yes(*pairs, also=(), share=None):
    """Truth: true and false. The cells take turns among the pairs; `share`: how many of 100 cells use the first."""
    def make(b):
        v = [b.r.random() < 0.6 for _ in range(b.n)]
        which = [0 if share is not None and b.r.random() * 100 < share else b.r.randrange(1 if share is not None else 0, len(pairs)) for _ in range(b.n)]
        shown, truth = [pairs[w][0 if x else 1] for w, x in zip(which, v)], ["true" if x else "false" for x in v]
        for i, t in zip(b.some(len(also)), also):
            shown[i], truth[i] = t, ""
        b.column("subscribed", truth, shown)
    return make


def _gone(name, usual, stand, k=4):
    """`stand` in place of a value that is not known."""
    def make(b):
        odd = set(b.some(k))
        v = [str(usual(b, i)) for i in range(b.n)]
        b.column(name, ["" if i in odd else x for i, x in enumerate(v)], [stand if i in odd else x for i, x in enumerate(v)], sorted(odd))
    return make


def _same(name, usual, k=0, value=None):
    """Correct data. `value` stands in k cells and is meant."""
    def make(b):
        odd = set(b.some(k)) if k else set()
        v = [value if i in odd else str(usual(b, i)) for i in range(b.n)]
        b.column(name, v, v, sorted(odd) or None)
    return make


pick = lambda *of: lambda b, i: b.r.choice(of)
town, age, code = pick("Pune", "Delhi", "Chennai"), lambda b, i: b.r.randint(18, 71), lambda b, i: f"{b.r.randint(1, 99999):05d}"
money = lambda b, i: f"{b.r.randint(1200, 640000) / 100:.2f}"
day = lambda b, i: f"2025-{b.r.randint(1, 9):02d}-{b.r.randint(10, 28)}"
two = lambda v: " " in v
FORMS = {
    "words": {
        "hyphen": _words(lambda v: v.replace(" ", "-"), lambda v: two(v) and "&" not in v), "underscore": _words(lambda v: v.replace(" ", "_"), lambda v: two(v) and "&" not in v),
        "no space": _words(lambda v: v.replace(" ", ""), two), "and": _words(lambda v: v.replace("&", "and"), lambda v: "&" in v), "tight sign": _words(lambda v: v.replace(" & ", "&"), lambda v: "&" in v),
        "slash": _words(lambda v: v.replace(" & ", "/"), lambda v: "&" in v), "hard space": _words(lambda v: v.replace(" ", "\u00a0"), two), "unseen sign": _words(lambda v: v[:3] + "\u200b" + v[3:]),
        "capitals": _words(str.upper), "capitals, accents": _words(str.upper, among=TOWNS), "full stop": _words(lambda v: v + "."), "comma": _words(lambda v: v + ","), "quoted": _words(lambda v: "'" + v + "'"),
        "wide letters": _words(lambda v: "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in v)), "hyphen and capitals": _words(lambda v: v.replace(" ", "-").upper(), lambda v: two(v) and "&" not in v),
        "letter lost": _words(_slip("lost")), "letter twice": _words(_slip("twice")), "letters exchanged": _words(_slip("exchanged")), "wrong letter": _words(_slip("wrong")),
    },
    "yes_no": {
        "yes, y": _yes(("yes", "no"), ("Y", "N")), "true, 1": _yes(("true", "false"), ("1", "0")), "mostly 1 and 0": _yes(("1", "0"), ("Yes", "No"), share=80), "mostly 1.0": _yes(("1.0", "0.0"), ("yes", "no"), share=70),
        "one word each": lambda b: _halves(b, "Yes", "N"), "number and word": lambda b: _halves(b, "1", "No"), "on, off": _yes(("yes", "no"), ("On", "Off")), "enabled": _yes(("Yes", "No"), ("Enabled", "Disabled")),
        "ticks": _yes(("yes", "no"), ("✓", "✗")), "ja, nein": _yes(("ja", "nein"), ("yes", "no")), "oui, non": _yes(("Oui", "Non"), ("1", "0")), "sí, no": _yes(("Sí", "No"), ("si", "no"), ("1", "0")),
        "full stop": _yes(("Yes", "No"), ("Yes.", "No.")), "with N/A": _yes(("yes", "no"), ("Y", "N"), also=("N/A", "n/a")), "with one other word": _yes(("yes", "no"), ("Y", "N"), also=("maybe",)),
    },
    "missing": {
        **{f"word: {w}": _gone("city_of_birth", town, w) for w in ("Unknown", "not available", "Not Applicable", "N.A.", "(blank)", "<null>", "missing", "TBD", "nil", "?", "???", ".", "unspecified", "#N/A", "\\N", "no data", "xxx", "unbekannt")},
        **{f"in codes: {w}": _gone("post", code, w) for w in ("N/A", "-", "unknown")},
        **{f"in numbers: {w}": _gone("age", age, w) for w in ("999", "-999", "-999.00", "-99", "-1", "99999", "999.0", "unknown", "N.A.")},
        **{f"in amounts: {w}": _gone("fee", money, w) for w in ("-9999.00", "999999.99", "-99999", "99999999", "?")},
        **{f"in dates: {w}": _gone("delivered", day, w) for w in ("1900-01-01", "1970-01-01", "9999-12-31", "0000-00-00", "2099-12-31", "unknown")},
    },
}
OK = {                                          # correct, and nothing to ask about
    "words": {
        "grades": _same("grade", pick("A+", "A-", "B+", "B-", "B")), "languages": _same("skill", pick("C", "C++", "C#", "F#", "F")), "names with ñ": _same("name", pick("Peña", "Pena", "Núñez", "Nunez")),
        "part numbers": _same("part", pick("A-1001", "A1-001", "A1001", "B2B", "B2-B")), "small words": _same("size", pick("S", "S.", "XS", "X-S", "M")), "opposites": _same("state", pick("Paid", "Unpaid", "Typical", "Atypical", "Complete", "Incomplete")),
        "a rare plural": _same("item", pick("Shirt", "Trousers", "Jacket"), 1, "Shirts"), "a rare name": _same("first_name", pick("Martin", "Sofia", "Daniel"), 1, "Martina"), "people": _same("customer", pick("Asha Rao", "Ben Carter", "Jon Smith", "Maria Lopez"), 2, "John Smith"), "one first name": _same("employee_name", pick("Marta", "Daniel", "Sofia"), 2, "Danial"),
        "measures": _same("german", pick("Maße", "Masse", "Buße", "Busse")),
        "hindi": _same("place", pick("मुंबई", "मुंबईं", "दिल्ली")), "a rare country": _same("country", pick("Australia", "India", "Slovenia"), 2, "Austria"), "a rare other word": _same("way", pick("Inbound", "Returned", "Billed"), 2, "Filled"),
        "turkish": _same("word", pick("ılık", "ilik", "İLİK")), "signs": _same("range", pick("0-10", "010", "10-20", "1020")),
    },
    "yes_no": {
        "0, 1, 2": _same("children", pick("0", "1", "2")), "Y and N": _same("active", pick("Y", "N")), "directions": _same("side", pick("N", "S", "E", "W")), "on and off": _same("switch", pick("On", "Off")),
        "votes": _same("vote", pick("yes", "no", "abstain")), "status": _same("state", pick("enabled", "disabled", "paused")), "0 and 1": _same("flag", pick("0", "1")), "only yes": _same("seen", pick("yes", "Y")),
    },
    "missing": {
        "a price of 999": _same("price", lambda b, i: b.r.choice([199, 299, 499, 999, 1299, 1499, 1999, 2499])), "incomes": _same("income", lambda b, i: b.r.randint(1000, 90000), 1, "99999"), "temperatures": _same("temperature", lambda b, i: b.r.randint(-19, 24), 3, "-1"),
        "titles": _same("title", pick("Unknown Pleasures", "Missing Persons", "Nil by Mouth")), "born in 1970": _same("born", lambda b, i: f"19{b.r.randint(55, 89)}-{b.r.randint(1, 12):02d}-{b.r.randint(1, 28):02d}", 2, "1970-01-01"),
        "changes": _same("change", lambda b, i: b.r.randint(-900, 900), 2, "-99"), "sizes": _same("size", pick("X", "XL", "XXL", "M")), "founded": _same("founded", lambda b, i: f"{b.r.randint(1870, 1960)}-01-01", 2, "1900-01-01"),
        "area codes": _same("area", lambda b, i: b.r.randint(200, 999), 2, "999"),
    },
}


def _halves(b, yes, no):
    v = [b.r.random() < 0.5 for _ in range(b.n)]
    b.column("subscribed", ["true" if x else "false" for x in v], [yes if x else no for x in v])


def cases(seeds: int = SEEDS) -> list:
    """[(group, form, Case)]. A pure function of the names and the seed."""
    out = []
    for kind, table in (("defect", FORMS), ("look_alike", OK)):
        for group, forms in table.items():
            for form, make in forms.items():
                for seed in range(seeds):
                    b = Base("dev", f"forms/{kind}/{group}/{form}", seed)
                    make(b)
                    out.append((group, form, Case(form, kind, "t.csv", _csv(b.shown), b.truth, b.at, b.gone)))
    return out


def engine(case: Case) -> tuple:
    """-> (as it is, once a person said yes to every question about the column)"""
    from evaluation.clean_adapter_engine import cleaned
    column = case.at[0][1]
    done = cleaned(case.data, case.file)
    first, answers = as_result(done.frame(), done.plan.as_findings(), done.result.rows.tolist()), {}
    for _ in range(3):                          # an answer can bring the next question
        more = {q.id: _yes_to(q) for q in done.plan.questions if q.column == column and q.rule in ANSWERED}
        if not more:
            break
        answers |= more
        done = cleaned(case.data, case.file, answers)
    return first, as_result(done.frame(), done.plan.as_findings(), done.result.rows.tolist())


def _yes_to(q) -> str:
    return "blank" if any(c.key == "blank" for c in q.choices) else q.choices[0].key


def run(all_cases: list, way=engine) -> dict:
    """{(group, kind): {form: [(as it is, answered, why)]}}"""
    out: dict = {}
    files = [c[2] for c in all_cases]
    if way is engine and len(files) > 20:       # each file by itself, so four at a time
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(4) as pool:
            results = list(pool.map(way, files, chunksize=8))
    else:
        results = [way(f) for f in files]
    for (group, form, case), (now, then) in zip(all_cases, results):
        verdict, why = judge(case, now)
        after, why_not = judge(case, then)
        out.setdefault((group, case.kind), {}).setdefault(form, []).append((verdict, after, why if verdict in ("silent", "wrong", "asked", "changed") else why_not))
    return out


def sums(got: dict) -> dict:
    out = {}
    for (group, kind), forms in got.items():
        every = [v for vs in forms.values() for v in vs]
        n = lambda j, *what: sum(v[j] in what for v in every)
        out[group, kind] = {"n": len(every), "right": n(0, "right"), "asked": n(0, "asked"), "silent": n(0, "silent"), "wrong": n(0, "wrong", "changed"), "right_then": n(1, "right"), "wrong_then": n(1, "wrong", "changed")}
    return out


def render(got: dict, silent: bool = False) -> str:
    lines = [f"{'':<24}{'n':>4}{'right':>7}{'asked':>7}{'silent':>8}{'wrong':>7}   | answered: right, wrong"]
    for (group, kind), s in sums(got).items():
        lines.append(f"{group + (' (correct)' if kind == 'look_alike' else ''):<24}{s['n']:>4}{s['right']:>7}{s['asked']:>7}{s['silent']:>8}{s['wrong']:>7}   | {s['right_then'] if kind == 'defect' else '':>8}{s['wrong_then']:>8}")
    if silent:
        for (group, kind), forms in got.items():
            for form, vs in forms.items():
                if any(v[0] in ("silent", "wrong", "changed") or kind == "defect" and v[1] != "right" or kind == "look_alike" and v[0] != "untouched" for v in vs):
                    lines.append(f"  {group}, {'correct ' if kind == 'look_alike' else ''}{form}: {', '.join(f'{v[0]} -> {v[1]}' for v in vs)}   {str(vs[0][2])[:150]}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The many ways to write one mistake")
    ap.add_argument("--silent", action="store_true", help="name the forms that are not settled")
    a = ap.parse_args(argv)
    print(render(run(cases()), a.silent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
