"""
index_deadline.py - indexing a document ends in bounded time with a plain message.

Indexing makes no model call, so the request deadline in llm/resilience.py does not cover it. The work runs on its own
thread; when it passes the limit the request returns at once. A thread cannot be killed, so the indexing code calls
stop_if_abandoned() between its stages and the abandoned run ends at the next one without storing anything further.
"""
from __future__ import annotations

import contextvars
import threading

INDEX_DEADLINE_S = 170.0      # the web app gives up at 180 s, so this message arrives first
TOO_SLOW_MESSAGE = "Indexing took too long. Try a smaller file or try again."

_local = threading.local()


class IndexingAbandoned(Exception):
    """Raised inside a run whose request has already been answered."""


def stop_if_abandoned() -> None:
    cancel = getattr(_local, "cancel", None)
    if cancel is not None and cancel.is_set():
        raise IndexingAbandoned()


def report_stage(stage: str, done: int | None = None, total: int | None = None) -> None:
    """Says where the current run is ("embedding", 128 of 640). Does nothing when nobody is listening."""
    listener = getattr(_local, "on_stage", None)
    if listener is not None:
        listener(stage, done, total)


def run_with_index_deadline(fn, seconds: float | None = None, on_stage=None):
    """fn()'s result, or {"success": False, "error": TOO_SLOW_MESSAGE} once the limit has passed."""
    seconds = INDEX_DEADLINE_S if seconds is None else seconds
    cancel, done, box = threading.Event(), threading.Event(), {}
    context = contextvars.copy_context()      # keeps the request id on audit records written while indexing

    def work():
        _local.cancel = cancel
        _local.on_stage = on_stage
        try:
            box["value"] = context.run(fn)
        except BaseException as e:            # handed back to the request thread below
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=work, name="rag-index", daemon=True).start()
    if not done.wait(seconds):
        cancel.set()
        print(f"[rag] indexing passed its {seconds:.0f} s limit and was stopped", flush=True)
        return {"success": False, "error": TOO_SLOW_MESSAGE}
    if "error" in box:
        raise box["error"]
    return box["value"]
