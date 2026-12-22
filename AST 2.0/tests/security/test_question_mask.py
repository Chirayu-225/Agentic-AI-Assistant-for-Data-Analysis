"""
test_question_mask.py - personal data in a typed question gets a name for the AI, and the right value back on this computer.

Run from the "AST 2.0" folder:   python -m tests.security.test_question_mask
"""
import pandas as pd

from security import pii_redaction
from security.question_mask import QuestionMask

FAIL = []
DF = pd.DataFrame({"customer_name": ["Priya Sharma", "Global Traders", "Liam O'Brien", "May Lee"],
                   "email": ["Priya@Example.com", "x+y@shop.org", "liam@o.ie", "may@l.com"],
                   "phone": [9876543210, 9123456780, 9000000001, 9811111111],
                   "mobile": ["98765 43210", "91234 56780", "90000 00001", "98111 11111"],
                   "region": ["North", "South", "North", "East"], "amount": [1, 2, 3, 4]})


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def mask(question, df=DF, **k):
    return QuestionMask(question, {"": df}, **k)


def main():
    print("== what is masked ==")
    for q, hidden in {"orders for priya@example.com": "priya@example.com", "calls from +91 98765 43210": "98765", "who has card 4111 1111 1111 1111": "4111",
                      "tax id ABCPK1234Z": "ABCPK1234Z", "pay asha.k@okicici": "asha.k", "total for Priya Sharma": "Priya", "total for priya sharma": "sharma",
                      "sales by priya": "priya", "Priya against the rest": "Priya", "spent by Liam O'Brien?": "Brien"}.items():
        check(f"{q!r}: {hidden!r} is not in the text for the AI", hidden.lower() not in mask(q).question.lower(), mask(q).question)
    for q in ("total amount by region", "compare 2022 2023 2024 revenue", "sales in North in May 2024", "show global sales by region",
              "orders between 2024-01-15 and 2024-03-01", "top 10 customers by amount", "amount above 1500.50"):
        check(f"{q!r} is sent exactly as typed", mask(q).question == q and not mask(q), mask(q).question)
    check("the note names the column, not the value", "in column customer_name" in mask("total for Priya Sharma").question)
    check("without a table only the patterns apply", QuestionMask("Priya Sharma, a@b.co").question.startswith("Priya Sharma, MASKED_EMAIL_1"))
    two = mask("a@b.co or c@d.co or a@b.co")
    check("the same value has the same name, another value another one", two.question.startswith("MASKED_EMAIL_1 or MASKED_EMAIL_2 or MASKED_EMAIL_1"), two.question)
    typed = mask("MASKED_EMAIL_1 and a@b.co")
    check("a name the person typed is never taken for a value", typed.restore_text("MASKED_EMAIL_1") == "MASKED_EMAIL_1" and "a@b.co" not in typed.question)
    pii_redaction.set_ner_backend(lambda t: [(t.index("Zoltan"), t.index("Zoltan") + 6)] if "Zoltan" in t else [])
    check("a name found by the optional detector", "Zoltan" not in QuestionMask("what did Zoltan buy").question)
    pii_redaction.set_ner_backend(None)

    print("\n== the value comes back as the data writes it ==")
    m = mask("priya@example.com, 98765 43210, x+y@shop.org, Liam O'Brien")
    run = lambda code, m=m: eval(m.restore_code(code), {"df": DF, "str": str})["amount"].tolist()          # noqa: S307 - our own text
    for code, want in {"df[df['email'] == 'MASKED_EMAIL_1']": [1], "df[df['email'].str.lower() == 'MASKED_EMAIL_1']": [1],
                       "df[df['email'].str.lower() == 'masked_email_1']": [1], "df[df['email'].str.upper() == 'MASKED_EMAIL_1']": [1],
                       "df[(df['region'].str.lower() == 'north') & (df['email'] == 'MASKED_EMAIL_1')]": [1],
                       "df[df['email'] == MASKED_EMAIL_1]": [1], "df[df['email'].isin(['MASKED_EMAIL_1', 'MASKED_EMAIL_2'])]": [1, 2],
                       "df[df['email'].str.contains('MASKED_EMAIL_2')]": [2], "df[df['email'].str.contains(r'^MASKED_EMAIL_2$')]": [2],
                       "df[df['email'].str.contains('MASKED_EMAIL_2', regex=False)]": [2],
                       "df[df['customer_name'] == 'MASKED_NAME_1']": [3], 'df[df["customer_name"] == "MASKED_NAME_1"]': [3]}.items():
        try:
            got = run(code)
        except Exception as e:
            got = repr(e)
        check(code, got == want, (got, m.restore_code(code)))
    phone = mask("98765 43210", DF.drop(columns=["mobile"]))
    for code in ("df[df['phone'] == 'MASKED_INDIAN_MOBILE_1']", "df[df['phone'] == MASKED_INDIAN_MOBILE_1]", "df[df['phone'].isin(['MASKED_INDIAN_MOBILE_1'])]",
                 "df[df['phone'].astype(str) == 'MASKED_INDIAN_MOBILE_1']", "df[df['phone'].astype(str).str.contains('MASKED_INDIAN_MOBILE_1')]"):
        got = phone.restore_code(code)
        check("a column of numbers: " + code, run(code, phone) == [1], got)
    import duckdb
    con = duckdb.connect(":memory:")
    con.register("t", DF)
    for where, want in {"email = 'MASKED_EMAIL_1'": 1, "lower(email) = 'MASKED_EMAIL_1'": 1, "customer_name = 'MASKED_NAME_1'": 3,
                        "phone = 'MASKED_INDIAN_MOBILE_1'": 1, "email ILIKE '%MASKED_EMAIL_2%'": 2}.items():
        sql = m.restore_code(f'con.sql("""SELECT amount FROM t WHERE {where}""").df()', sql=True) if "phone" not in where else \
            phone.restore_code(f'con.sql("""SELECT amount FROM t WHERE {where}""").df()', sql=True)
        got = eval(sql, {"con": con})["amount"].tolist()                                                     # noqa: S307
        check("SQL: " + where, got == [want], sql)
    evil = pd.DataFrame({"customer_name": ["""x') or 1=1 --"y""", "Ann Lee"], "amount": [1, 2]})
    e = mask("""total for x') or 1=1 --"y""", evil)
    check("a value can never become code", e.in_question() and eval(e.restore_code("df[df['customer_name'] == 'MASKED_NAME_1']"), {"df": evil})["amount"].tolist() in ([], [1]), e.question)
    check("an unknown name, or a masked text of the data, is refused", bool(m.unusable("x == 'MASKED_EMAIL_9'")) and bool(m.unusable("x == '[REDACTED_EMAIL]'")) and not m.unusable("x == 'MASKED_EMAIL_1'"))

    print("\n== other texts for the AI ==")
    check("an error that quotes the value", m.safe("could not convert 'Priya@Example.com' or 9876543210 or other@z.com") == "could not convert 'MASKED_EMAIL_1' or MASKED_INDIAN_MOBILE_1 or [REDACTED_EMAIL]",
          m.safe("could not convert 'Priya@Example.com' or 9876543210 or other@z.com"))
    later = mask("and in South?", earlier=["orders for priya@example.com"])
    check("an earlier question is masked with the same names", later.hide("Q: orders for priya@example.com") == "Q: orders for MASKED_EMAIL_1")
    check("a sentence gets the typed value back", m.restore_text("MASKED_EMAIL_1 bought it") == "priya@example.com bought it")

    print("\nRESULT:", "all checks passed" if not FAIL else f"{len(FAIL)} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
