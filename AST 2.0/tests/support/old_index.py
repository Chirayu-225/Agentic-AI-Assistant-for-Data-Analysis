"""
old_index.py - document indexes as they were before each document had files of its own: one Chroma folder for each user, written with
the calls the app used then.
"""
import os
import uuid


def client(path: str):
    import chromadb
    from chromadb.config import Settings
    return chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))


def add(chroma, name: str, passages: list[str], vectors) -> None:
    made = chroma.create_collection(name=name, metadata={"hnsw:space": "cosine"})
    for start in range(0, len(passages), 256):
        part = range(start, min(start + 256, len(passages)))
        made.add(ids=[f"chunk_{i}" for i in part], documents=[passages[i] for i in part], embeddings=[list(map(float, vectors[i])) for i in part],
                 metadatas=[{"index": i} for i in part])


def make_old(db, user_id: str, leave_out=()) -> str:
    """Turns every index of the user into one in an old Chroma folder, and the records into those of the version before. `leave_out`:
    ids of documents whose last passage is not written, as if the old index was incomplete. Returns the folder."""
    from rag import index_files, old_chroma
    from storage import documents
    folder = old_chroma.folder(user_id)
    chroma = client(folder)
    for doc in documents.list_all(user_id, limit=None)[0]:
        if doc.index_id is not None:
            found = index_files.read(doc.index, user_id)
            n = len(found.passages) - (str(doc.id) in leave_out)
            add(chroma, doc.id.hex, found.passages[:n], found.vectors)
    chroma.close()
    index_files.remove_folder(index_files.index_dir(user_id))
    with db.connect("ast_owner") as c:
        c.execute("UPDATE documents SET index_id = NULL WHERE workspace_id = %s", (uuid.UUID(user_id),))
    return folder


def damage(folder: str, file: str, cut: bool = False) -> None:
    """Fills every file of this name with other bytes of the same length, or cuts it."""
    for at, _, names in os.walk(folder):
        for name in names:
            if name == file:
                path = os.path.join(at, name)
                size = os.path.getsize(path)
                if cut:
                    os.truncate(path, size // 3)
                else:
                    with open(path, "wb") as f:
                        f.write(b"\xa7" * size)
