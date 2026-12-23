"""
test_error_values.py - an error that goes to the AI, so that it corrects its code, quotes no value from the data.

Real errors of pandas and DuckDB on a table with planted values, and the reason for the error stays readable.
Run from the "AST 2.0" folder:   python -m tests.security.test_error_values
"""
import duckdb
import numpy as np
import pandas as pd

from security.error_values import VALUE, for_the_ai

FAIL = []
DF = pd.DataFrame({"customer name": ["Asha Quillfeather", "Boris Vandermolen", "x"], "city": ["Port Marker", "pune", "delhi"], "price": ["12 rupees", "7", "8"],
                   "ref": [90210771, 5, 7], "email": ["ana.marker@example.com", "b@example.com", "c@example.com"]})
PLANTED = ["quillfeather", "vandermolen", "asha", "port marker", "12 rupees", "90210771", "ana.marker"]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def error_of(code: str) -> str:
    try:
        exec(code, {"df": DF.copy(), "pd": pd, "np": np, "con": duckdb.connect(), "duckdb": duckdb})
    except Exception as e:
        return f"{type(e).__name__}: {e}"
    raise AssertionError("no error: " + code)


def main():
    left = lambda text: [p for p in PLANTED if p in text.lower()]
    cases = {
        "a number from text": ("df['price'].astype(float)", "could not convert string to float"),
        "a name as a number": ("df['customer name'].astype(int)", "invalid literal for int()"),
        "to_numeric": ("pd.to_numeric(df['customer name'])", "Unable to parse string"),
        "a date, without quotes in the message": ("pd.to_datetime(df['customer name'])", ""),
        "a date with a format": ("pd.to_datetime(df['city'], format='%Y-%m-%d')", "%Y-%m-%d"),
        "a value as a key": ("{'a': 1}[df['customer name'][0]]", "KeyError"),
        "a text made by the code": ("raise ValueError(f'row of {df[\"customer name\"][0]} in {df[\"city\"][0]} has ref {df[\"ref\"][0]}')", "row of"),
        "a query": ("con.register('t', df); con.sql('SELECT CAST(\"customer name\" AS INTEGER) FROM t').df()", "Could not convert string"),
        "an address": ("raise ValueError(df['email'][0])", "ValueError"),
    }
    for name, (code, reason) in cases.items():
        raw = error_of(code)
        seen = for_the_ai(raw, code, [DF])
        check(f"{name}: no value of the table, and the reason is still there", (left(raw) or "pune" in raw) and not left(seen) and reason in seen, (raw, seen))

    code = "df['pric'].sum()\ndf[df['city'] == 'pune']"
    for raw in ("KeyError: 'pric'", "KeyError: 'customer name'", "Column 'city' cannot be summed", "unsupported operand type(s) for +: 'int' and 'str'"):
        seen = for_the_ai(raw, code + " 'int' 'str'", [DF])
        check(f"what the model wrote and the names of columns stay: {raw[:30]}", seen == raw, seen)
    check("a value the model wrote itself stays", for_the_ai("nothing matches 'pune'", code, [DF]) == "nothing matches 'pune'")
    check("a line number stays, also when the table has the same number", for_the_ai("error in line 5 at position 7", "", [DF]) == "error in line 5 at position 7")
    check("without a table, quoted text goes too", for_the_ai("bad value 'Asha Quillfeather'") == f"bad value {VALUE}")
    check("nothing in, nothing out", for_the_ai(None) == "" and for_the_ai("") == "")
    check("a very long error is cut", len(for_the_ai("x" * 100_000)) <= 1500)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
