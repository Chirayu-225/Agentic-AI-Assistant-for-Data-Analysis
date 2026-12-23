"""
test_versions.py - every state of a dataset is kept, never changed, and belongs to one user.

On a throwaway PostgreSQL, with the role the app uses:
  * a table comes back exactly as it was saved: values, types, column names, row numbers
  * numbering, parents, the same step again, two changes at the same moment
  * a recorded version cannot be changed: refused by the database, for the app and for the owner of the tables
  * a file with one altered byte, a missing file and an altered original are noticed and never used
  * a stop between writing and recording leaves no version, and the next start removes the file
  * with the database's row rules switched off, the app's own queries still keep two users apart
  * a file of more than 50 MB

Run from the "AST 2.0" folder:   python -m tests.storage.test_versions
"""
from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import glob
import io
import os
import threading
import time

import numpy as np
import pandas as pd

from tests import ROOT
from tests.support import signed

FAIL: list[str] = []
CSV = b"region,amount\nnorth,10\nsouth,20\nnorth,30\n"


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def raises(fn, *kinds):
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            fn()
    except kinds as e:
        return e
    return None


def main():
    db = signed.database()
    import psycopg
    from auth import accounts
    from data_cleaning.cleaning import rule_based_clean
    from ingestion.file_reader import read_tabular_file
    from storage import database, datasets, local_store, session_cache, versions, working_table
    asha, ben = signed.user_id("asha"), signed.user_id("ben")

    print("== a table comes back as it was ==")

    def back(df):
        out = io.BytesIO()
        versions._write(df, out)
        return versions._read(out.getvalue())
    frames = {
        "numbers, text, dates and blanks": pd.DataFrame({"n": [1.5, np.nan, 3], "i": [1, 2, 3], "t": ["a", None, "é"], "d": pd.to_datetime(["2024-01-01", None, "2024-03-01"]), "b": [True, False, True]}),
        "row numbers with gaps": pd.DataFrame({"a": [1, 2, 3]}, index=[0, 5, 9]),
        "nullable whole numbers and flags": pd.DataFrame({"i": pd.array([1, None, 3], dtype="Int64"), "b": pd.array([True, None, False], dtype="boolean")}),
        "a column mixing kinds": pd.DataFrame({"m": pd.Series([1, "two", 3.5, None, True, pd.Timestamp("2024-01-02 03:04:05"), dt.date(2024, 5, 6), dt.time(7, 8), decimal.Decimal("9.10")], dtype=object)}),
        "two columns with one name, and a number as a name": pd.DataFrame([[1, "x", 2.5]], columns=["a", "a", 7]),
        "text kept as objects": pd.DataFrame({"t": pd.Series(["a", np.nan, "b"], dtype=object)}),
        "no rows": pd.DataFrame({"a": pd.Series([], dtype="float64"), "b": pd.Series([], dtype="str")}),
    }
    for label, df in frames.items():
        try:
            pd.testing.assert_frame_equal(back(df), df)
            check(label, True)
        except AssertionError as e:
            check(label, False, e)
    mixed = back(frames["a column mixing kinds"])["m"].tolist()
    check("... each cell with its own kind", [type(v).__name__ for v in mixed] == ["int", "str", "float", "NoneType", "bool", "Timestamp", "date", "time", "Decimal"], mixed)
    for path in sorted(glob.glob(os.path.join(ROOT, "eval_data", "**", "*.csv"), recursive=True))[:40]:
        if os.path.getsize(path) > 3_000_000 or "questions" in path:
            continue
        with open(path, "rb") as f:
            data = f.read()
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                cleaned = rule_based_clean(read_tabular_file(data, "x.csv"))[0]
            except Exception:
                continue
        try:
            pd.testing.assert_frame_equal(back(cleaned), cleaned)
            same = True
        except AssertionError as e:
            same = e
        check(f"a cleaned table: {os.path.basename(path)}", same is True, same)

    print("\n== versions of a dataset ==")
    url = datasets.save(asha, CSV, "sales.csv", "upload")
    d = lambda who=asha, name="sales.csv", u=url: datasets.find(who, u, name)
    check("before the file was read there is no version yet, and it counts as one", d().version is None and d().version_count == 1)
    first = pd.DataFrame({"region": ["north", "south", "north"], "amount": [10.0, 20, 30]})
    versions.add(asha, d().id, first, "agent", from_original=True)
    check("a change makes version 2, on top of the original", [(v.number, v.kind) for v in versions.history(asha, d().id)] == [(1, "upload"), (2, "agent")] and d().version.number == 2)
    second, third = first[first["amount"] > 10], first.assign(amount=1.0)
    versions.add(asha, d().id, second, "duplicates")
    versions.add(asha, d().id, third, "fill", from_original=True)
    h = versions.history(asha, d().id)
    check("each knows the one it was made from", [v.parent_id for v in h] == [None, h[0].id, h[1].id, h[0].id] and d().version.id == h[3].id, h)
    check("rows and columns are recorded", (h[2].rows, h[2].columns) == (2, 2))
    check("an earlier version still holds the earlier table", versions.load(asha, h[1]).equals(first) and versions.load(asha, h[2]).equals(second))
    files = lambda who=asha: sorted(os.listdir(versions.folder(who)))
    check("one file for each, named after its version", files() == sorted(f"{v.id}.parquet" for v in h[1:]), files())
    check("... the original is the uploaded file itself", h[0].path == f"users/{asha}/uploads/{url[8:]}.bin" and h[0].sha256 == d().file_sha256)
    versions.add(asha, d().id, first, "agent", from_original=True)
    check("the same step with the same result goes back to its version, without a copy", len(versions.history(asha, d().id)) == 4 and d().version.id == h[1].id and len(files()) == 3)
    again = datasets.save(asha, CSV, "sales.csv", "upload")
    check("uploading the same file again finds the same dataset, on its current version", again == url and datasets.list_all(asha)[1] == 1 and d().version.id == h[1].id)
    datasets.save(asha, CSV, "other name.csv", "upload")
    check("under another name it is another dataset", datasets.list_all(asha)[1] == 2 and d(name="other name.csv").version is None)
    datasets.save(ben, CSV, "sales.csv", "upload")
    check("another user's copy is another dataset, without her versions", d(ben).id != d().id and d(ben).version is None and len(versions.history(ben, d(ben).id)) == 0)
    target = d(name="other name.csv").id
    threads = [threading.Thread(target=versions.add, args=(asha, target, first.assign(amount=float(i)), "fill")) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    check("changes at the same moment take turns", [v.number for v in versions.history(asha, target)] == list(range(1, 8)), versions.history(asha, target))

    print("\n== a version is never changed ==")
    for role, label in (("ast_app", "the app"), ("ast_owner", "the owner of the tables")):
        for sql in ("UPDATE dataset_versions SET row_count = 999 WHERE id = %s", "UPDATE dataset_versions SET content_sha256 = repeat('0', 64) WHERE id = %s"):
            with db.connect(role) as c:
                c.execute("SELECT set_config('ast.user_id', %s, true), set_config('ast.workspace_id', %s, true)", (asha, asha))
                e = raises(lambda: c.execute(sql, (h[1].id,)), psycopg.Error)
                check(f"{label}: {sql[28:52].strip()}... is refused", e is not None and ("immutable" in str(e) or "permission denied" in str(e)), e)
    for sql in ("DELETE FROM dataset_versions", "DELETE FROM datasets"):
        check(f"the app may not {sql.lower()}", raises(lambda: _app(database, asha, sql), psycopg.errors.InsufficientPrivilege) is not None)
    check("after all of it version 2 is the same", versions.history(asha, d().id)[1] == h[1] and versions.load(asha, h[1]).equals(first))
    with open(os.path.join(versions.folder(asha), files()[0]), "rb") as f:
        was = f.read()
    real, versions.uuid.uuid4 = versions.uuid.uuid4, lambda: versions.uuid.UUID(files()[0][:-8])
    e = raises(lambda: versions.add(asha, d().id, first.assign(amount=123.0), "scale"), OSError, psycopg.Error)
    versions.uuid.uuid4 = real
    with open(os.path.join(versions.folder(asha), files()[0]), "rb") as f:
        check("even with an id that is taken, its file is not written over", e is not None and f.read() == was and not [n for n in files() if n.endswith(".part")], e)

    print("\n== an altered file ==")
    key = working_table.key(url, d().id)
    path = os.path.join(versions.folder(asha), f"{h[1].id}.parquet")
    with open(path, "rb") as f:
        good = f.read()
    for label, bad in {"one altered byte": good[:200] + bytes([good[200] ^ 1]) + good[201:], "cut short": good[:-5], "missing": None}.items():
        os.remove(path)
        if bad is not None:
            with open(path, "wb") as f:
                f.write(bad)
        session_cache.clear()
        e = raises(lambda: working_table.get(asha, key), versions.Damaged)
        check(f"{label}: noticed, and said in plain words", e is not None and str(e).startswith("Version 2 of this dataset was changed or damaged outside the app"), e)
    versions.add(asha, d().id, first, "agent", from_original=True)
    session_cache.clear()
    check("the same step again puts the file back, for the same version", d().version.id == h[1].id and working_table.get(asha, key).cleaned_df.equals(first))
    original = os.path.join(local_store.upload_dir(asha), url[8:] + ".bin")
    with open(original, "wb") as f:
        f.write(CSV.replace(b"10", b"99"))
    with contextlib.redirect_stdout(io.StringIO()):
        gone = local_store.load(url, asha)
    datasets.save(asha, CSV, "sales.csv", "upload")
    check("an altered original is not used, and uploading it again repairs it", gone is None and local_store.load(url, asha) == CSV)

    print("\n== a stop between writing and recording ==")
    order = []
    real_insert = versions._insert

    def watched(conn, owner, dataset_id, version_id, number, parent, kind, sha, rows, columns, file_path):
        there = os.path.join(local_store.data_dir(), *file_path.split("/"))
        if number > 1:
            with open(there, "rb") as f:
                order.append(os.path.isfile(there) and versions.hashlib.sha256(f.read()).hexdigest() == sha)
        return real_insert(conn, owner, dataset_id, version_id, number, parent, kind, sha, rows, columns, file_path)
    versions._insert = watched
    e = raises(lambda: versions.add(asha, d().id, first.assign(amount=7.5), "fill"), OSError)
    check("a version is recorded only when its whole file is in place under its final name", e is None and order == [True], (order, e))
    before, count = files(), len(versions.history(asha, d().id))

    def stop(*a, **k):
        raise KeyboardInterrupt
    versions._insert = stop
    check("(the app is stopped just before the record)", raises(lambda: versions.add(asha, d().id, first.assign(amount=8.5), "fill"), KeyboardInterrupt) is not None)
    versions._insert = real_insert
    real_current, versions._make_current = versions._make_current, stop
    raises(lambda: versions.add(asha, d().id, first.assign(amount=9.5), "fill"), KeyboardInterrupt)
    versions._make_current = real_current
    real_write, versions._write = versions._write, lambda df, out: (out.write(b"half"), stop())
    raises(lambda: versions.add(asha, d().id, first, "scale"), KeyboardInterrupt)
    versions._write = real_write
    orphans = set(files()) - set(before)
    check("no version appears, not even half of one", len(versions.history(asha, d().id)) == count and len(orphans) == 2, (count, orphans))
    with open(os.path.join(versions.folder(asha), "v_left.part"), "wb") as f:
        f.write(b"half")
    check("files that are only just arriving are left alone", datasets.sweep(accounts.is_known) == 0 and orphans <= set(files()))
    for n in (*files(), "../uploads/" + url[8:] + ".bin"):
        os.utime(os.path.join(versions.folder(asha), n), (time.time() - 7200,) * 2)
    check("the next start removes the orphans and the unfinished file", datasets.sweep(accounts.is_known) == 3 and files() == before, files())
    check("... and every recorded version can still be read", all(versions.load(asha, v) is not None for v in versions.history(asha, d().id)[1:]) and local_store.load(url, asha) == CSV)

    print("\n== two users ==")
    hers = d()
    for label, fn in {"read a dataset": lambda: datasets.get(ben, hers.id), "read its versions": lambda: versions.history(ben, hers.id) or None, "find its current version": lambda: versions.current(ben, hers.id)}.items():
        check(f"Ben cannot {label}", fn() is None)

    def attempts():
        own = datasets.list_all(ben)
        assert raises(lambda: datasets.rename(ben, hers, "taken.csv"), datasets.RenameRefused), "it was renamed"
        return (own[1], [x.name for x in own[0]], datasets.get(ben, hers.id), versions.history(ben, hers.id), versions.current(ben, hers.id),
                {p for p in datasets.recorded(ben) if not p.startswith("uploads/")}, type(raises(lambda: versions.add(ben, hers.id, first, "fill"), versions.Gone)).__name__, files(ben))
    wanted = (1, ["sales.csv"], None, [], None, set(), "Gone", [])
    got = attempts()
    check("he lists, renames, reads and adds to nothing of hers", got == wanted and d().name == "sales.csv", got)
    with database.transaction(ben) as c:
        seen = [c.execute(f"SELECT count(*) FROM {t} WHERE workspace_id = %s", (asha,)).fetchone()[0] for t in ("datasets", "dataset_versions")]
    check("the database's rules alone: a query that forgets the owner sees nothing of hers", seen == [0, 0], seen)
    with db.connect("ast_owner") as c:
        c.execute("ALTER TABLE datasets DISABLE ROW LEVEL SECURITY; ALTER TABLE dataset_versions DISABLE ROW LEVEL SECURITY")
    got = attempts()
    check("the same with the database's row rules switched off: the app's own queries name the owner", got == wanted and d().name == "sales.csv" and d() == hers, got)
    with db.connect("ast_owner") as c:
        c.execute("ALTER TABLE datasets ENABLE ROW LEVEL SECURITY; ALTER TABLE dataset_versions ENABLE ROW LEVEL SECURITY")

    print("\n== a large file ==")
    n = 1_500_000
    big = pd.DataFrame({"id": np.arange(n), "amount": np.arange(n) * 1.25, "text": np.char.add("customer number ", (np.arange(n) % 50_000).astype(str))}).to_csv(index=False).encode()
    check("(it is over 50 MB)", len(big) > 50 * 1024 * 1024, len(big))
    u = datasets.save(ben, big, "big.csv", "upload", (n, 3))
    b = datasets.find(ben, u, "big.csv")
    check("it is stored whole, with its size", b.bytes == len(big) and b.version.rows == n and local_store.load(u, ben) == big)
    rng = np.random.default_rng(0)
    table = pd.DataFrame({f"c{i}": rng.random(1_000_000) for i in range(8)})
    versions.add(ben, b.id, table, "fill")
    session_cache.clear()
    size = os.path.getsize(os.path.join(versions.folder(ben), files(ben)[0]))
    check("a version of more than 50 MB too, with nothing left out", size > 50 * 1024 * 1024 and working_table.get(ben, working_table.key(u, b.id)).cleaned_df.equals(table), size)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _app(database, owner, sql):
    with database.transaction(owner) as c:
        c.execute(sql)


if __name__ == "__main__":
    main()
