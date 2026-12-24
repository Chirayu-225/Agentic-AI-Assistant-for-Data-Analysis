"""
test_cleaning_lists.py - a cleaned version and the list of operations that made it (step 4 of docs/design/cleaning-engine.md), on a throwaway PostgreSQL.

  * a version and its list are saved together or not at all, and only when the second computation said "verified"
  * the same file and the same list give the same SHA-256 and use the version that is there; undo goes back to it
  * the database itself refuses a list for another file, for a version that something else made, one that was not verified, a change, and another workspace
  * the uploaded file is never written to

Run from the "AST 2.0" folder:   python -m tests.storage.test_cleaning_lists
"""
import contextlib
import hashlib
import io
import json

from tests.support import signed

FAIL = []
FILE = b"id,name,amount,note\n1, Ann ,\"1,200\",a\n2,Bob,N/A,\n3,Eve,300-,c\n4,Dan,7,d\n"


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    db = signed.database()
    import psycopg
    from data_cleaning import clean_check, clean_engine, clean_versions
    from data_cleaning.clean_ops import Op
    from storage import database, datasets, local_store, space as spaces, versions
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    from auth import accounts
    asha, ben = (spaces.personal(signed.user_id(n)) if hasattr(spaces, "personal") else signed.user_id(n) for n in ("asha", "ben"))

    def refused(f, *kinds):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                f()
        except kinds as e:
            return e
        return None

    url = datasets.save(asha, FILE, "people.csv", "upload")
    dataset = datasets.find(asha, url, "people.csv")
    raw = lambda: hashlib.sha256(local_store.load(url, asha)).hexdigest()
    before = raw()
    print("== a version and its list ==")
    aside = Op("set_aside_rows", (), {"where": [{"column": "note", "op": "blank"}], "reason": "not_data"})
    first = clean_engine.clean(FILE, "people.csv")
    v1 = clean_versions.save(asha, dataset, first)
    now = versions.current(asha, dataset.id)
    check("the cleaned table is a version, made from the original file", now.id == v1 and now.kind == "cleaning" and now.number == 2 and now.words == "Cleaned" and versions.history(asha, dataset.id)[0].id == now.parent_id)
    check("its list is kept, and read back it is the same", clean_versions.list_of(asha, dataset) == first.ops and clean_versions.kept(asha, dataset).digest == first.digest)
    table = versions.load(asha, now)
    check("the table comes back with its mark", table.equals(first.frame()) and json.loads(table.attrs["cleaning"])["digest"] == first.digest, str(table))
    from data_cleaning import row_trace
    second = clean_engine.replay(FILE, "people.csv", [*first.ops, aside], before)
    v2 = clean_versions.save(asha, dataset, second)
    check("... and with the raw row of every row", row_trace.of(versions.load(asha, versions.current(asha, dataset.id))).values.tolist() == [0, 2, 3])
    sha = {v.id: v.sha256 for v in versions.history(asha, dataset.id)}
    check("another list is another version", v2 != v1 and sha[v1] != sha[v2])
    v3 = clean_versions.undo(asha, dataset, aside.id)
    check("undo goes back to the version from before the step, with its SHA-256", v3 == v1 and versions.current(asha, dataset.id).id == v1 and len(versions.history(asha, dataset.id)) == 3)
    check("the same list once more uses the version that is there", clean_versions.save(asha, dataset, second) == v2 and one("SELECT count(*) FROM cleaning_lists WHERE dataset_id = %s", dataset.id) == 2)
    marks = Op("flag", (), {"where": [{"column": "note", "op": "blank"}], "reason": "look"})
    v4 = clean_versions.save(asha, dataset, clean_engine.replay(FILE, "people.csv", [*second.ops, marks], before))
    check("two lists that give equal tables are still two versions, so undo knows its list", v4 not in (v1, v2) and len(clean_versions.list_of(asha, dataset)) == len(second.ops) + 1)
    number = next(o for o in first.ops if o.name == "parse_number" and o.columns == ("amount",))
    big = Op("scale", ("amount",), {"factor": "0.1", "where": [{"column": "amount", "op": ">", "value": 1000}]})
    clean_versions.save(asha, dataset, clean_engine.replay(FILE, "people.csv", [*first.ops, big], before))
    held = versions.current(asha, dataset.id).id
    e = refused(lambda: clean_versions.undo(asha, dataset, number.id), clean_versions.Needed)
    check("a step that others need is not taken off before somebody agrees", e is not None and e.ops == [big] and versions.current(asha, dataset.id).id == held)
    clean_versions.undo(asha, dataset, number.id, with_them=True)
    check("... then they go together", [o.name for o in clean_versions.list_of(asha, dataset) if "amount" in o.columns] == ["set_blank"])

    print("\n== nothing is saved without the check ==")
    held, count, files = versions.current(asha, dataset.id).id, len(versions.history(asha, dataset.id)), len(list((__import__("pathlib").Path(versions.folder(asha))).iterdir()))
    for status in ("differs", "could not check"):
        bad = second._replace(verdict=clean_check.Verdict(status, [("", "A row is missing.")]))
        e = refused(lambda: clean_versions.save(asha, dataset, bad), clean_versions.NotSaved)
        check(f"“{status}” saves nothing, and says that cleaning was stopped", e is not None and "stopped" in str(e) and versions.current(asha, dataset.id).id == held)
    e = refused(lambda: clean_versions.save(asha, dataset, clean_engine.clean(FILE + b"5,Zoe,1,e\n", "people.csv")), clean_versions.NotSaved)
    check("a result of another file saves nothing", e is not None)
    from storage import cleaning_lists
    real, cleaning_lists.add = cleaning_lists.add, lambda *a: 1 / 0
    try:
        e = refused(lambda: clean_versions.save(asha, dataset, clean_engine.replay(FILE, "people.csv", [*first.ops, big, aside], before)), ZeroDivisionError)
    finally:
        cleaning_lists.add = real
    check("when the list cannot be kept there is no version either", e is not None and len(versions.history(asha, dataset.id)) == count and versions.current(asha, dataset.id).id == held)
    old = versions.add(asha, dataset.id, first.frame().assign(z=1), "fill")
    e = refused(lambda: clean_versions.undo(asha, dataset, aside.id), clean_versions.NotSaved)
    check("a version from before there were lists cannot be undone in parts, and stays", e is not None and versions.current(asha, dataset.id).id == old)
    check("the uploaded file is what it was", raw() == before == dataset.file_sha256)

    print("\n== the database refuses ==")
    add = ("INSERT INTO cleaning_lists (version_id, dataset_id, workspace_id, raw_sha256, engine, digest, ops, effects, checked) VALUES (%s, %s, %s, %s, 2, %s, '[]', '{}', %s)")

    def sql(space, text, *a):
        def run():
            with database.transaction(space) as conn:
                if conn.execute(text, a).rowcount == 0:
                    raise psycopg.errors.InsufficientPrivilege("no row")
        return refused(run, psycopg.Error)
    bare = versions.add(asha, dataset.id, first.frame().assign(z=2), "cleaning")
    check("(a version without a list yet, to try on)", one("SELECT count(*) FROM cleaning_lists WHERE version_id = %s", bare) == 0)
    check("a list for a version that something else made", sql(asha, add, old, dataset.id, str(asha), before, before, "verified"))
    check("a list that names another file", sql(asha, add, bare, dataset.id, str(asha), "0" * 64, before, "verified"))
    for status in ("differs", "could not check", ""):
        check(f"a list with the result “{status}”", sql(asha, add, bare, dataset.id, str(asha), before, before, status))
    check("a list from another workspace", sql(ben, add, bare, dataset.id, str(asha), before, before, "verified"))
    check("... also under its own name", sql(ben, add, bare, dataset.id, str(ben), before, before, "verified"))
    check("a list that is changed", sql(asha, "UPDATE cleaning_lists SET ops = '[]' WHERE version_id = %s", v1))
    check("a list that is taken away", sql(asha, "DELETE FROM cleaning_lists WHERE version_id = %s", v1))
    check("another workspace sees none of them", cleaning_lists.get(ben, dataset.id, v1) is None and sql(ben, "SELECT 1 FROM cleaning_lists") is not None)
    team = signed.team("Sales", asha="owner", ben="viewer")
    lead, looker = signed.space(team, "asha", "owner"), signed.space(team, "ben", "viewer")
    url = datasets.save(lead, FILE, "people.csv", "upload")
    shared = datasets.find(lead, url, "people.csv")
    theirs = versions.add(lead, shared.id, first.frame().assign(z=3), "cleaning")
    check("a list from a viewer of the workspace", sql(looker, add, theirs, shared.id, str(team), before, before, "verified"))
    check("... which an editor may add", sql(lead, add, theirs, shared.id, str(team), before, before, "verified") is None)
    check("... and the right one is accepted", sql(asha, add, bare, dataset.id, str(asha), before, before, "verified") is None)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
