"""
Functional proof for the per-user isolation fix (#4), with the real embedding model and no chat model.

Confirms:
  1. Two different users uploading a file with the exact same name get
     different doc_ids and different indexes.
  2. User B cannot read User A's document with User A's id. That is
     enforced in two places, and each is tested where it is:
       - storage/documents.py: a document is looked up by its id AND its
         workspace, and row-level security hides the row as well. Every
         /rag route goes through it, so it is tested through the API.
       - rag/index_files.py: an index is opened in the folder of the
         user who asks, so A's index name opens nothing for B.
     B's answer is the same as for an id that never existed, and no
     model is asked.
  3. The LLM code-gen cache is scoped by session_id — two different
     sessions asking the identical prompt do NOT share a cached answer,
     while the same session asking twice DOES hit the cache (no wasted
     API call).

Exit code: 0 every check passed, 1 a check failed, 77 a part could not run
(a package, the embedding model or PostgreSQL's program files are missing).

Run: python -m tests.rag.test_isolation
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import time
import uuid

from tests.support import postgres as pg
from tests.support.fake_ai import declared

from storage.space import personal

os.environ["RATE_LIMIT_ENABLED"] = "0"
USER_A, USER_B = personal("00000000-0000-0000-0000-00000000000a"), personal("00000000-0000-0000-0000-00000000000b")
FILENAME = "quarterly_report.txt"
CONTENT_A = b"User A's confidential Q3 revenue figures: $4.2M, up 12% YoY."
CONTENT_B = b"User B's totally different content about hiking trails."
FAIL, SKIP = [], []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def skip(why):
    print(f"[SKIPPED] {why}")
    SKIP.append(why)


def part(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def missing(*packages):
    return [p for p in packages if importlib.util.find_spec(p) is None]


def test_rag_isolation():
    part("PART 1 — RAG document isolation across two 'users'")
    from rag.rag_engine import index_document, retrieve
    from rag.rag_service import NOT_FOUND, answer_question, get_insights

    meta_a = index_document(CONTENT_A, FILENAME, namespace=USER_A)
    meta_b = index_document(CONTENT_B, FILENAME, namespace=USER_B)
    check("different doc_ids for the same filename across two users", meta_a["doc_id"] != meta_b["doc_id"], meta_a["doc_id"])

    own_a = retrieve(meta_a["doc_id"], "revenue figures", top_k=1, owner=USER_A)
    check("User A gets their own content back", own_a and "4.2M" in own_a[0], own_a)
    own_b = retrieve(meta_b["doc_id"], "hiking trails", top_k=1, owner=USER_B)
    check("User B gets their own content back", own_b and "hiking" in own_b[0], own_b)

    for doc, user, whose in ((meta_a, USER_B, "A's"), (meta_b, USER_A, "B's")):
        try:
            got = retrieve(doc["doc_id"], "anything", top_k=1, owner=user)
        except KeyError:
            got = None
        check(f"the other user cannot open {whose} index, even with its name", got is None, got)
        gone = {"success": False, "error": NOT_FOUND}
        check("... nor ask about it or get its insights", answer_question(doc["doc_id"], "anything", FILENAME, user) == gone
              and get_insights(doc["doc_id"], FILENAME, user) == gone)


def test_api_isolation():
    part("PART 3 — the same through the API, with User A's document id")
    from tests.support import signed, signing
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from rag import rag_engine as engine
    from storage import database, documents
    headers, prompts = {"x-service-secret": signing.SERVICE_SECRET}, []
    api.start_warmup = lambda: None

    def model(prompt, *a, **k):
        prompts.append(prompt)
        return "An answer [Passage 1]."
    engine.llm_chat_call = model
    a = signed.client(api)
    b = a.another("ben")
    worker = signed.worker()

    def send(who, path, **body):
        return who.post(path, json=body, headers=headers).json()

    def indexed(who, content):
        url = who.post("/upload", content=content, headers={**headers, "x-filename": FILENAME}).json()["url"]
        job = send(who, "/rag/index/start", fileUrl=url, filename=FILENAME)
        end = time.monotonic() + 60
        while "result" not in job and time.monotonic() < end:
            time.sleep(0.05)
            job = {**job, **send(who, "/rag/index/status", jobId=job["jobId"])}
        return job["result"]["documentId"]

    try:
        doc_a, doc_b = indexed(a, CONTENT_A), indexed(b, CONTENT_B)
    finally:
        worker.end()
    check("the two users' documents have different ids", doc_a != doc_b)

    for who, doc, name, own in ((a, doc_a, "A", "4.2M"), (b, doc_b, "B", "hiking")):
        prompts.clear()
        r = send(who, "/rag/query", docId=doc, filename=FILENAME, query="What does it say?")
        check(f"User {name} can ask about their own document", r["success"] and len(prompts) == 1 and own in prompts[0], r)

    prompts.clear()
    for who, doc, name, secret in ((b, doc_a, "B", "4.2M"), (a, doc_b, "A", "hiking")):
        for path, extra in (("/rag/query", {"query": "What does it say?"}), ("/rag/insights", {})):
            theirs = send(who, path, docId=doc, filename=FILENAME, **extra)
            nobodys = send(who, path, docId=str(uuid.uuid4()), filename=FILENAME, **extra)
            check(f"{path}: User {name} gets nothing with the other user's id, and the same answer as for an unknown one",
                  theirs["success"] is False and theirs == nobodys and secret not in json.dumps(theirs), theirs)
    check("no model was asked about somebody else's document", prompts == [], len(prompts))

    check("the lookup finds it for User A only", documents.get(a.user_id, doc_a) is not None and documents.get(b.user_id, doc_a) is None)
    count = "SELECT count(*) FROM documents WHERE id = %s"
    seen = []
    for who in (a, b):
        with database.transaction(who.user_id) as conn:
            seen.append(conn.execute(count, (doc_a,)).fetchone()[0])
    check("a query that names no owner: the database hides the row from User B", seen == [1, 0], seen)


def test_cache_isolation():
    part("PART 2 — LLM code-gen cache isolation across two sessions")
    from llm import llm_provider

    call_count = {"n": 0}
    real_call = llm_provider._call

    def fake_call(prompt, temperature, model, max_tokens=2048):
        call_count["n"] += 1
        return f"generated-code-response-#{call_count['n']}"

    llm_provider._call = fake_call
    llm_provider.cached_llm_call.clear()  # start from a clean cache

    try:
        prompt = "generate pandas code for: average sales by category"
        r1 = llm_provider.llm_code_call(declared(prompt), temperature=0.1, session_id="session_userA")
        r2 = llm_provider.llm_code_call(declared(prompt), temperature=0.1, session_id="session_userB")
        r3 = llm_provider.llm_code_call(declared(prompt), temperature=0.1, session_id="session_userA")
        check("exactly 2 underlying calls, one per session", call_count["n"] == 2, call_count["n"])
        check("different sessions never share a cache entry", r1 != r2, r1)
        check("the same session reuses its own cache entry (no wasted API call)", r1 == r3, (r1, r3))
    finally:
        llm_provider._call = real_call


def embedding_is_missing():
    """Why the real embedding model cannot be used here, or None."""
    packages = missing("numpy", "sentence_transformers")
    if packages:
        return "not installed: " + ", ".join(packages)
    from rag.rag_engine import get_embed_model
    try:
        get_embed_model()
    except OSError as e:                # how the library says that the model is neither on this computer nor reachable
        return f"the embedding model could not be loaded ({type(e).__name__})"
    return None


def main():
    no_embedding = embedding_is_missing()
    if no_embedding:
        skip(f"part 1: {no_embedding}")
    else:
        test_rag_isolation()

    absent = missing("groq")
    if absent:
        skip("part 2: not installed: " + ", ".join(absent))
    else:
        test_cache_isolation()

    # Last: once api is imported, a model call without a signed-in user is refused, and part 2 has none.
    absent = missing("fastapi", "psycopg", "psycopg_pool", "jwt")
    if no_embedding:
        skip(f"part 3: {no_embedding}")
    elif absent:
        skip("part 3: not installed: " + ", ".join(absent))
    elif not pg.available():
        skip(f"part 3: PostgreSQL's program files were not found in {pg.bin_dir()}")
    else:
        test_api_isolation()

    print()
    if FAIL:
        print(f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
        return 1
    if SKIP:
        print("SKIPPED - " + "; ".join(SKIP))
        return pg.SKIPPED
    print("DONE - all checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
