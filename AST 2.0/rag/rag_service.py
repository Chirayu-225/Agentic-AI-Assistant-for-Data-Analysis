"""
rag_service.py — pure logic wrapper around rag_engine.py, no FastAPI
dependency, mirroring analysis_service.py's split from api.py.

Three operations, matching the original Streamlit app's Document
Intelligence tab:
    index_document()  — parse/chunk/embed/store a newly uploaded document
    answer_question()  — RAG Q&A against an already-indexed document
    get_insights()      — auto-extracted ranked insights from the document

Every function returns a plain dict with a `success` key — same
convention as analysis_service.run_analysis(), so api.py's endpoints stay
equally thin for both.

IMPORTANT: the `from rag_engine import ...` line in each function is
INSIDE its try/except, not before it. rag_engine.py transitively imports
streamlit (via llm_provider.py's st.cache_data), so the import itself can
fail with ImportError if that's missing — same as any other failure mode
here, it should degrade to a clean error dict, not crash. (This was a real
bug in an earlier version of this file, caught by test_rag_service.py.)
"""

from __future__ import annotations

from llm.resilience import UserFacingError

NOT_FOUND = "This document is no longer available. Please upload it again."


def _failed(what: str, exc: Exception) -> dict:
    """An error written for the user is passed on as it is; any other goes to the server log only."""
    if isinstance(exc, UserFacingError):
        return {"success": False, "error": str(exc)}
    print(f"[rag] {what}: {type(exc).__name__}: {exc}", flush=True)
    return {"success": False, "error": f"{what}. Please try again."}


def index_document(file_bytes: bytes, filename: str, session_id: str, doc_id: str | None = None) -> dict:
    """
    Parse -> chunk -> embed -> store, in the folder of the user whose id
    arrives as session_id (see rag_engine.py's PER-USER ISOLATION note).
    """
    try:
        from rag.rag_engine import index_document as _index_document, all_deps_ok

        if not all_deps_ok():
            return {
                "success": False,
                "error": "Document questions are not set up on this server.",
            }

        meta = _index_document(file_bytes, filename, namespace=session_id, doc_id=doc_id)
        return {"success": True, **meta}
    except ValueError as e:
        # Empty/unreadable document, unsupported file type — user-facing,
        # not a server bug.
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _failed("This document could not be indexed", e)


def has_index(doc_id: str, session_id: str) -> bool:
    """Whether this user's folder holds the index of this document. False when the index cannot be read at all."""
    try:
        from rag.rag_engine import has_index as _has_index
        return _has_index(doc_id, session_id)
    except Exception as e:
        print(f"[rag] an index could not be looked up: {type(e).__name__}", flush=True)
        return False


def answer_question(doc_id: str, query: str, doc_name: str, session_id: str) -> dict:
    """RAG Q&A: retrieve relevant chunks, ask the LLM to answer from them."""
    try:
        from rag.rag_engine import rag_answer_with_sources

        out = rag_answer_with_sources(doc_id, query, doc_name, owner=session_id)
        return {"success": True, "answer": out["answer"], "sources": out["sources"], "figureCheck": out.get("figureCheck")}
    except KeyError:
        # This user has no such document: never had, or the index never finished. Somebody else's id ends here too.
        return {
            "success": False,
            "error": NOT_FOUND,
        }
    except Exception as e:
        return _failed("This question could not be answered", e)


def get_insights(doc_id: str, doc_name: str, session_id: str) -> dict:
    """Auto-extracted ranked insights, same feature as the original app's
    'Extracts and ranks key insights' — no query needed from the user."""
    try:
        from rag.rag_engine import extract_insights_with_sources

        out = extract_insights_with_sources(doc_id, doc_name, owner=session_id)
        return {"success": True, "insights": out["insights"], "sources": out["sources"], "figureCheck": out.get("figureCheck")}
    except KeyError:
        return {
            "success": False,
            "error": NOT_FOUND,
        }
    except Exception as e:
        return _failed("The key insights could not be written", e)
