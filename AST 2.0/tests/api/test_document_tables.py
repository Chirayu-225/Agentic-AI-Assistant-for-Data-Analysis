"""
test_document_tables.py - tables taken from documents carry their document's name and are listed under it; small files have
their rows counted when they are registered.

Through the real API with two users and stand-ins for the embedding model and the table finder.
  * a new table is named "<document name> - Table 2, page 3.csv": unique for two documents, cut to fit a long name
  * tables that already exist keep their names, and are grouped under their document all the same
  * My datasets lists each table once: the main list holds the user's own files, the tables are in one group per document
  * a search finds a table inside a group and opens it, and finds a group by its document's name
  * user A never sees B's tables, groups or documents
  * the rows of a small new file are known before anybody opened it; a large or unreadable file is not counted, and its
    upload is not hurt

Run from the "AST 2.0" folder:   python -m tests.api.test_document_tables
"""
import os
import uuid
import sys

from tests.api.test_documents import index, send, start
from tests.support import signed, signing

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
LONG = "Q" * 190 + ".pdf"


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def table(n, page, body=b"item,fee\nbase,900\nlate,45\n"):
    return {"title": f"Table {n} (page {page})", "page": page, "row_count": 2, "col_count": 2, "preview": [{"item": "base", "fee": 900}], "csv_bytes": body}


def main():
    signed.database()
    api = start()
    from ingestion import table_extraction
    from storage import documents
    SHAPES = {"NorthPeak_FY2025_Corporate_Report.pdf": [table(1, 1), table(2, 3), table(3, 3, b"a,b\n1,2\n")],
              "Other report.pdf": [table(1, 1), table(2, 2)], LONG: [table(1, 4)]}
    table_extraction.extract_tables_from_pdf = lambda data, name: [dict(t) for t in SHAPES[name]]
    asha = signed.client(api)
    ben = asha.another("ben")
    upload = lambda who, data, name: who.post("/upload", content=data if isinstance(data, bytes) else data.encode(), headers={**H, "x-filename": name}).json()["url"]
    north, other = "NorthPeak_FY2025_Corporate_Report.pdf", "Other report.pdf"
    for name, text in ((north, "North revenue grew."), (other, "Other text here."), (LONG, "A very long name.")):
        r = index(asha, upload(asha, text, name), name)["result"]
        check(f"(indexed {name[:20]})", r["success"] and len(r["tables"]) == len(SHAPES[name]), r)
    index(ben, upload(ben, "North revenue grew.", north), north)

    print("== the names ==")
    listing = lambda who=asha, q="": send(who, "/datasets" + q).json()
    everything = lambda who=asha: [t for g in listing(who)["groups"] for t in g["tables"]]
    names = sorted(t["name"] for t in everything())
    check("a table is named after its document, its number and its page", f"{north} - Table 2, page 3.csv" in names and f"{north} - Table 1, page 1.csv" in names, names)
    check("two documents with tables: every name is different", len(names) == len(set(names)) == 6, names)
    long_name = next(n for n in names if n.startswith("QQQ"))
    check("a long document name is cut, never the ending: 200 letters at most", len(long_name) <= 200 and long_name.endswith(" - Table 1, page 4.csv"), (len(long_name), long_name[-30:]))
    check("the document's own record keeps each table's name and address", [t["name"] for t in documents.get(signed.user_id("asha"),
          next(d["id"] for d in send(asha, "/documents").json()["documents"] if d["name"] == north)).tables][:2] == [f"{north} - Table 1, page 1.csv", f"{north} - Table 2, page 3.csv"])

    print("\n== tables that were there before keep their names ==")
    old_url = api.datasets.save(signed.user_id("asha"), b"x,y\n1,2\n", "Table 1 (page 1).csv", "document_table", (1, 2))
    api.documents.claim(signed.user_id("asha"), "c" * 64, "old report.pdf", True, lambda j: False)
    doc = next(d for d in documents.list_all(signed.user_id("asha"))[0] if d.name == "old report.pdf")
    documents.finish(signed.user_id("asha"), doc.id, {"chunk_count": 1}, [{"title": "Table 1 (page 1)", "page": 1, "url": old_url}], uuid.uuid4())
    got = {g["documentName"]: [t["name"] for t in g["tables"]] for g in listing()["groups"]}
    check("an older table is still named as it was, and is listed under its document", got["old report.pdf"] == ["Table 1 (page 1).csv"], got)

    print("\n== the grouped list ==")
    page = listing()
    check("the main list has none of the tables from documents", not [d for d in page["datasets"] if d["source"] == "document_table"] and page["total"] == len(page["datasets"]), page["datasets"])
    check("one group for each document, closed until a search, with its number of tables", {g["documentName"]: (g["total"], g["open"]) for g in page["groups"]}
          == {north: (3, False), other: (2, False), LONG: (1, False), "old report.pdf": (1, False)}, [(g["documentName"], g["total"], g["open"]) for g in page["groups"]])
    all_names = [d["name"] for d in page["datasets"]] + [t["name"] for g in page["groups"] for t in g["tables"]]
    check("each table is listed once", len(all_names) == len(set(all_names)) == len(page["datasets"]) + 7, all_names)
    check("the tables of one document are in the order of the document", [t["name"] for t in next(g for g in page["groups"] if g["documentName"] == north)["tables"]]
          == [f"{north} - Table {n}, page {p}.csv" for n, p in ((1, 1), (2, 3), (3, 3))])
    own = upload(asha, "a,b\n1,2\n3,4\n", "mine.csv")
    check("her own file is in the main list, and the tables stay in their groups", [d["name"] for d in listing()["datasets"]] == ["mine.csv"] and len(listing()["groups"]) == 4, listing())

    print("\n== search ==")
    found = listing(q="?search=page 3")
    check("a table inside a group is found, and its group opens", [(g["documentName"], g["open"], [t["name"] for t in g["tables"]], g["total"]) for g in found["groups"]]
          == [(north, True, [f"{north} - Table 2, page 3.csv", f"{north} - Table 3, page 3.csv"], 3)] and found["datasets"] == [], found)
    byname = listing(q="?search=other REPORT")
    check("a document's name finds its group, with all its tables", [(g["documentName"], len(g["tables"]), g["open"]) for g in byname["groups"]] == [(other, 2, True)], byname["groups"])
    check("a table of the old kind is found too", [g["documentName"] for g in listing(q="?search=Table 1 (page 1)")["groups"]] == ["old report.pdf"])
    check("nothing matches: nothing is listed", listing(q="?search=zzzz")["groups"] == [] and listing(q="?search=zzzz")["datasets"] == [])
    check("a search for her own file leaves the groups out", [d["name"] for d in listing(q="?search=mine")["datasets"]] == ["mine.csv"] and listing(q="?search=mine")["groups"] == [])

    print("\n== user A against user B ==")
    his = listing(ben)
    check("Ben has one group, his own, and none of her files", [(g["documentName"], g["total"]) for g in his["groups"]] == [(north, 3)] and his["datasets"] == [], his)
    mine, theirs = [t["id"] for t in everything(asha)], [t["id"] for t in everything(ben)]
    check("... with tables of his own, though the contents are the same", not set(mine) & set(theirs) and len(theirs) == 3)
    check("her search for his table shows only her own", all(t["id"] in mine for g in listing(q="?search=Table 2")["groups"] for t in g["tables"]))
    check("his search for her other documents finds nothing", listing(ben, "?search=other")["groups"] == [] and listing(ben, "?search=QQQ")["groups"] == [])
    opened = send(ben, f"/datasets/{mine[0]}/open", {}).json()
    check("he cannot open one of her tables by its id", opened["success"] is False)

    again = index(asha, upload(asha, "North revenue grew a little more.", north), north)["result"]
    after = listing()
    placed = [t["name"] for g in after["groups"] for t in g["tables"]]
    check("a second document of the same name with the same tables: each table is still listed once", again["success"] and len(placed) == len(set(placed)) == len(names) + 1, placed)

    print("\n== the rows of small files ==")
    def rows_of(who, name):
        return next((d["rows"], d["columns"], d["versions"]) for d in listing(who)["datasets"] if d["name"] == name)
    check("a small upload: rows and columns are known before anything opened it", rows_of(asha, "mine.csv") == (2, 2, 1), rows_of(asha, "mine.csv"))
    send(asha, "/profile", {"fileUrl": own, "filename": "mine.csv"})
    check("... and opening it later does not make a second version", rows_of(asha, "mine.csv") == (2, 2, 1))
    old_limit = dict(api.ROW_COUNT_MAX_BYTES)
    api.ROW_COUNT_MAX_BYTES[".csv"] = 40
    upload(asha, "x,y\n" + "1,2\n" * 30, "large.csv")
    api.ROW_COUNT_MAX_BYTES.update(old_limit)
    check("a file over the limit is not counted, and says so in words in the list", rows_of(asha, "large.csv")[0] is None)
    bad = upload(asha, b"this is not a spreadsheet", "broken.xlsx")
    check("a file that cannot be read is not counted, and its upload still worked", bad.startswith("local://") and rows_of(asha, "broken.xlsx")[0] is None)
    upload(asha, "words", "memo.docx")
    check("a document is not read as a table", "memo.docx" not in [d["name"] for d in listing()["datasets"]])
    same = upload(asha, "a,b\n1,2\n3,4\n", "mine.csv")
    check("the same file again changes nothing", same == own and rows_of(asha, "mine.csv") == (2, 2, 1))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    sys.exit(main())
