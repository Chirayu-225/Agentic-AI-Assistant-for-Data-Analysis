"""
old_chroma_reader.py - reads an old Chroma folder in a process of its own, for old_chroma.py.

    python -P old_chroma_reader.py <folder>          the names of the wanted collections come in as JSON

A process of its own, because a damaged folder can end the process that reads it, without any error a program could catch.
It is a plain script that imports nothing of the app, and it is started outside the app's folder, because Chroma reads a .env
file where it is started.

Out come records: the length of a JSON text in 8 bytes, that text, and `bytes` more bytes, the vectors. The first record has the
names of all collections. Then one for each wanted collection: its passages in the order of the document, or the kind of error.
"""
import json
import os
import sys

BATCH = 256


def passages(collection):
    """(the texts, the vectors as float32), checked to be complete and in order."""
    import numpy as np
    count, texts, vectors = collection.count(), {}, {}
    for start in range(0, count, BATCH):
        part = collection.get(limit=BATCH, offset=start, include=["documents", "embeddings", "metadatas"])
        for text, vector, about in zip(part["documents"], part["embeddings"], part["metadatas"], strict=True):
            texts[about["index"]], vectors[about["index"]] = text, vector
    order = range(count)
    if not count or set(texts) != set(order) or not all(isinstance(t, str) for t in texts.values()):
        raise ValueError("incomplete")
    out = np.asarray([vectors[i] for i in order], dtype=np.float32)
    if out.ndim != 2 or not np.isfinite(out).all():
        raise ValueError("vectors")
    return [texts[i] for i in order], out


def main() -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                       # whatever a library prints must not end up between the records

    def send(about: dict, data: bytes = b"") -> None:
        text = json.dumps({**about, "bytes": len(data)}).encode()
        out.write(len(text).to_bytes(8, "big") + text + data)
        out.flush()
    wanted = json.load(sys.stdin)
    import chromadb
    from chromadb.config import Settings
    client = chromadb.PersistentClient(path=sys.argv[1], settings=Settings(anonymized_telemetry=False))
    send({"names": [c if isinstance(c, str) else c.name for c in client.list_collections()]})
    for name in wanted:
        try:
            texts, vectors = passages(client.get_collection(name=name))
        except BaseException as e:      # errors of its native part are not all Exceptions
            send({"name": name, "error": type(e).__name__})
        else:
            send({"name": name, "passages": texts, "width": vectors.shape[1]}, vectors.tobytes())
    client.close()


if __name__ == "__main__":
    main()
