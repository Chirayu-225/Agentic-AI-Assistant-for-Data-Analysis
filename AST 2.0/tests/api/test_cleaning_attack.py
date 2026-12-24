"""
test_cleaning_attack.py - what a separate agent found on the cleaning page and in the rules of the database (docs/build-report-cleaning.md, "First attack").
The findings about values, rows and files are in tests/data_cleaning/test_clean_attack.py.

  * an answer that could not be applied is not called done, and nothing of it is saved
  * the owner gets the right after 7 days only while a question waits, also for one that was opened again
  * past the app: nobody without the right takes away the table in use, or puts a list with a decision in its place
  * going back to a version brings back every answer it follows from, also one that changed no cell
  * a small workbook with a value in its last cell, and a formula in the list of changes

Run from the "AST 2.0" folder:   python -m tests.api.test_cleaning_attack
"""
import contextlib
import io

from tests.api.test_cleaning_review import FAIL, H, answer, check, items, send
from tests.data_cleaning.test_clean_attack import book, of
from tests.support import fake_ai, signed, signing


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    fake_ai.install()
    import psycopg
    from data_cleaning import clean_engine, clean_versions
    from storage import cleaning_decisions, database, datasets, versions
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    asha = signed.client(api)
    ben, dan = asha.another("ben"), asha.another("dan")
    team = signed.team("Sales", asha="owner", ben="editor", dan="editor")
    boss, maker = asha.within(team), ben.within(team)
    spaces = {who: signed.space(team, who, role) for who, role in (("asha", "owner"), ("ben", "editor"), ("dan", "editor"))}
    days = [f"{i},0{i % 9 + 1}/0{i % 7 + 1}/2026,{'PUNE' if i % 5 == 0 else 'Pune'}" for i in range(1, 40)]

    def put(who, data, name="f.csv"):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
        got = send(who, "POST", "/profile", {"fileUrl": url, "filename": name}).json()
        return url, got.get("datasetId") or str(one("SELECT id FROM datasets ORDER BY created_at DESC LIMIT 1")), got
    page_of = lambda who, ds: send(who, "GET", f"/datasets/{ds}/cleaning").json()

    def decide(who, ds, *answers):
        signed.reset_limits()
        return send(who, "POST", f"/datasets/{ds}/cleaning", {"answers": list(answers), "agree": True}).json()
    of_rule = lambda page, rule: next((i for i in items(page) if i["rule"] == rule), None)
    current = lambda ds: str(one("SELECT current_version_id FROM datasets WHERE id = %s", ds))

    print("== answers ==")
    jan = [["id", "day"]] + [[i, f"0{i % 9 + 1}/0{i % 7 + 1}/2026"] for i in range(1, 30)]
    plain = [["id", "n"]] + [[i, i] for i in range(1, 10)]
    _, ds, _ = put(maker, book({"Jan": jan, "Gen": plain}), "s.xlsx")
    page = page_of(maker, ds)
    sheet, day = of_rule(page, "sheet"), of_rule(page, "date_order")
    before = current(ds)
    got = decide(maker, ds, answer(sheet, "sheet:Gen"), answer(day, "day"))
    check("a sheet and a column in one press: a sentence, and nothing is done", got["success"] is False and "alone" in got["error"] and current(ds) == before and one("SELECT count(*) FROM cleaning_decisions") == 0, got)
    real, clean_engine.clean = clean_engine.clean, lambda data, name, answers=None, *a: real(data, name, {k: v for k, v in (answers or {}).items() if k != day["question"]}, *a)
    try:
        got = decide(maker, ds, answer(day, "day"))
    finally:
        clean_engine.clean = real
    check("an answer that was not applied is not called done", got["success"] is False and "Nothing was changed" in got["error"] and day["words"][:40] in got["error"] and current(ds) == before, got)
    copies = of("name,amount,day", 'Asha,"1,200",2026-03-05', "Asha,1200,05 Mar 2026", "Asha,1200,2026-03-05", "Ben,7,2026-03-06", "Ben,7,2026-03-06", "Cleo,5,2026-03-07")
    _, ds, _ = put(maker, copies, "copies.csv")
    card = of_rule(page_of(maker, ds), "exact_copies")
    got = decide(maker, ds, answer(card, "drop"))
    table = versions.load(spaces["ben"], datasets.get(spaces["ben"], ds).version)
    check("copies: one row on the card, one row less in the table", card["choices"][0]["rows"] == 1 and got["success"] and len(table) == 5, (card["choices"][0], got.get("error"), len(table)))

    print("\n== the right of the owner ==")
    right = lambda who, ds: cleaning_decisions.right(None, spaces[who], ds)

    def older(ds, days_):
        root.execute("UPDATE cleaning_proposals SET created_at = created_at - make_interval(days => %s) WHERE dataset_id = %s", (days_, ds))
        root.execute("UPDATE cleaning_decisions SET created_at = created_at - make_interval(days => %s) WHERE dataset_id = %s", (days_, ds))
    _, ds, _ = put(maker, book({"Jan": jan, "Gen": plain}), "t.xlsx")
    got = decide(maker, ds, answer(of_rule(page_of(maker, ds), "sheet"), "sheet:Gen"))
    older(ds, 8)
    check("nothing waits any more: after 8 days the owner has no right", got["success"] and not items(got["page"]) and right("asha", ds) == "", (items(got["page"]), right("asha", ds)))
    _, ds, _ = put(maker, of("id,day,city", *(d.replace("PUNE", "Pune") for d in days)), "days.csv")      # one question, and no other that waits
    page = page_of(maker, ds)
    check("it waits, and is new: none either", right("asha", ds) == "")
    first = decide(maker, ds)["page"]
    done = decide(maker, ds, answer(of_rule(first, "date_order"), "day"))["page"]
    older(ds, 8)                                            # the question was seen for the first time long ago
    signed.reset_limits()
    back = send(maker, "POST", f"/datasets/{ds}/cleaning/back", {"version": first["versionNo"], "instead": done["versionNo"]}).json()
    check("going back opens the question again", back["success"] and of_rule(back["page"], "date_order") is not None, back.get("error"))
    check("... and the owner has to wait again", right("asha", ds) == "")
    older(ds, 8)
    check("... 7 days, and then may decide", right("asha", ds) == "owner: 7 days", right("asha", ds))
    check("... and another editor may not", right("dan", ds) == "")

    print("\n== past the app ==")

    def tried(who, sql, *a):
        try:
            with database.transaction(spaces[who]) as conn:
                return conn.execute(sql, a).rowcount
        except psycopg.Error as e:
            return type(e).__name__
    _, ds, _ = put(maker, of("id,day,city", *days, "77,01/02/2026,Goa"), "sql.csv")
    page = decide(maker, ds, answer(of_rule(page_of(maker, ds), "date_order"), "day"))["page"]
    now = current(ds)
    check("another editor cannot take the table in use away", tried("dan", "UPDATE datasets SET current_version_id = NULL WHERE id = %s", ds) == "InsufficientPrivilege" and current(ds) == now)
    check("... the person who decides can go back to the file", tried("ben", "UPDATE datasets SET current_version_id = %s WHERE id = %s", now, ds) == 1)
    raw = of("id,day,city", *days, "78,01/02/2026,Goa")
    _, ds, _ = put(maker, raw, "forged.csv")
    q = next(q for q in clean_engine.clean(raw, "forged.csv").plan.questions if q.rule == "date_order")
    city = next(q for q in clean_engine.clean(raw, "forged.csv").plan.questions if q.rule == "spelling")
    before = current(ds)
    for words, answers, kept in (("with its answers", {q.id: "month"}, {q.id: "month"}), ("with a step that needs a person", {city.id: "join"}, {})):
        try:
            clean_versions.save(spaces["dan"], datasets.get(spaces["dan"], ds), clean_engine.clean(raw, "forged.csv", answers), decided=False, answers=kept)
            out = "saved"
        except psycopg.errors.InsufficientPrivilege:
            out = "refused"
        check(f"a decision called automatic, {words}: the database refuses it", out == "refused" and current(ds) == before, out)
    check("another editor cannot change the answers of a list", tried("dan", "UPDATE cleaning_lists SET answers = '{}'") == 0)

    print("\n== every answer comes back ==")
    _, ds, _ = put(asha, of("id,amount,day", *(f"{i},{i},0{i % 9 + 1}/0{i % 7 + 1}/2026" for i in range(1, 60)), "60,5%,01/02/2026"), "b.csv")
    page = decide(asha, ds)["page"]
    one_more = decide(asha, ds, answer(of_rule(page, "percent_or_number"), "blank"))["page"]
    last = decide(asha, ds, answer(of_rule(one_more, "date_order"), "day"))["page"]
    signed.reset_limits()
    got = send(asha, "POST", f"/datasets/{ds}/cleaning/back", {"version": one_more["versionNo"], "instead": last["versionNo"]}).json()["page"]
    check("the answer that changed no cell is still there", of_rule(got, "percent_or_number") is None and "percent_or_number" in [c["rule"] for c in got["answered"]] and of_rule(got, "date_order") is not None, [i["rule"] for i in items(got)])

    print("\n== files ==")

    def far(wb):
        wb["S"]["XFD1048576"] = 1
    data = book({"S": [["a", "b"], [1, 2]]}, far)
    _, ds, got = put(asha, data, "far.xlsx")
    check("5 KB with a value in the last cell: the profile says it in a sentence", got["success"] is False and "million cells" in got["error"], got)
    got = page_of(asha, ds)
    check("... and the cleaning page too", got["success"] is False and "million cells" in got["error"], got)
    _, ds, _ = put(asha, b"Quillfeather,5\nHeronmark,6\nFalconmark,7\n", "nonames.csv")
    page = page_of(asha, ds)
    kept = [r[0] for r in root.execute("SELECT column_name FROM cleaning_proposals WHERE dataset_id = %s", (ds,)).fetchall()]
    check("a file without names: no value of its first row is kept as a name", page["success"] and kept and not [k for k in kept if k], kept)
    url, ds, _ = put(asha, of("id,note,n", *(f'{i}," =1+{i} ",{i}' for i in range(1, 30))), "formula.csv")
    text = send(asha, "POST", "/clean/audit/csv", {"fileUrl": url, "filename": "formula.csv"}).text
    cells = [c for line in text.splitlines() for c in line.split(",") if c.strip().strip('"').startswith("=")]
    check("the list of changes holds no cell that a spreadsheet would run", "=1+" in text and not cells, cells[:3])

    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
