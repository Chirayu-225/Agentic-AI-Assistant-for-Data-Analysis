"""
test_index_reuse.py - the same file uploaded again by a user reuses its index; a changed file does not; another
user never reaches it.

A real ChromaDB in a temporary folder; only the embedding model is a stand-in, which counts how often it is asked.
Run from the "AST 2.0" folder:   python -m tests.rag.test_index_reuse     (no model calls, no network)
"""
import hashlib

FAIL = []
USER_A, USER_B = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


V1 = b"Contact asha@example.com. The notice period is 30 days."
V2 = b"Contact asha@example.com. The notice period is 60 days."


def main():
    from rag import rag_engine as engine
    work = {"embedded": 0}

    def embed(chunks):
        work["embedded"] += 1
        return [[b / 255 for b in hashlib.sha256(c["text"].encode()).digest()[:8]] for c in chunks]
    engine.embed_chunks = embed

    def text_of(meta, user=USER_A):
        with engine.open_collection(meta["doc_id"], user) as collection:
            return collection.get(include=["documents"])["documents"][0]

    print("== the same file again ==")
    first = engine.index_document(V1, "policy.txt", USER_A)
    again = engine.index_document(V1, "policy.txt", USER_A)
    check("it is not indexed again", work["embedded"] == 1 and again["doc_id"] == first["doc_id"], work)
    check("the response says so, and the first one does not", again.get("reused") is True and "reused" not in first)
    check("the personal-data report is still returned, in full", again["piiReport"] == first["piiReport"]
          and again["piiReport"]["categories"]["EMAIL"]["count"] == 1, again["piiReport"])
    check("everything else is the same", {k: v for k, v in again.items() if k != "reused"} == first)
    again["piiReport"]["categories"].clear()
    check("changing a response does not change the stored one", engine.index_document(V1, "policy.txt", USER_A)["piiReport"] == first["piiReport"])
    renamed = engine.index_document(V1, "policy copy.txt", USER_A)
    check("the same content under another name is matched too, and keeps the new name", work["embedded"] == 1
          and renamed["filename"] == "policy copy.txt" and renamed["doc_id"] == first["doc_id"], renamed["filename"])

    print("\n== a changed file ==")
    changed = engine.index_document(V2, "policy.txt", USER_A)
    check("it is indexed again, with an id of its own", work["embedded"] == 2 and changed["doc_id"] != first["doc_id"] and "reused" not in changed)
    check("questions read the new text", "60 days" in text_of(changed), text_of(changed))
    check("the older version is kept while another upload still uses it", "30 days" in text_of(first))
    back = engine.index_document(V1, "policy.txt", USER_A)
    check("going back to the first version gives its own text, not the newer one", "30 days" in text_of(back), text_of(back))
    try:
        text_of(changed)
        check("a version no upload uses any more is deleted", False)
    except KeyError:
        check("a version no upload uses any more is deleted", True)

    print("\n== another user ==")
    before = work["embedded"]
    other = engine.index_document(V1, "policy.txt", USER_B)
    check("the same file is indexed for that user, not shared", work["embedded"] == before + 1 and "reused" not in other)
    check("under a different id", other["doc_id"] != first["doc_id"])
    engine.index_document(V2, "policy.txt", USER_B)
    check("replacing it there leaves the first user's index alone", "30 days" in text_of(back))

    print("\n== when there is nothing safe to reuse ==")
    with engine.user_index(USER_A) as index:
        engine._forget_collection(index, back["doc_id"])
    before = work["embedded"]
    rebuilt = engine.index_document(V1, "policy.txt", USER_A)
    check("an index deleted from disk is built again", work["embedded"] == before + 1 and "30 days" in text_of(rebuilt))
    from security import pii_redaction as pr
    real, pr.scan_text = pr.scan_text, lambda *a, **k: 1 / 0
    engine.index_document(b"no report for this one", "x.txt", USER_A)
    pr.scan_text = real
    check("an index without its personal-data report is not reused", engine.index_document(b"no report for this one", "x.txt", USER_A)["piiReport"] is not None)
    engine._indexed.clear()
    check("after a restart the file is simply indexed again", "reused" not in engine.index_document(V1, "policy.txt", USER_A))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
