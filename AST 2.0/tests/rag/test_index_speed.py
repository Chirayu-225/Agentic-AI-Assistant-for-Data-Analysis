"""
test_index_speed.py - indexing a document starts quickly and ends in bounded time.

Checked:
  * the PDF and table worker processes do not load torch, sentence_transformers, chromadb or transformers
  * the PDF text is exactly what the previous code produced
  * the 60 s worker limit still stops a stuck worker
  * /health answers while the startup warm-up is running, and a failing warm-up does not stop startup
  * the embedding model is read from the local copy when there is one, and downloaded as before when there is not
  * indexing past its limit returns the plain message, and the abandoned run stores nothing

Run from the "AST 2.0" folder:   python -m tests.rag.test_index_speed     (no model calls, no network)
"""
import contextlib
import io
import multiprocessing as mp
import os
import sys
import tempfile
import threading
import time

FAIL = []
HEAVY = ("torch", "sentence_transformers", "chromadb", "transformers")
SECRET = "s3cret-for-tests"
PLAIN = "Indexing took too long. Try a smaller file or try again."


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


# ── run inside the worker process ─────────────────────────────────────────
def probe(func, *args):
    value = func(*args)
    return value, [m for m in HEAVY if m in sys.modules]


def stuck():
    time.sleep(600)


# ── test PDFs ─────────────────────────────────────────────────────────────
def make_pdf(pages):
    """A small valid PDF; `pages` is a list of pages, each a list of text lines."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        esc = (ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines)
        data = ("BT /F1 10 Tf 14 TL 50 780 Td " + " ".join(f"({ln}) Tj T*" for ln in esc) + " ET").encode("latin-1")
        n = len(objs) + 1
        kids.append(f"{n} 0 R")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {n + 1} 0 R >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


def test_pdfs():
    return {
        "2 pages": make_pdf([[f"Page {p} line {i}: revenue {i * 7} units" for i in range(30)] for p in (1, 2)]),
        "40 pages": make_pdf([[f"Section {p}.{i} supplier risk and delivery {p * i}" for i in range(40)]
                              for p in range(1, 41)]),
        "resume": make_pdf([["Asha Verma", "asha@example.com  |  +91 90000 00000", "", "EDUCATION",
                             "B.E. Computer Science (Data Science), May 2027", "SKILLS", "Python, SQL; React (Next.js)",
                             "PROJECTS", "- Triage pipeline: cut review time by 40%", "CERTIFICATIONS", "Advanced SQL"]]),
    }


def previous_parse_pdf(file_bytes):
    """The function as it was in rag_engine before it moved to ingestion/pdf_text.py."""
    from io import BytesIO
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(file_bytes))
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if text.strip():
            pages.append(f"[Page {i + 1}]\n{text.strip()}")
    return "\n\n".join(pages)


def main():
    os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="index_speed_"), "audit.jsonl")
    os.environ["RATE_LIMIT_ENABLED"] = "0"

    from ingestion import pdf_limits
    from ingestion import table_extraction
    from rag import rag_engine as engine

    pdf_limits._START_METHOD = "spawn"      # a forked child would inherit this process's modules and prove nothing
    pdfs = test_pdfs()

    # 1. what the app hands to the worker, and what that worker ends up loading
    handed = []
    real = pdf_limits.run_with_timeout
    pdf_limits.run_with_timeout = lambda func, args=(), kwargs=None, **k: handed.append((func, k)) or \
        pdf_limits.TimedResult(success=True, value="x")
    engine.parse_document(pdfs["2 pages"], "a.pdf")
    pdf_limits.run_with_timeout = real
    func, extra = handed[0]
    check("the app hands the worker the light PDF function", func.__module__ == "ingestion.pdf_text", func.__module__)
    check("... with the default limit of 60 s", not extra and pdf_limits.DEFAULT_PDF_TIMEOUT_SECONDS == 60, str(extra))

    for name, data in pdfs.items():
        r = real(probe, args=(func, data))
        text, loaded = r.value if r.success else ("", ["worker failed: " + r.error])
        check(f"{name}: the PDF worker loads none of {', '.join(HEAVY)}", r.success and loaded == [], str(loaded))
        before = previous_parse_pdf(data)
        check(f"{name}: the text is identical to before ({len(before)} characters)",
              bool(before) and text == before and engine.parse_document(data, "a.pdf") == before)

    r = real(probe, args=(table_extraction._extract_tables_from_pdf_impl, pdfs["2 pages"], "a.pdf"))
    check("the table worker loads none of them either", r.success and r.value[1] == [], str(r.value or r.error))

    # 2. a stuck worker is still stopped
    started = time.time()
    r = real(stuck, timeout_seconds=5)
    check("a stuck worker is stopped at the limit", r.timed_out and not r.success and time.time() - started < 30,
          f"{time.time() - started:.1f}s {r}")
    check("... and no worker process is left behind", not mp.active_children(), str(mp.active_children()))

    # 3. warm-up at startup
    import api
    from fastapi.testclient import TestClient
    from tests.support import signed

    api.SERVICE_SECRET = SECRET
    real_get = engine.get_embed_model
    release, entered = threading.Event(), threading.Event()
    engine.get_embed_model = lambda: entered.set() or release.wait(30)
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        started = time.time()
        with TestClient(api.app) as client:
            entered.wait(10)
            response = client.get("/health")
            took, still_running = time.time() - started, not release.is_set()
            release.set()
    check("startup runs the warm-up", entered.is_set())
    check("/health answers while the warm-up is still running",
          response.status_code == 200 and still_running and took < 15, f"{response.status_code} {took:.1f}s")

    def broken():
        raise OSError("no model here\nsecond line")

    engine.get_embed_model = broken
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        with TestClient(api.app) as client:
            time.sleep(0.5)
            response = client.get("/health")
    lines = [ln for ln in log.getvalue().splitlines() if ln.startswith("[warmup]")]
    check("a failing warm-up does not stop startup", response.status_code == 200)
    check("... and logs one line", len(lines) == 1 and "skipped" in lines[0], str(lines))
    engine.get_embed_model = real_get

    # 4. local copy first, download otherwise
    import subprocess
    r = subprocess.run([sys.executable, "-c", "import sys, tests, rag.rag_engine as e; print(e.ST_AVAILABLE, [m for m in ('torch', 'transformers', 'sklearn') if m in sys.modules])"],
                       capture_output=True, text=True, timeout=120)
    check("the document code itself loads without the embedding library, which takes seconds", r.stdout.split("\n")[0].strip() == "True []", r.stdout + r.stderr[-300:])
    calls = []

    def fake(have_local):
        def make(name, local_files_only=False):
            calls.append(local_files_only)
            if local_files_only and not have_local:
                raise OSError("not cached")
            return object()
        return make

    real_cls = getattr(engine, "SentenceTransformer", None)
    offline_before = os.environ.get("HF_HUB_OFFLINE")
    for have_local, expected in ((True, [True]), (False, [True, False])):
        calls.clear()
        engine.SentenceTransformer = fake(have_local)
        engine._load_embed_model()
        check(f"local copy {'present' if have_local else 'missing'}: calls {expected}", calls == expected, str(calls))
    engine.SentenceTransformer = real_cls
    check("offline mode is never switched on for the process", os.environ.get("HF_HUB_OFFLINE") == offline_before)

    # 5. the indexing limit
    from jobs import indexing
    from rag import index_deadline as idl

    real_index, real_load, real_limit = indexing.index_document, (api.local_store.load, api.local_store.exists), idl.INDEX_DEADLINE_S
    signed.files(api, lambda url: b"text")
    body = {"fileUrl": "local://x", "filename": "a.txt"}
    headers = {"x-service-secret": SECRET}
    client = signed.client(api)
    indexing.index_document = lambda *a, **k: time.sleep(3) or {"success": True}
    idl.INDEX_DEADLINE_S = 0.5
    with contextlib.redirect_stdout(io.StringIO()):
        started = time.time()
        out = client.post("/rag/index", json=body, headers=headers).json()
    check("indexing past the limit returns the plain message",
          {k: v for k, v in out.items() if k not in ("documentId", "canIndexAgain")} == {"success": False, "error": PLAIN}
          and out["canIndexAgain"] is True and time.time() - started < 2.5, str(out))
    idl.INDEX_DEADLINE_S = real_limit
    indexing.index_document = lambda *a, **k: {"success": True, "doc_id": "d"}
    with contextlib.redirect_stdout(io.StringIO()):
        out = client.post("/rag/index", json=body, headers=headers).json()
    check("an indexing that finishes in time is unchanged, and its id is the document's", out.get("success") and out.get("doc_id") == out.get("documentId"), str(out))
    check("the limit is 170 s", idl.INDEX_DEADLINE_S == 170)
    indexing.index_document, (api.local_store.load, api.local_store.exists) = real_index, real_load

    stored = []
    engine.parse_document = lambda data, name: "some text"
    engine.embed_chunks = lambda chunks: time.sleep(1.0) or [[0.0]] * len(chunks)
    engine.build_index = lambda *a: stored.append(1)
    with contextlib.redirect_stdout(io.StringIO()):
        out = idl.run_with_index_deadline(lambda: engine.index_document(b"x", "a.txt", signed.user_id()), 0.3)
        time.sleep(1.5)
    check("the abandoned run stores nothing", out["error"] == PLAIN and stored == [], str((out, stored)))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
