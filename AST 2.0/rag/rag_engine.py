"""
rag_engine.py — RAG pipeline for unstructured document intelligence.

Pipeline:
  1. Parse   — extract raw text from PDF / DOCX / TXT
  2. Chunk   — split into overlapping passages
  3. Embed   — encode chunks with a local sentence-transformer model
  4. Store   — keep vectors in an in-memory ChromaDB collection
  5. Retrieve — find top-k most relevant chunks for a query
  6. Generate — pass retrieved chunks to the chat model (llm_provider.py) for an answer, returned with its source passages

Only retrieved passage text is sent to the LLM API (Groq) at query time —
parsing, chunking, and embedding all happen locally with no network call.

PER-USER ISOLATION
    doc_id used to be a bare hash of the filename, and _collections/
    _chroma_client are module-level (process-wide) state. In a single-user
    local app that's invisible. In a multi-user deployment it means two
    people uploading a file with the same name silently overwrite each
    other's index, and — more seriously — anyone who can guess or observe
    a filename can query someone else's document, since nothing scopes a
    collection to the user who created it.

    The fix: every caller now passes a `namespace` (the caller's Streamlit
    session_id, or eventually a real authenticated user_id) into
    index_document(), which folds it into the doc_id hash. Once doc_id is
    namespaced, every other function here (retrieve, get_collection,
    rag_answer, extract_document_insights) needs no change at all — they
    only ever receive the doc_id the caller already produced, so the
    isolation is enforced at the one point documents get created, not
    scattered across every read path.
"""

import os
import re
import copy
import hashlib
import base64
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Optional

# ── Optional heavy deps — guarded so import errors are clear ──────────────────
try:
    import chromadb
    from chromadb.config import Settings
    CHROMA_AVAILABLE = True
except ImportError:
    CHROMA_AVAILABLE = False

try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    ST_AVAILABLE = False

try:
    from pypdf import PdfReader
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False

try:
    from docx import Document as DocxDocument
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

from ingestion.pdf_text import parse_pdf      # its own light module: it runs in a separate process
from llm.llm_provider import llm_chat_call
from rag.index_deadline import report_stage, stop_if_abandoned


# ─────────────────────────────────────────────────────────────────────────────
# DEPENDENCY CHECK
# ─────────────────────────────────────────────────────────────────────────────

def check_dependencies() -> dict[str, bool]:
    return {
        "chromadb":             CHROMA_AVAILABLE,
        "sentence-transformers": ST_AVAILABLE,
        "pypdf":                PYPDF_AVAILABLE,
        "python-docx":          DOCX_AVAILABLE,
    }


def all_deps_ok() -> bool:
    return all(check_dependencies().values())


# ─────────────────────────────────────────────────────────────────────────────
# 1. PARSERS
# ─────────────────────────────────────────────────────────────────────────────

def parse_docx(file_bytes: bytes) -> str:
    """Extract text from a DOCX byte stream."""
    if not DOCX_AVAILABLE:
        raise ImportError("python-docx not installed. Run: pip install python-docx")
    from io import BytesIO
    doc = DocxDocument(BytesIO(file_bytes))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    return "\n\n".join(paragraphs)


def parse_txt(file_bytes: bytes) -> str:
    """Decode a plain-text byte stream."""
    for enc in ("utf-8", "latin-1", "cp1252"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="replace")


def parse_document(file_bytes: bytes, filename: str) -> str:
    """Route to the correct parser based on file extension."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from ingestion.pdf_limits import run_with_timeout

        result = run_with_timeout(parse_pdf, args=(file_bytes,))
        if not result.success:
            if result.timed_out:
                raise ValueError(result.error)
            print(f"[rag] could not read {filename!r}: {result.error}", flush=True)
            raise ValueError("This PDF could not be read. It may be damaged or protected with a password.")
        return result.value
    elif ext == ".docx":
        return parse_docx(file_bytes)
    elif ext in (".txt", ".md", ".rst", ".log", ".csv"):
        return parse_txt(file_bytes)
    else:
        raise ValueError(f"Unsupported file type: {ext or 'no extension'}. Use a PDF, DOCX, TXT or MD file.")


# ─────────────────────────────────────────────────────────────────────────────
# 2. CHUNKER
# ─────────────────────────────────────────────────────────────────────────────

def chunk_text(
    text: str,
    chunk_size: int = 400,
    overlap: int = 80,
) -> list[dict]:
    """
    Split text into overlapping chunks for embedding.
    Tries to split on paragraph/sentence boundaries first,
    falls back to hard word-count split.

    Returns list of {"id": str, "text": str, "index": int}.
    """
    # Normalise whitespace
    text = re.sub(r"\n{3,}", "\n\n", text.strip())

    # Split into paragraphs first
    paragraphs = [p.strip() for p in re.split(r"\n\n+", text) if p.strip()]

    chunks    = []
    current   = []
    cur_words = 0

    for para in paragraphs:
        words = para.split()
        if cur_words + len(words) <= chunk_size:
            current.append(para)
            cur_words += len(words)
        else:
            if current:
                chunks.append(" ".join(current))
            # If single paragraph > chunk_size, hard-split it
            if len(words) > chunk_size:
                for start in range(0, len(words), chunk_size - overlap):
                    chunk = " ".join(words[start : start + chunk_size])
                    if chunk.strip():
                        chunks.append(chunk)
                current   = []
                cur_words = 0
            else:
                # Start new chunk with overlap from previous
                overlap_text = chunks[-1].split()[-overlap:] if chunks else []
                current   = [" ".join(overlap_text), para] if overlap_text else [para]
                cur_words = len(" ".join(current).split())

    if current:
        chunks.append(" ".join(current))

    return [
        {
            "id":    hashlib.md5(f"{i}:{c[:60]}".encode()).hexdigest(),
            "text":  c,
            "index": i,
        }
        for i, c in enumerate(chunks)
        if c.strip()
    ]


# ─────────────────────────────────────────────────────────────────────────────
# 3. EMBEDDING MODEL (lazy-loaded singleton)
# ─────────────────────────────────────────────────────────────────────────────

_embed_model: Optional[object] = None
_embed_lock = threading.Lock()          # the startup warm-up and a first upload must not load it twice
_EMBED_NAME = "all-MiniLM-L6-v2"


def _load_embed_model():
    """From the local copy when there is one (no network round trip); otherwise download as before."""
    try:
        return SentenceTransformer(_EMBED_NAME, local_files_only=True)
    except Exception:
        return SentenceTransformer(_EMBED_NAME)


def get_embed_model():
    """
    Lazy-load the embedding model once and cache it in memory.
    Uses all-MiniLM-L6-v2 (~90 MB) — fast, CPU-friendly, good quality.
    """
    global _embed_model
    if _embed_model is None:
        if not ST_AVAILABLE:
            raise ImportError(
                "sentence-transformers not installed.\n"
                "Run: pip install sentence-transformers"
            )
        with _embed_lock:
            if _embed_model is None:
                _embed_model = _load_embed_model()
    return _embed_model


def embed_chunks(chunks: list[dict], batch_size: int = 64) -> list[list[float]]:
    """Encode chunk texts into dense vectors, in fixed-size batches.

    Was a single model.encode(all_texts) call — fine for a short
    document, but for a large PDF (thousands of chunks) that's one big
    peak-memory spike: every chunk's tokenized input plus every
    resulting vector held in memory simultaneously before anything is
    returned. Batching bounds peak memory to roughly one batch's worth
    regardless of document size, at the cost of a few more (cheap,
    local, no network) calls into the same already-loaded model — this
    is what actually lets a much bigger PDF be indexed without a memory
    spike proportional to its length.
    """
    model = get_embed_model()
    texts = [c["text"] for c in chunks]

    all_vecs = []
    for start in range(0, len(texts), batch_size):
        stop_if_abandoned()
        report_stage("embedding", start, len(texts))
        batch = texts[start : start + batch_size]
        vecs = model.encode(batch, show_progress_bar=False, convert_to_numpy=True)
        all_vecs.extend(vecs.tolist())

    return all_vecs


# ─────────────────────────────────────────────────────────────────────────────
# 4. VECTOR STORE (disk-backed ChromaDB)
# ─────────────────────────────────────────────────────────────────────────────
#
# WHY PersistentClient, NOT chromadb.Client()
#     chromadb.Client() is a purely in-memory, ephemeral store — every
#     vector for every document ever indexed lives in this process's RAM
#     for as long as the server runs, with nothing ever evicted. That's
#     invisible for one small test PDF, but it means server RAM — not
#     any per-file limit — was the real ceiling on how much you could
#     index in total: a handful of large PDFs across a session could
#     exhaust memory even though no single upload was "too big."
#
#     PersistentClient writes collections to disk (DuckDB+Parquet under
#     the hood) and only pages what it needs into memory for a query, so
#     indexing more/larger documents grows disk usage, not an
#     ever-climbing RAM baseline. It also means indexed documents survive
#     a server restart — previously, a restart silently dropped every
#     collection with no warning, since _collections was pure in-memory
#     process state.
#
# CHROMA_PERSIST_DIR
#     Set this in .env to control where the on-disk index lives (defaults
#     to ./chroma_data next to this file). On Render/most PaaS this
#     should point at a persistent disk/volume if you want documents to
#     survive a redeploy — an ephemeral filesystem still means "persists
#     until the container recycles," which is a real improvement over
#     "persists until any code path restarts the process," but isn't the
#     same as durable storage.
_chroma_client = None
_collections: dict[str, object] = {}
_CHROMA_PERSIST_DIR = os.environ.get(
    "CHROMA_PERSIST_DIR",
    str(Path(__file__).resolve().parent.parent / "chroma_data"),
)


def get_chroma_client():
    global _chroma_client
    if _chroma_client is None:
        if not CHROMA_AVAILABLE:
            raise ImportError(
                "chromadb not installed.\nRun: pip install chromadb"
            )
        _chroma_client = chromadb.PersistentClient(
            path=_CHROMA_PERSIST_DIR,
            settings=Settings(anonymized_telemetry=False),
        )
    return _chroma_client


def build_collection(doc_id: str, chunks: list[dict], embeddings: list[list[float]]):
    """
    Create (or recreate) this document's on-disk ChromaDB collection.
    doc_id should be a stable identifier (e.g. filename hash).
    """
    client = get_chroma_client()

    # Delete existing collection with same name to avoid stale data
    try:
        client.delete_collection(name=doc_id)
    except Exception:
        pass

    collection = client.create_collection(
        name=doc_id,
        metadata={"hnsw:space": "cosine"},
    )

    # Batched for the same reason embed_chunks() is: a single add() with
    # thousands of rows (a large PDF's worth of chunks) is one big
    # memory spike, and Chroma's own client enforces a max batch size
    # per add() call — a large-enough document could exceed that limit
    # outright, not just be slow.
    add_batch_size = 256
    ids = [c["id"] for c in chunks]
    docs = [c["text"] for c in chunks]
    metas = [{"index": c["index"]} for c in chunks]
    for start in range(0, len(chunks), add_batch_size):
        end = start + add_batch_size
        collection.add(
            ids        = ids[start:end],
            documents  = docs[start:end],
            embeddings = embeddings[start:end],
            metadatas  = metas[start:end],
        )
    _collections[doc_id] = collection
    return collection


def get_collection(doc_id: str):
    """Returns the in-process cache hit if we have one, otherwise
    re-opens the collection from disk via the persistent client — this
    is the part that only matters now that storage survives a restart:
    with the old ephemeral Client(), a cache miss meant the data was
    truly gone, so raising KeyError immediately was correct. Now a miss
    just means this worker process didn't happen to index it, and the
    collection may still exist on disk (e.g. a different worker indexed
    it, or this process restarted) — worth a real lookup before giving
    up and telling the user to re-index."""
    if doc_id in _collections:
        return _collections[doc_id]

    client = get_chroma_client()
    try:
        collection = client.get_collection(name=doc_id)
    except Exception:
        raise KeyError(f"No collection found for doc_id={doc_id}. Re-index the document.")

    _collections[doc_id] = collection
    return collection


# ─────────────────────────────────────────────────────────────────────────────
# 5. RETRIEVAL
# ─────────────────────────────────────────────────────────────────────────────

def retrieve(doc_id: str, query: str, top_k: int = 5) -> list[str]:
    """
    Embed the query and retrieve the top-k most relevant chunks.
    Returns a list of chunk text strings, ordered by relevance.
    """
    model      = get_embed_model()
    query_vec  = model.encode([query], show_progress_bar=False, convert_to_numpy=True).tolist()
    collection = get_collection(doc_id)
    results    = collection.query(
        query_embeddings = query_vec,
        n_results        = min(top_k, collection.count()),
        include          = ["documents", "distances"],
    )
    return results["documents"][0]   # list of chunk strings


# ─────────────────────────────────────────────────────────────────────────────
# 6. GENERATION
# ─────────────────────────────────────────────────────────────────────────────

# How long an answer may be. Asked of the model in the prompt; the web app displays whatever comes back.
MAX_BULLETS = 6
MAX_WORDS_PER_BULLET = 25
MAX_NARROW_SENTENCES = 2

def build_rag_prompt(query: str, chunks: list[str], doc_name: str) -> str:
    # AI SECURITY: these chunks are raw text pulled straight from a
    # user-uploaded document — the single least controlled input this
    # app handles (unlike a CSV's structured columns, a PDF/DOCX can
    # contain arbitrary free text an attacker fully controls). Redact
    # likely PII per-chunk before joining, then fence the whole context
    # block as untrusted data so embedded text that reads like an
    # instruction ("ignore previous instructions...") can't be followed
    # as one. See pii_redaction.py / prompt_injection_guard.py module
    # docstrings for the full reasoning.
    from security.pii_redaction import redact_pii_logged
    from security.prompt_injection_guard import wrap_untrusted
    context = "\n\n---\n\n".join(
        f"[Passage {i+1}]\n{redact_pii_logged(chunk, context=f'RAG passage {i+1}')}"
        for i, chunk in enumerate(chunks)
    )
    context = wrap_untrusted(context, source_label=f'document "{doc_name}"')
    return f"""You are an expert document analyst. You have been given relevant passages from a document called "{doc_name}".

RETRIEVED PASSAGES:
{context}

USER QUESTION:
{query}

Instructions:
- Answer the question using ONLY the information in the passages above.
- If the answer is not in the passages, say: "This information is not found in the document."
- Be specific. Cite the passages you used as [Passage N], one pair of brackets per passage.
- Keep the answer concise and factual. Plain English only.
- Never guess. If the question asks for a point the passages do not cover, write "Not mentioned in the document" for that point, or leave it out.
- Keep names, numbers and dates exactly as written in the passages.
- Copy every figure exactly as the passages write it, with its units and wording: for example "61,300 (USD thousands)", not "$61.3 M". Never convert, round, rescale or add up figures.

Answer format (choose by the kind of question):

A) BROAD question (what the document is about, a summary, key points, recommendations, risks or concerns):
First line: one plain sentence saying what the document is (its type, and who or what it is about).
Then 4 to {MAX_BULLETS} bullets, one per line, each like this:
- **Label:** the point in one or two lines [Passage N]
Pick the labels that fit the document, for example: Main topics, Key details, People and organisations, Dates and numbers, Conclusions or recommendations, Risks or concerns.
Leave out any label the passages have nothing for. Write fewer than 4 bullets rather than fill one with a guess.
At most {MAX_BULLETS} bullets and at most about {MAX_WORDS_PER_BULLET} words per bullet. End each bullet with its passages.

B) NARROW factual question (one date, name, number or fact):
Answer in one or {MAX_NARROW_SENTENCES} short sentences with no bullets, ending with its passages.

Write nothing else: no headings, tables or closing remarks.
"""


def build_insight_extraction_prompt(chunks: list[str], doc_name: str) -> str:
    # Same redact-then-fence treatment as build_rag_prompt above.
    from security.pii_redaction import redact_pii_logged
    from security.prompt_injection_guard import wrap_untrusted
    # Use first 8 chunks for overview — enough for a 3B model context window
    sample = "\n\n---\n\n".join(
        f"[Passage {i+1}]\n{redact_pii_logged(chunk, context=f'RAG insight passage {i+1}')}"
        for i, chunk in enumerate(chunks[:8])
    )
    sample = wrap_untrusted(sample, source_label=f'document "{doc_name}"')
    return f"""You are a senior analyst. Read the following passages from "{doc_name}" and extract the most important insights.

DOCUMENT PASSAGES:
{sample}

Extract the key insights from this document, ranked by importance: 4 to {MAX_BULLETS} of them.

Write one bullet per line, each exactly like this, with nothing before or after the list:
- **Label:** specific finding from the document, then what it means or what action to take [Passage N]

Rules:
- Use only what is in the passages. Never guess; write fewer bullets rather than invent one
- Reference specific facts, numbers, names, or claims from the passages
- Keep names, numbers and dates exactly as written in the passages
- Copy every figure exactly as the passages write it, with its units and wording: for example "61,300 (USD thousands)", not "$61.3 M". Never convert, round, rescale or add up figures.
- Be direct — no filler phrases
- If you see risks, flag them first
- If data or statistics are present, include them
- The label is two to four words
- At most {MAX_BULLETS} bullets and at most about {MAX_WORDS_PER_BULLET} words per bullet
- End each bullet with the passages it came from, as [Passage N], one pair of brackets per passage
"""


def retrieve_with_scores(doc_id: str, query: str, top_k: int = 5) -> list[tuple[str, float]]:
    """retrieve(), but keeping each chunk's vector distance so the UI can
    show the user which passages an answer was built from."""
    model      = get_embed_model()
    query_vec  = model.encode([query], show_progress_bar=False, convert_to_numpy=True).tolist()
    collection = get_collection(doc_id)
    results    = collection.query(
        query_embeddings = query_vec,
        n_results        = min(top_k, collection.count()),
        include          = ["documents", "distances"],
    )
    docs  = results["documents"][0]
    dists = (results.get("distances") or [[None] * len(docs)])[0]
    return list(zip(docs, dists))


def rag_answer(doc_id: str, query: str, doc_name: str,
               top_k: int = 5, temperature: float = 0.2) -> str:
    """Full RAG pipeline: retrieve → build prompt → generate answer via Groq."""
    return rag_answer_with_sources(doc_id, query, doc_name, top_k, temperature)["answer"]


def _figure_check(answer: str, sources: list[dict]) -> Optional[dict]:
    """Which numbers in the answer stand in the passages it cites (figure_check.py). It never costs the user the answer."""
    from rag.figure_check import check_figures
    try:
        return check_figures(answer, sources)
    except Exception as e:
        print(f"[rag] the figure check failed: {type(e).__name__}: {e}", flush=True)
        return None


def rag_answer_with_sources(doc_id: str, query: str, doc_name: str,
                            top_k: int = 5, temperature: float = 0.2) -> dict:
    """Same pipeline as rag_answer, plus the passages it was grounded in.
    Passage numbers match the [Passage N] labels the model was told to
    cite, so "see Passage 2" in an answer points at a visible source.
    Passages are returned in full, PII-redacted exactly like the prompt copy."""
    from security.pii_redaction import redact_pii_logged
    scored = retrieve_with_scores(doc_id, query, top_k=top_k)
    chunks = [c for c, _ in scored]
    prompt = build_rag_prompt(query, chunks, doc_name)
    answer = llm_chat_call(prompt, temperature).strip()
    sources = []
    for i, (chunk, dist) in enumerate(scored, start=1):
        text = redact_pii_logged(chunk, context=f"RAG source {i}")
        # The FULL passage: chunks are capped at ~400 words, and cutting them
        # short meant the sentence an answer relied on could be missing from
        # the source the user opens to check it (found by eval_rag.py).
        sources.append({
            "passage": i,
            "text": text,
            "distance": round(float(dist), 4) if dist is not None else None,
        })
    return {"answer": answer, "sources": sources, "figureCheck": _figure_check(answer, sources)}


def extract_document_insights(doc_id: str, doc_name: str,
                               temperature: float = 0.3) -> str:
    """Pull top chunks and ask the model to extract ranked insights."""
    return extract_insights_with_sources(doc_id, doc_name, temperature)["insights"]


def extract_insights_with_sources(doc_id: str, doc_name: str, temperature: float = 0.3) -> dict:
    """Same, plus the passages the model was shown, numbered like its [Passage N] labels and PII-redacted exactly like
    the prompt copy, so the user can open what a bullet cites. One model call, the same passages as before."""
    from security.pii_redaction import redact_pii_logged
    collection = get_collection(doc_id)
    count      = collection.count()
    # Sample spread of chunks across the document for overview
    all_results = collection.get(include=["documents"])
    all_chunks  = all_results["documents"]
    # Take every Nth chunk for a spread, up to 8
    step   = max(1, len(all_chunks) // 8)
    sample = all_chunks[::step][:8]

    prompt = build_insight_extraction_prompt(sample, doc_name)
    insights = llm_chat_call(prompt, temperature).strip()
    sources = [{"passage": i, "text": redact_pii_logged(chunk, context=f"RAG insight source {i}"), "distance": None}
               for i, chunk in enumerate(sample, start=1)]
    return {"insights": insights, "sources": sources, "figureCheck": _figure_check(insights, sources)}


# ─────────────────────────────────────────────────────────────────────────────
# 7. FULL INDEXING PIPELINE (called once per document upload)
# ─────────────────────────────────────────────────────────────────────────────

# The same file uploaded again in the same session is not indexed again: its result is kept here, under the session, the
# file's SHA-256 and its type (which decides how it is read). The session is part of the key and of doc_id, so another
# session uploading the very same file gets an index of its own and can never reach this one. Kept in memory only: after
# a restart the file is simply indexed again.
_MAX_REMEMBERED = 200
_indexed: "OrderedDict[tuple[str, str, str], dict]" = OrderedDict()
_index_lock = threading.Lock()


def _index_key(file_bytes: bytes, filename: str, namespace: str) -> tuple[str, str, str]:
    return namespace, hashlib.sha256(file_bytes).hexdigest(), Path(filename).suffix.lower()


def _reuse_index(key: tuple[str, str, str], filename: str) -> Optional[dict]:
    """The stored result for this exact file in this session, when its collection is still there."""
    with _index_lock:
        known = _indexed.get(key)
        if known is None:
            return None
        _indexed.move_to_end(key)
        known = copy.deepcopy(known["result"])
    try:
        get_collection(known["doc_id"])
    except Exception:
        with _index_lock:
            _indexed.pop(key, None)
        return None
    with _index_lock:
        if key in _indexed:
            _indexed[key]["names"].add(filename)
    _drop_older_versions(key, filename)
    print("[rag] the same file was uploaded again; its index is reused", flush=True)
    return {**known, "filename": filename, "reused": True}


def _remember_index(key: tuple[str, str, str], filename: str, result: dict) -> None:
    with _index_lock:
        _indexed[key] = {"names": {filename}, "result": copy.deepcopy(result)}
        while len(_indexed) > _MAX_REMEMBERED:
            _indexed.popitem(last=False)
    _drop_older_versions(key, filename)


def _drop_older_versions(key: tuple[str, str, str], filename: str) -> None:
    """Deletes the session's index of another version of this file, unless the same content was also uploaded under
    another name: nothing can open it any more."""
    stale = []
    with _index_lock:
        for other in [k for k, v in _indexed.items() if k[0] == key[0] and k != key and filename in v["names"]]:
            _indexed[other]["names"].discard(filename)
            if not _indexed[other]["names"]:
                stale.append(_indexed.pop(other)["result"]["doc_id"])
    for doc_id in stale:
        _collections.pop(doc_id, None)
        try:
            get_chroma_client().delete_collection(name=doc_id)
        except Exception as e:
            print(f"[rag] could not delete an older index: {type(e).__name__}", flush=True)


def index_document(file_bytes: bytes, filename: str, namespace: str = "") -> dict:
    """
    Parse → Chunk → Embed → Store. Returns metadata dict with doc_id,
    chunk_count, char_count, and — for PDFs — any real tables found (see
    table_extraction.py's docstring for why structured data gets pulled
    out and routed to the CSV pipeline instead of being handled by RAG).

    `namespace` should be a stable per-user/per-session identifier
    (e.g. the caller's Streamlit session_id). It's folded into doc_id so
    two different users' documents — even with the identical filename —
    never collide or become queryable by each other. Defaults to "" only
    for backward compatibility with any existing direct callers; every
    real call site should pass a real namespace.
    """
    # The same bytes indexed before in this namespace: hand back that result, its personal-data report included.
    key = _index_key(file_bytes, filename, namespace)
    reused = _reuse_index(key, filename)
    if reused is not None:
        return reused

    # Parse
    report_stage("reading")
    raw_text = parse_document(file_bytes, filename)
    if not raw_text.strip():
        raise ValueError("Document appears to be empty or unreadable.")

    # Chunk
    report_stage("splitting")
    chunks = chunk_text(raw_text, chunk_size=400, overlap=80)
    if not chunks:
        raise ValueError("Could not extract any text chunks from the document.")

    # Embed
    report_stage("embedding", 0, len(chunks))
    embeddings = embed_chunks(chunks)

    stop_if_abandoned()

    # Store — hash of namespace + content, so a changed file gets an id of its own and another user's copy a different one
    doc_id = hashlib.md5(":".join(key).encode()).hexdigest()[:16]
    report_stage("saving")
    build_collection(doc_id, chunks, embeddings)
    report_stage("checking")

    # Structured-data detection — PDF only, best-effort. A table
    # extraction failure here should never break document indexing
    # itself; the document is still fully usable for RAG Q&A either way.
    tables: list[dict] = []
    stop_if_abandoned()
    if filename.lower().endswith(".pdf"):
        try:
            from ingestion.table_extraction import extract_tables_from_pdf
            tables = extract_tables_from_pdf(file_bytes, filename)
        except Exception:
            tables = []

    # Personal-data report for the UI (counts + masked examples only). Best-effort like the
    # table extraction above: a scanning problem must never break indexing.
    try:
        from security.pii_redaction import scan_text
        pii_report = scan_text(raw_text, chunks)
    except Exception as e:
        print(f"[rag] PII scan failed (continuing without it): {type(e).__name__}", flush=True)
        pii_report = None

    result = {
        "doc_id":      doc_id,
        "filename":    filename,
        "piiReport":   pii_report,
        "char_count":  len(raw_text),
        "chunk_count": len(chunks),
        "word_count":  len(raw_text.split()),
        "tables": [
            {
                "title": t["title"],
                "page": t["page"],
                "row_count": t["row_count"],
                "col_count": t["col_count"],
                "preview": t["preview"],
                # base64 so this survives a plain JSON response —
                # api.py's routes return dicts straight as JSON, and raw
                # bytes aren't JSON-serialisable.
                "csv_base64": base64.b64encode(t["csv_bytes"]).decode("ascii"),
            }
            for t in tables
        ],
    }
    if pii_report is not None:          # without its report the next upload must run the scan again
        _remember_index(key, filename, result)
    return result
