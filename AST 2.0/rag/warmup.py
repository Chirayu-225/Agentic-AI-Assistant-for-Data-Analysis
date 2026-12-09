"""
warmup.py - load what Documents needs in the background when the server starts, so the first upload does not pay for it.
Startup and /health never wait for this. If it fails, one line is logged and the first upload loads it as before.
"""
from __future__ import annotations

import threading
import time


def _warm_up() -> None:
    started = time.perf_counter()
    try:
        from rag import rag_engine      # torch, sentence-transformers, ChromaDB

        rag_engine.get_embed_model()
        print(f"[warmup] document search is ready ({time.perf_counter() - started:.1f} s)", flush=True)
    except Exception as e:
        reason = " ".join(f"{type(e).__name__}: {e}".split())[:200]
        print(f"[warmup] skipped, documents will load on first use ({reason})", flush=True)


def start_warmup() -> threading.Thread:
    thread = threading.Thread(target=_warm_up, name="rag-warmup", daemon=True)
    thread.start()
    return thread
