"""
test_outside_together.py - files about people that belong together, and an AI program outside of the app that compares them. Each case let one person's
amount be worked out before (the attack after the merge, docs/build-report-mcp.md).

  * the files of a regular table: three files, small groups, other names of a column or of its values, two tables that share a file, a deletion, a cleaning
  * a column that is marked, or said to be public, after figures were given opens no other column
  * a dataset made from a join with a file about people: test_outside_joined.py, which is the other half of this one
  * the amounts are powers of two, so whatever is given says exactly whose it is about

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_together
"""
import contextlib
import io
import itertools
import json
import threading
from datetime import date, timedelta

import pandas as pd

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def few(sums) -> list:
    """Every sum or difference of up to three of the given figures that is about 1 to 4 rows."""
    found = []
    for n in (1, 2, 3):
        for some in itertools.combinations(sorted(set(sums)), n):
            for signs in itertools.product((1, -1), repeat=n - 1):
                total = abs(some[0] + sum(s * x for s, x in zip(signs, some[1:])))
                if 0 < bin(int(total)).count("1") < 5:
                    found.append((some, signs, total))
    return found


def main(joins=False):
    """joins: the part of test_outside_joined.py."""
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from fastapi.testclient import TestClient
    from llm import llm_provider
    from outside import calculate, files
    from storage import database, datasets, given_outside, saved, versions
    llm_provider._call_groq, llm_provider.fallback_configured = lambda *a, **k: "", lambda: False
    db = signed.database()
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *a: root.execute(sql, a).fetchall()
    plain, asha = TestClient(api.app), signed.client(api, "asha")
    day = date(2026, 11, 29)

    def send(method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            r = asha.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))
        return r.json()

    def tool(path, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return plain.post("/outside/" + path, content=json.dumps(body), headers={"authorization": f"Bearer {token}", "content-type": "application/json"}).json()
    send("POST", "/privacy", {"level": "standard", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    send("POST", "/privacy/outside", {"outside": "figures"})
    token = send("POST", "/outside-tokens", {"name": "Desk Helper", "rights": ["read", "compute"], "days": 7})["token"]
    space = asha.user_id
    names, batch = itertools.count(), [0]                   # the content of every case is its own: the same content is recognised as the same file

    def staff(people, **renamed):
        """(number, team, floor): the number says who it is."""
        t = pd.DataFrame([(day - timedelta(days=i % 9), f"Person {i}", team, floor, 2 ** i) for i, team, floor in people], columns=["day", "customer_name", "team", "floor", "amount"]).assign(batch=f"b{batch[0]}")
        return t.rename(columns=renamed)

    def fresh():
        batch[0] += 1

    def upload(table):
        name = f"file {next(names)}.csv"
        url = send("POST", "/upload", data=table.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send("POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send("GET", "/datasets")["datasets"] if d["name"] == name), {"fileUrl": url, "filename": name}
    regular = lambda d: send("POST", "/feeds", {"name": f"Table {next(names)}", "datasetId": d, "dateColumn": "day", "completeTo": day.isoformat()})["feed"]["id"]
    newer = lambda feed, d: send("POST", f"/feeds/{feed}/files", {"datasetId": d, "completeTo": day.isoformat(), "accept": ["older", "starts_later", "cleaned"]})

    def ask(*files, column="amount"):
        """Every sum that is given for these files: the whole, by each column, and with each condition."""
        out = []
        for d in files:
            for plan in ({}, *({"group_by": [c], "select": [{"column": c}, {"agg": "sum", "column": column, "as": "s"}]} for c in ("team", "floor")),
                         *({"filters": [{"column": c, "op": op, "value": v}]} for c, v in (("team", "East"), ("team", "West"), ("floor", "1")) for op in ("=", "!="))):
                r = tool("calculate", dataset_id=d, plan={"select": [{"agg": "sum", "column": column, "as": "s"}], **plan})
                out += [int(float(x[-1])) for x in r["rows"] if x[-1] is not None] if r["success"] else []
        return out
    team = lambda numbers, name, floor="1": [(i, name, floor) for i in numbers]
    first = [*team(range(10), "East"), *team(range(10, 20), "West")]

    if not joins:
        print("== the files of a regular table ==")
        def table_of(*files):
            files = [f.assign(batch=f"b{batch[0] + 1}") if not isinstance(f, list) else f for f in files]
            fresh()
            ids = [upload(staff(f) if isinstance(f, list) else f)[0] for f in files]
            feed = regular(ids[0])
            for d in ids[1:]:
                newer(feed, d)
            return ids, feed

        def case(label, *files, column="amount"):
            ids, feed = table_of(*files)
            given = ask(*ids)
            given += ask(*ids, column=column) if column != "amount" else []
            check(f"{label}: something is given, and nobody can be worked out", given and not few(given), few(given)[:2])
            return ids, feed
        case("three files, each pair far apart", first[:10], first[10:], [*first, (20, "East", "1")])
        case("small groups in the first file, and the group of one in the next", [(0, "North", "1"), *team(range(1, 11), "West"), *team(range(11, 23), "East")], [*team((0, 23, 24, 25, 26, 27, 28), "North"), *team(range(1, 11), "West"), *team(range(11, 23), "East")])
        case("another name of the amount", first, staff([*first, (20, "East", "1")], amount="salary"), column="salary")
        case("other names of the teams", first, [*team((*range(10), 21, 22, 23, 24, 25), "Eastern"), *team((*range(10, 20), 20), "Western")])
        case("codes as numbers and as text", [(i, "7" if t == "East" else "8", f) for i, t, f in first], [(i, "7a" if t == "East" else "8a", f) for i, t, f in [*first, (20, "West", "1")]])

        fresh()
        a, b, c = (upload(staff(f))[0] for f in (first, team(range(10, 30), "East"), [*first, (20, "East", "1")]))
        one = regular(a)
        newer(one, b)
        two = regular(b)
        newer(two, c)
        check("two regular tables that share a file count as one", (given := ask(a, b, c)) and not few(given), few(given)[:2])

        def of_two():
            ids, feed = table_of(first, [*first, (20, "East", "1")])
            return *ids, feed, ask(ids[0])
        x, y, feed, given = of_two()
        send("DELETE", f"/datasets/{x}")
        check("the first file is deleted: the other gives nothing", given and ask(y) == [] and rows("SELECT count(*) FROM outside_first WHERE dataset_id = %s", x) == [(1,)])
        x, y, feed, given = of_two()
        send("DELETE", f"/feeds/{feed}")
        check("the regular table is deleted: the same", ask(y) == [] and not few([*given, *ask(x)]))
        x, y, feed, given = of_two()
        send("DELETE", f"/datasets/{x}")
        send("DELETE", f"/feeds/{feed}")
        send("DELETE", f"/datasets/{y}")
        check("nothing is remembered when all of them are gone", rows("SELECT count(*) FROM outside_first WHERE dataset_id = ANY(%s::uuid[])", [x, y]) == [(0,)])

        fresh()
        twice = [*first, *first[:6]]
        v1, ref = upload(staff(twice))
        v2, _ = upload(staff([*twice, (20, "East", "1")]))
        feed = regular(v1)
        newer(feed, v2)
        given = ask(v1)
        before = datasets.get(space, v1)
        versions.add(space, v1, staff(first), "clean")
        check("the first file is cleaned: it is another version now, so nothing", given and ask(v1) == [] and ask(v2) == [])

        x, y, feed, given = of_two()
        again = upload(staff([*first, (20, "East", "1")]))[0]
        send("DELETE", f"/datasets/{y}")
        third = upload(staff([*first, (20, "East", "1")]))[0]
        check("a refused file is uploaded again under another name, or after a deletion: still refused", given and ask(again) == ask(third) == [])
        check("the first file uploaded again gives the same as before", ask(upload(staff(first))[0]) == given)

        p1, p2 = table_of([*team(range(16), "East"), *team(range(16, 20), "North")], [*team(range(16), "East"), *team((16, 17, 18, 19, 20), "North")])[0]
        sum_of = lambda d: tool("calculate", dataset_id=d, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}], "filters": [{"column": "team", "op": "=", "value": "North"}]})
        check("a refusal counts as the first question: the next file does not say whether a group passed 5", sum_of(p1)["success"] is False and sum_of(p2)["error"] == calculate.ONE_FILE)

        fresh()
        s1, s2 = upload(staff(first))[0], upload(staff([*first, (20, "East", "1")]))[0]
        given = ask(s2)
        feed = regular(s1)
        newer(feed, s2)
        check("figures that were given before the file belonged to the table count", given and ask(s1) == [] and ask(s2) == given)

        print("\n== both ask at the same moment ==")
        r1, r2 = table_of(first, [*first, (20, "East", "1")])[0]
        got, start = {}, threading.Barrier(8)

        def take(i):
            start.wait()
            got[i] = given_outside.first(space, datasets.get(space, (r1, r2)[i % 2]), take=True) == given_outside.YES
        threads = [threading.Thread(target=take, args=(i,)) for i in range(8)]
        [t.start() for t in threads], [t.join() for t in threads]
        check("eight at once: one of the two files", sorted({i % 2 for i, ok in got.items() if ok}) in ([0], [1]) and sum(got.values()) == 4, got)

        print("\n== marks ==")
        crossed = [*team(range(10), "East", "1"), (10, "West", "1"), *team(range(11, 22), "West", "2")]
        for label, change in {"marked as private": lambda ref: send("POST", "/privacy/column", {**ref, "column": "team", "private": True}),
                              "marked, and then not private": lambda ref: [send("POST", "/privacy/column", {**ref, "column": "team", "private": p}) for p in (True, False)]}.items():
            fresh()
            d, ref = upload(staff(crossed))
            given = ask(d)
            change(ref)
            later = ask(d)
            check(f"a column that split the figures is {label}: no other one takes its place", len(given) > 1 and not few([*given, *later]), few([*given, *later])[:2])
        fresh()
        check("... for the first time asked after a mark, the other one can be used", (lambda u: (send("POST", "/privacy/column", {**u[1], "column": "team", "private": True}), len(ask(u[0])) > 1)[1])(upload(staff(crossed))))
        ref = upload(pd.DataFrame({"customer_name": "x", "shift": ["1"] * 10 + ["2"] * 11, "GRP A": ["E"] * 11 + ["W"] * 10, "grp  a": ["E"] * 10 + ["W"] * 11, "amount": [2 ** i for i in range(21)]}))
        by = lambda d: [int(float(r[-1])) for c in tool("describe-dataset", dataset_id=d)["columns"] if c["name"].lower().startswith("grp") for t in [tool("calculate", dataset_id=d, plan={"select": [{"column": c["name"]}, {"agg": "sum", "column": "amount", "as": "s"}], "group_by": [c["name"]]})] if t["success"] for r in t["rows"]]
        given = by(ref[0])
        send("POST", "/privacy/column", {**ref[1], "column": "shift", "private": True})
        check("two names that differ in a space or a capital letter are two columns", given and not few([*given, *by(ref[0])]), (given, by(ref[0])))
        check("the names of columns are kept as hashes only", not rows("SELECT 1 FROM outside_columns WHERE figure ~ 'amount' OR columns::text ~ 'team|floor'") and rows("SELECT count(*) > 3 FROM outside_columns") == [(True,)])

    if joins:
        print("\n== a dataset made from a join ==")
        import uuid
        alone = lambda d: tool("calculate", dataset_id=d, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}], "filters": [{"column": "amount", "op": "=", "value": 4}]})["success"]
        fresh()
        source, _ = upload(staff(first))
        other, _ = upload(pd.DataFrame({"team": ["East", "West"], "land": ["Norway", "Spain"]}))
        def joined(*sources, land="", forget=False):
            item, t = uuid.uuid4(), staff(first[1:]).drop(columns="customer_name").assign(land=land or f"L{next(names)}")
            saved.save_result(space, item, saved.JOIN, "x", json.dumps({"success": True, "resultType": "table", "resultData": []}), [saved.Source(s, None) for s in sources], t)
            made = send("POST", "/multi-table/result", {"resultId": str(item), "kind": "dataset"})
            if forget:
                send("DELETE", f"/results/{item}")
            return str(datasets.find(space, made["url"], made["filename"]).id)
        j = joined(source, other)
        r = tool("calculate", dataset_id=j, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}]})
        said = tool("describe-dataset", dataset_id=j)
        check("made from a file about people: about people too, and no figures or number of rows", r == {"success": False, "error": calculate.ONE_FILE} and said["small_groups_are_shown_together"] and said["rows"] is None, (r, said))
        k = joined(other)
        check("made from other files: figures as before", len(ask(k)) > 1, ask(k))

        def quiet():
            """Nothing about people is known in it. (its id, how a page names it)"""
            return upload(staff(first).drop(columns="customer_name").assign(x=f"x{next(names)}"))
        mark = lambda ref: send("POST", "/privacy/column", {**ref, "column": "team", "private": True})
        src, ref = quiet()
        j1 = joined(src, other)
        j2, j3 = joined(j1), joined(src, forget=True)
        tabled = joined(src)
        after = quiet()[0]
        newer(regular(tabled), after)
        check("(before: single rows can be calculated in all of them)", all(alone(d) for d in (src, j1, j2, j3, tabled, after)))
        mark(ref)
        check("a column of the source is marked later: closed too, also a join of the join, one whose saved answer was deleted, and the newer data of one", not any(alone(d) for d in (j1, j2, j3, tabled, after)) and ask(j1) == ask(j2) == ask(j3) == [])
        src, sibling = quiet()[0], quiet()
        feed = regular(src)
        newer(feed, sibling[0])
        j4 = joined(src)
        src2 = quiet()[0]
        feed2, j5 = regular(src2), joined(src2)
        check("(before)", alone(j4) and alone(j5))
        mark(sibling[1])
        newer(feed2, upload(staff(first))[0])
        check("a mark in another file of the source's table, and newer data with names, reach it", not alone(j4) and not alone(j5))
        src = quiet()[0]
        j6 = joined(src, land="same")
        check("(before)", alone(j6))
        check("the same join is saved again after its source became about people: no way back", joined(source, land="same") == j6 and not alone(j6))
        s1, s2 = quiet()[0], quiet()[0]
        feed, j7 = regular(s1), joined(s1)
        newer(feed, s2)
        check("(before)", alone(s2) and alone(j7))
        versions.add(space, s1, staff(first), "clean")
        check("a later version of one file holds names: the others and the join know it at once", not alone(s2) and not alone(j7) and tool("describe-dataset", dataset_id=s2)["rows"] is None)

        fresh()
        src, sibling = quiet()[0], quiet()
        j8 = joined(src)                        # before the two files are one family
        newer(regular(sibling[0]), src)
        middle, m = quiet()
        j9 = joined(middle)
        j10 = joined(j9)
        check("(before)", alone(j8) and alone(j10))
        send("DELETE", f"/datasets/{src}")
        send("DELETE", f"/datasets/{j9}")
        mark(sibling[1])
        mark(m)
        check("the source, or the join in between, is deleted before the mark: the way back is still known", not alone(j8) and not alone(j10))

        fresh()
        s1, s2 = quiet()[0], quiet()[0]
        newer(regular(s1), s2)
        check("an arrival looks at the file, so the first question need not", rows("SELECT count(*) FROM datasets WHERE id = ANY(%s::uuid[]) AND looked_at = 'original'", [s1, s2]) == [(2,)] and given_outside.not_looked(space, s1) == [])
        listed = lambda d: next(x["rows"] for x in tool("list-data")["datasets"] if x["id"] == d)
        check("(its number of rows is listed)", listed(s2) == 20, listed(s2))
        versions.add(space, s1, staff(first), "clean")
        check("a new version of one of them: no number of rows for the others until it was looked at", listed(s2) is None)
        versions.add(space, s1, staff(first).drop(columns="customer_name"), "clean")
        real_load = files.versions.load

        def unreadable(owner, version):         # only the one with the names
            if version.number == 2:
                raise OSError("gone")
            return real_load(owner, version)
        files.versions.load = unreadable
        tool("describe-dataset", dataset_id=s1)
        files.versions.load = real_load
        check("a version that could not be read is looked at again: its names count for the others", not alone(s2))

        fresh()
        table = staff(first).drop(columns="customer_name")
        one, ref = upload(table)
        mark(ref)
        check("the same content under another name has the marks of the first, without a regular table", not alone(one) and not alone(upload(table)[0]))
        one, two = upload(table.assign(batch="later"))[0], upload(table.assign(batch="later"))
        check("(before)", alone(one) and alone(two[0]))
        mark(two[1])
        check("... and a later one", not alone(one))

    if not joins:
        print("\n== cleaned or put out in the middle ==")
        fresh()
        d, _ = upload(staff(twice))
        real = files.working_table.get

        def cleaned_now(*a):
            files.working_table.get = real
            fresh()
            versions.add(space, d, staff(first), "clean")
            return real(*a)
        files.working_table.get = cleaned_now
        r = tool("describe-dataset", dataset_id=d)
        check("a cleaning between the start and the reading: the new version is not described as the old one", r == {"success": False, "error": files.CHANGED}, r)
        files.working_table.get = cleaned_now
        r = tool("calculate", dataset_id=d, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}]})
        check("a cleaning between the start and the reading: nothing is given under the old version", r == {"success": False, "error": files.CHANGED} and files.working_table.get is real, r)
        real_run = calculate.summaries.summarise

        def cleaned_later(*a):
            out = real_run(*a)
            versions.add(space, d, staff(first[:15]), "clean")
            return out
        calculate.summaries.summarise = cleaned_later
        r = tool("calculate", dataset_id=d, plan={"select": [{"agg": "sum", "column": "amount", "as": "s"}]})
        calculate.summaries.summarise = real_run
        check("... and one during the calculation", r == {"success": False, "error": files.CHANGED}, r)

    print("\n== straight to the database ==")
    fresh()
    k, ben = upload(staff(first))[0], signed.client(api, "ben")
    with database.transaction(ben.user_id) as conn:
        first_ = conn.execute("SELECT ast_outside_first(%s, 'original', true), ast_outside_columns(%s, 'original', 'x', ARRAY['y'])", (k, k)).fetchone()
        conn.execute("SELECT ast_looked_at(%s, 'original', ARRAY['x']), ast_made_from((SELECT file_sha256 FROM datasets LIMIT 1), 'x', ARRAY[%s::uuid], true)", (k, k))
        kin = conn.execute("SELECT count(*) FROM ast_not_looked_at(%s)", (k,)).fetchone()
    check("another workspace gets and changes nothing", first_ == ("nobody", []) and kin == (0,) and rows("SELECT count(*) FROM datasets WHERE 'x' = ANY(known_private)") == [(0,)] and rows("SELECT count(*) FROM outside_columns WHERE figure = 'x'") == [(0,)], first_)
    check("the account is deleted", send("POST", "/me/delete", {"confirm": "DELETE"})["success"] and rows("SELECT (SELECT count(*) FROM outside_first) + (SELECT count(*) FROM outside_columns) + (SELECT count(*) FROM family_files) + (SELECT count(*) FROM dataset_sources)") == [(0,)])
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
