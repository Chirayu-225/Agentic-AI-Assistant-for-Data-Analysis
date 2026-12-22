"""
rag_engine.py — RAG pipeline for unstructured document intelligence.

Pipeline:
  1. Parse   — extract raw text from PDF / DOCX / TXT
  2. Chunk   — split into overlapping passages
  3. Embed   — encode chunks with a local sentence-transformer model
  4. Store   — keep vectors in the user's own ChromaDB folder on disk
  5. Retrieve — find top-k most relevant chunks for a query
  6. Generate — pass retrieved chunks to the chat model (llm_provider.py) for an answer, returned with its source passages

Only retrieved passage text is sent to the LLM API (Groq) at query time —
parsing, chunking, and embedding all happen locally with no network call.

PER-USER ISOLATION
    Every user has an index folder of their own (see section 4), and every function that reads or writes a document takes
    the signed-in user's id as `owner`. A document id alone opens nothing: it is looked up in that user's folder only.
"""

import contextlib
import importlib.util
import os
import re
import copy
import hashlib
import base64
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Optional

# ── Optional heavy deps — guarded so import errors are clear ──────────────────
try:
    import chromadb
    from chromadb.config import Settings
    CHROMA_AVAILABLE = True
except ImportError:
    CHROMA_AVAILABLE = False

# Only looked up here. Importing it takes about 9 seconds (torch, transformers and scikit-learn come along), so that
# waits until the model is loaded.
ST_AVAILABLE = importlib.util.find_spec("sentence_transformers") is not None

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
from storage import database, in_use, local_store, work_locks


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


def SentenceTransformer(*args, **kwargs):
    from sentence_transformers import SentenceTransformer as load
    return load(*args, **kwargs)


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
# One folder per user: data/users/<user id>/chroma/. A document id is only ever looked up in the signed-in user's own
# folder, so another user's id and an id that never existed are the same missing document. It is also the only way to
# really erase a user's text later, because Chroma keeps deleted rows in its files.
#
# The index is on disk, so many documents do not fill the memory and a restart loses nothing. A few users' indexes stay
# open; the one used longest ago is closed. One that is being read or written is never closed under a running request.
#
# A process that has an index open holds a shared lock on it. A deletion needs the folder for itself: it asks the others to
# close it and takes the lock exclusively (closed_index).
MAX_OPEN_INDEXES = 8


class _Index:
    def __init__(self, client, lock):
        self.client, self.collections, self.users = client, {}, 0
        self.lock = lock
        self.leave = False          # to be closed as soon as nobody here uses it


_open: "OrderedDict[str, _Index]" = OrderedDict()
_open_lock = threading.Condition()
_closed: set[str] = set()          # users whose folder is being rebuilt or removed: their requests wait


def index_dir(owner: str) -> str:
    return os.path.join(local_store.user_dir(owner), "chroma")


def _close_idle(keep: int) -> None:
    """Call with _open_lock held."""
    for owner in [o for o, i in _open.items() if i.users == 0 and i.leave]:
        _close(owner)
    for owner in [o for o, i in _open.items() if i.users == 0][:max(len(_open) - keep, 0)]:
        _close(owner)


def _close(owner: str) -> None:
    index = _open.pop(owner)
    index.client.close()
    index.lock.release()


def _leave(owners=None) -> None:
    """Another process needs these folders, or (None) the locks on all of them were lost with the connection."""
    with _open_lock:
        for owner in _open if owners is None else [o for o in owners if o in _open]:
            _open[owner].leave = True
        _close_idle(MAX_OPEN_INDEXES)


work_locks.on_signal("close index", lambda signal: _leave([signal["owner"]]))
work_locks.on_missed(_leave)


@contextlib.contextmanager
def user_index(owner: str, create: bool = False):
    """This user's index, kept open for the length of the block. KeyError when they have none and it may not be created."""
    if not CHROMA_AVAILABLE:
        raise ImportError("chromadb not installed.\nRun: pip install chromadb")
    folder, lock = index_dir(owner), None
    if create:
        in_use.refuse_if_stopped(owner)
    while True:
        with _open_lock:
            _open_lock.wait_for(lambda: owner not in _closed)
            if create and in_use.is_stopped(owner):
                if lock is not None:
                    lock.release()
                raise in_use.BeingDeleted()
            index = _open.get(owner)
            if index is None and lock is not None:
                try:
                    if create:
                        os.makedirs(folder, exist_ok=True)
                    elif not os.path.isdir(folder):
                        raise KeyError("this user has no documents")
                    index = _Index(chromadb.PersistentClient(path=folder, settings=Settings(anonymized_telemetry=False)), lock)
                except BaseException:
                    lock.release()
                    raise
                _open[owner], lock = index, None
            if index is not None:
                _open.move_to_end(owner)
                index.users += 1
                break
        lock = work_locks.Lock("index", owner, shared=True)         # waited for without holding up other users
        if not lock.take(20):
            raise database.DatabaseUnavailable("an index was locked by another process for too long")
    if lock is not None:
        lock.release()              # another thread opened it meanwhile
    try:
        yield index
    finally:
        with _open_lock:
            index.users -= 1
            _close_idle(MAX_OPEN_INDEXES)
            _open_lock.notify_all()


def close_indexes() -> None:
    """Closes every index nobody is using: at shutdown, and before a folder is removed (Windows locks open files)."""
    with _open_lock:
        _close_idle(0)


@contextlib.contextmanager
def closed_index(owner: str, seconds: float):
    """This user's index closed for the length of the block, once nobody is using it, in any process. Yields False when that
    took longer than `seconds`: then the folder must be left alone."""
    end = time.monotonic() + seconds
    with _open_lock:
        free = _open_lock.wait_for(lambda: owner not in _closed and (owner not in _open or _open[owner].users == 0), seconds)
        if free:
            _closed.add(owner)
            if owner in _open:
                _close(owner)
    try:
        if not free:
            yield False
            return
        work_locks.send(do="close index", owner=owner)
        with work_locks.exclusive("index", owner, max(end - time.monotonic(), 0)) as alone:
            yield alone is not None
    finally:
        if free:
            with _open_lock:
                _closed.discard(owner)
                _open_lock.notify_all()


def remove_folder(path: str) -> None:
    """Removes a folder with everything in it. Windows gives files free a moment after they were closed."""
    for attempt in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        time.sleep(0.1)
    raise OSError("a folder could not be removed yet")


def rebuild_index(owner: str, keep: Callable[[], set], seconds: float = 20) -> bool:
    """Makes this user's index folder new, with the documents of `keep()` and nothing else: Chroma keeps the text of a deleted
    document in its files, so only removing them erases it. Nothing is embedded again. False when the index was in use for too long.

    The new folder is complete before it takes the place of the old one. After a stop at any point, running this again finishes it."""
    folder = index_dir(owner)
    new, old = folder + ".new", folder + ".old"
    with closed_index(owner, seconds) as free:
        if not free:
            return False
        if not os.path.isdir(folder) and os.path.isdir(new):
            os.rename(new, folder)              # stopped between the two renames below: the new one was complete
        for left in (new, old):
            remove_folder(left)
        wanted = keep()
        if not os.path.isdir(folder):
            return True
        if wanted:
            _copy_index(folder, new, wanted)
        _rename(folder, old)
        if os.path.isdir(new):
            _rename(new, folder)
        remove_folder(old)
    return True


def _rename(a: str, b: str) -> None:
    for attempt in range(20):
        try:
            return os.rename(a, b)
        except PermissionError:
            time.sleep(0.1)
    os.rename(a, b)


def _copy_index(source: str, target: str, wanted: set) -> None:
    settings = lambda: Settings(anonymized_telemetry=False)
    a = chromadb.PersistentClient(path=source, settings=settings())
    try:
        os.makedirs(target)
        b = chromadb.PersistentClient(path=target, settings=settings())
        try:
            for name in sorted({c if isinstance(c, str) else c.name for c in a.list_collections()} & wanted):
                try:
                    have = a.get_collection(name=name)
                    made = b.create_collection(name=name, metadata=have.metadata or {"hnsw:space": "cosine"})
                    for start in range(0, have.count(), 256):
                        part = have.get(limit=256, offset=start, include=["documents", "embeddings", "metadatas"])
                        made.add(ids=part["ids"], documents=part["documents"], embeddings=part["embeddings"], metadatas=part["metadatas"])
                    if made.count() != have.count():
                        raise RuntimeError("not every passage was copied")
                except Exception as e:
                    # A damaged index must not keep the deleted text alive. Its document stays and offers to be indexed again.
                    print(f"[rag] one index could not be kept while another was deleted: {type(e).__name__}", flush=True)
                    with contextlib.suppress(Exception):
                        b.delete_collection(name=name)
        finally:
            b.close()
    finally:
        a.close()


def build_collection(doc_id: str, chunks: list[dict], embeddings: list[list[float]], owner: str) -> None:
    """Create (or recreate) this document's collection in its owner's index."""
    with user_index(owner, create=True) as index:
        # Delete existing collection with same name to avoid stale data
        _forget_collection(index, doc_id)
        collection = index.client.create_collection(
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
        index.collections[doc_id] = collection


def _forget_collection(index: _Index, doc_id: str) -> None:
    index.collections.pop(doc_id, None)
    try:
        index.client.delete_collection(name=doc_id)
    except Exception:
        pass            # it was not there


@contextlib.contextmanager
def open_collection(doc_id: str, owner: str):
    """The document's collection in this user's index, opened from disk when it is not open yet and kept open for the
    length of the block. KeyError when this user has no such document."""
    with user_index(owner) as index:
        collection = index.collections.get(doc_id)
        if collection is None:
            try:
                collection = index.collections[doc_id] = index.client.get_collection(name=doc_id)
            except Exception:
                raise KeyError(f"No collection found for doc_id={doc_id}. Re-index the document.") from None
        yield collection


def has_index(doc_id: str, owner: str) -> bool:
    """Whether this user's folder holds this document's index."""
    try:
        with open_collection(doc_id, owner):
            return True
    except KeyError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# 5. RETRIEVAL
# ─────────────────────────────────────────────────────────────────────────────

def retrieve(doc_id: str, query: str, top_k: int = 5, *, owner: str) -> list[str]:
    """
    Embed the query and retrieve the top-k most relevant chunks.
    Returns a list of chunk text strings, ordered by relevance.
    """
    return [text for text, _ in retrieve_with_scores(doc_id, query, top_k, owner=owner)]


# ─────────────────────────────────────────────────────────────────────────────
# 6. GENERATION
# ─────────────────────────────────────────────────────────────────────────────

# How long an answer may be. Asked of the model in the prompt; the web app displays whatever comes back.
MAX_BULLETS = 6
MAX_WORDS_PER_BULLET = 25
MAX_NARROW_SENTENCES = 2

def build_rag_prompt(query: str, chunks: list[str], doc_name: str, mask=None) -> str:
    """The question goes in masked. A value it names has the same name in the passages, so the model can still connect them."""
    from security.question_mask import QuestionMask
    mask = mask or QuestionMask(query, for_text=True)
    doc_name = mask.safe(doc_name)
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
        f"[Passage {i+1}]\n{redact_pii_logged(mask.hide(chunk), context=f'RAG passage {i+1}')}"
        for i, chunk in enumerate(chunks)
    )
    context = wrap_untrusted(context, source_label=f'document "{doc_name}"')
    return f"""You are an expert document analyst. You have been given relevant passages from a document called "{doc_name}".

RETRIEVED PASSAGES:
{context}

USER QUESTION:
{mask.question}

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
    from security.pii_redaction import redact_pii, redact_pii_logged
    from security.prompt_injection_guard import wrap_untrusted
    doc_name = redact_pii(doc_name)[0]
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


def retrieve_with_scores(doc_id: str, query: str, top_k: int = 5, *, owner: str) -> list[tuple[str, float]]:
    """retrieve(), but keeping each chunk's vector distance so the UI can
    show the user which passages an answer was built from."""
    with open_collection(doc_id, owner) as collection:
        query_vec = get_embed_model().encode([query], show_progress_bar=False, convert_to_numpy=True).tolist()
        results   = collection.query(
            query_embeddings = query_vec,
            n_results        = min(top_k, collection.count()),
            include          = ["documents", "distances"],
        )
    docs  = results["documents"][0]
    dists = (results.get("distances") or [[None] * len(docs)])[0]
    return list(zip(docs, dists))


def rag_answer(doc_id: str, query: str, doc_name: str,
               top_k: int = 5, temperature: float = 0.2, *, owner: str) -> str:
    """Full RAG pipeline: retrieve → build prompt → generate answer via Groq."""
    return rag_answer_with_sources(doc_id, query, doc_name, top_k, temperature, owner=owner)["answer"]


def _figure_check(answer: str, sources: list[dict]) -> Optional[dict]:
    """Which numbers in the answer stand in the passages it cites (figure_check.py). It never costs the user the answer."""
    from rag.figure_check import check_figures
    try:
        return check_figures(answer, sources)
    except Exception as e:
        print(f"[rag] the figure check failed: {type(e).__name__}: {e}", flush=True)
        return None


def rag_answer_with_sources(doc_id: str, query: str, doc_name: str,
                            top_k: int = 5, temperature: float = 0.2, *, owner: str) -> dict:
    """Same pipeline as rag_answer, plus the passages it was grounded in.
    Passage numbers match the [Passage N] labels the model was told to
    cite, so "see Passage 2" in an answer points at a visible source.
    Passages are returned in full, PII-redacted exactly like the prompt copy."""
    from security.pii_redaction import redact_pii_logged
    scored = retrieve_with_scores(doc_id, query, top_k=top_k, owner=owner)
    chunks = [c for c, _ in scored]
    from security.question_mask import QuestionMask
    mask = QuestionMask(query, for_text=True)
    prompt = build_rag_prompt(query, chunks, doc_name, mask)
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
    # The figures are checked before the values are put back: digits of a phone number are not a figure of the document.
    return {"answer": mask.restore_text(answer), "sources": sources, "figureCheck": _figure_check(answer, sources)}


def extract_document_insights(doc_id: str, doc_name: str,
                               temperature: float = 0.3, *, owner: str) -> str:
    """Pull top chunks and ask the model to extract ranked insights."""
    return extract_insights_with_sources(doc_id, doc_name, temperature, owner=owner)["insights"]


def extract_insights_with_sources(doc_id: str, doc_name: str, temperature: float = 0.3, *, owner: str) -> dict:
    """Same, plus the passages the model was shown, numbered like its [Passage N] labels and PII-redacted exactly like
    the prompt copy, so the user can open what a bullet cites. One model call, the same passages as before."""
    from security.pii_redaction import redact_pii_logged
    # Sample spread of chunks across the document for overview
    with open_collection(doc_id, owner) as collection:
        all_chunks = collection.get(include=["documents"])["documents"]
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

# The same file uploaded again by the same user is not indexed again: its result is kept here, under the user, the
# file's SHA-256 and its type (which decides how it is read). The user is part of the key and of doc_id, so another
# user uploading the very same file gets an index of its own and can never reach this one. Kept in memory only: after
# a restart the file is simply indexed again. The API does not rely on this: it keeps each user's documents in the accounts
# database (storage/documents.py), decides there whether a file is indexed, and names the index itself (doc_id).
_MAX_REMEMBERED = 200
_indexed: "OrderedDict[tuple[str, str, str], dict]" = OrderedDict()
_index_lock = threading.Lock()


def _index_key(file_bytes: bytes, filename: str, namespace: str) -> tuple[str, str, str]:
    return namespace, hashlib.sha256(file_bytes).hexdigest(), Path(filename).suffix.lower()


def _reuse_index(key: tuple[str, str, str], filename: str) -> Optional[dict]:
    """The stored result for this exact file for this user, when its collection is still there."""
    with _index_lock:
        known = _indexed.get(key)
        if known is None:
            return None
        _indexed.move_to_end(key)
        known = copy.deepcopy(known["result"])
    try:
        with open_collection(known["doc_id"], key[0]):
            pass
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
    """Deletes the user's index of another version of this file, unless the same content was also uploaded under
    another name: nothing can open it any more."""
    stale = []
    with _index_lock:
        for other in [k for k, v in _indexed.items() if k[0] == key[0] and k != key and filename in v["names"]]:
            _indexed[other]["names"].discard(filename)
            if not _indexed[other]["names"]:
                stale.append(_indexed.pop(other)["result"]["doc_id"])
    if not stale:
        return
    try:
        with user_index(key[0]) as index:
            for doc_id in stale:
                _forget_collection(index, doc_id)
    except Exception as e:
        print(f"[rag] could not delete an older index: {type(e).__name__}", flush=True)


def index_document(file_bytes: bytes, filename: str, namespace: str, doc_id: Optional[str] = None) -> dict:
    """
    Parse → Chunk → Embed → Store. Returns metadata dict with doc_id,
    chunk_count, char_count, and — for PDFs — any real tables found (see
    table_extraction.py's docstring for why structured data gets pulled
    out and routed to the CSV pipeline instead of being handled by RAG).

    `namespace` is the signed-in user's id: whose folder the index goes to.
    It is folded into doc_id too, so two users' copies of one file have
    different ids.

    `doc_id` given: the name of the index, chosen by the caller, who also decides whether the file is indexed at all (the
    API keeps documents in the accounts database, storage/documents.py). It is built, whatever was kept here.
    """
    # The same bytes indexed before in this namespace: hand back that result, its personal-data report included.
    key = _index_key(file_bytes, filename, namespace)
    chosen = doc_id is not None
    reused = None if chosen else _reuse_index(key, filename)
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
    doc_id = doc_id or hashlib.md5(":".join(key).encode()).hexdigest()[:16]
    report_stage("saving")
    build_collection(doc_id, chunks, embeddings, namespace)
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
    if pii_report is not None and not chosen:
        _remember_index(key, filename, result)        # without its report the next upload must run the scan again
    return result
