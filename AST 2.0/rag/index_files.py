"""
index_files.py - the index of each document in two files of its own, written once and never changed:

    data/users/<user id>/index/<document>/<index>.npy      the vectors, one row for each passage
    data/users/<user id>/index/<document>/<index>.json     the passages, in the order of the document

"<document>/<index>" is the name of an index. A new index of the same document gets a new name, and the record of the document is
switched to it last (storage/documents.py). So a stop in between leaves the earlier index working, and a reader never meets half
of one. Files that no record names are removed at a later start (sweep).

A name is only ever looked up in the signed-in user's own folder: another user's and one that never existed are the same KeyError.
Nothing stays open between two requests, so any number of processes may read, and removing the files removes the text.

A search compares the question with every passage of the one document, by the angle between the vectors.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from typing import Callable

import numpy as np

from storage import documents, in_use, local_store

GRACE_SECONDS = 3600                    # the files of an indexing job that is still running are not recorded yet
_DOCUMENT = r"[0-9a-f]{16}|[0-9a-f]{32}"
_NAME = re.compile(rf"({_DOCUMENT})/([0-9a-f]{{32}})")


@dataclass(frozen=True)
class Index:
    passages: list[str]
    vectors: np.ndarray

    def nearest(self, question, k: int) -> list[tuple[str, float]]:
        """The k passages closest to the question's vector, each with its distance: 0 the same direction, 1 nothing in common.
        Of two that are equally close the earlier one comes first."""
        question = np.asarray(question, dtype=np.float32).reshape(-1)
        lengths = np.linalg.norm(self.vectors, axis=1) * np.linalg.norm(question)
        distance = 1.0 - (self.vectors @ question) / np.where(lengths > 0, lengths, 1.0)
        return [(self.passages[i], float(distance[i])) for i in np.argsort(distance, kind="stable")[:k]]


def index_dir(owner) -> str:
    return os.path.join(local_store.user_dir(owner), "index")


def new_name(document: str) -> str:
    return f"{document}/{uuid.uuid4().hex}"


def _paths(name: str, owner) -> tuple[str, str]:
    match = _NAME.fullmatch(str(name))
    if match is None:
        raise KeyError("no such index")
    base = os.path.join(index_dir(owner), match[1], match[2])
    return base + ".npy", base + ".json"


def _refuse_if_deleted(name: str, owner) -> None:
    in_use.refuse_if_stopped(owner)
    in_use.refuse_if_stopped(name.split("/")[0])


def write(name: str, passages: list[str], vectors, owner) -> None:
    """Both files, safely on disk when this returns. Leaves nothing when it fails, or when the document or its user is deleted
    meanwhile (BeingDeleted)."""
    vectors = np.asarray(vectors, dtype=np.float32)
    if vectors.ndim != 2 or len(vectors) != len(passages) or not len(passages):
        raise RuntimeError("an index needs one vector for each passage")
    numbers, texts = _paths(name, owner)
    _refuse_if_deleted(name, owner)
    os.makedirs(os.path.dirname(numbers), exist_ok=True)
    try:
        with open(numbers, "xb") as f:
            np.save(f, vectors, allow_pickle=False)
            _to_disk(f)
        with open(texts, "x", encoding="utf-8") as f:
            json.dump({"format": 1, "passages": passages}, f)           # ASCII only: any text at all survives it
            _to_disk(f)
        _refuse_if_deleted(name, owner)
    except BaseException:
        remove(name, owner)
        raise


def _to_disk(f) -> None:
    f.flush()
    os.fsync(f.fileno())


def read(name: str, owner) -> Index:
    """KeyError when this user has no such index, or it is damaged: then the document can be indexed again."""
    numbers, texts = _paths(name, owner)
    try:
        with open(texts, encoding="utf-8") as f:
            passages = json.load(f)["passages"]
        with open(numbers, "rb") as f:
            vectors = np.load(f, allow_pickle=False)
    except FileNotFoundError:
        raise KeyError("no such index") from None
    except (ValueError, KeyError, TypeError, EOFError) as e:
        print(f"[index] an index is damaged: {type(e).__name__}", flush=True)
        raise KeyError("a damaged index") from None
    if vectors.ndim != 2 or len(vectors) != len(passages):
        print("[index] an index is damaged: its two files do not belong together", flush=True)
        raise KeyError("a damaged index")
    return Index(passages, vectors)


def exists(name: str, owner) -> bool:
    try:
        return all(map(os.path.isfile, _paths(name, owner)))
    except KeyError:
        return False


def remove(name: str, owner) -> None:
    """The files of one index, and the document's folder when it is empty then. What is being read just now goes at a later start."""
    for path in _paths(name, owner):
        for attempt in range(10):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError:             # Windows: another request is reading it
                time.sleep(0.05)
                continue
            break
    try:
        os.rmdir(os.path.dirname(path))
    except OSError:
        pass


def remove_document(document: str, owner) -> None:
    """Every index of a document. OSError when something of it is still there."""
    if re.fullmatch(_DOCUMENT, document) is None:
        raise ValueError("not a document")
    remove_folder(os.path.join(index_dir(owner), document))


def remove_folder(path: str) -> None:
    """Removes a folder with everything in it. Windows gives files free a moment after they were closed."""
    for attempt in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        time.sleep(0.1)
    raise OSError("a folder could not be removed yet")


def sweep(is_user: Callable[[str], bool]) -> int:
    """Removes index files that no document names: a stop came before the record was switched, or before the earlier index was
    removed. Only for users this database knows, and no file that is younger than GRACE_SECONDS. Returns how many."""
    removed, before = 0, time.time() - GRACE_SECONDS
    for owner in list(local_store.users_on_disk()):
        if not os.path.isdir(index_dir(owner)) or not is_user(owner):
            continue
        # looked up before the records: an index that is recorded in between is young, so it stays
        found = [(folder, name) for folder, _, names in os.walk(index_dir(owner)) for name in names]
        kept = {d.index for d in documents.list_all(owner, limit=None)[0]}
        for folder, name in found:
            path = os.path.join(folder, name)
            try:
                if f"{os.path.basename(folder)}/{os.path.splitext(name)[0]}" not in kept and os.path.getmtime(path) < before:
                    os.remove(path)
                    removed += 1
                    if not os.listdir(folder) and folder != index_dir(owner):
                        os.rmdir(folder)
            except OSError as e:
                print(f"[index] could not remove an unrecorded file: {type(e).__name__}", flush=True)
    return removed
