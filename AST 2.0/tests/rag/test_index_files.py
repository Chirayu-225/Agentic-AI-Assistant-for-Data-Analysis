"""
test_index_files.py - the index of a document in files: the same passages as Chroma gave, nothing half written, nobody else's.

  * the same passages in the same order as Chroma, for every question on the test documents (texts of this project), and how a very
    large made-up document compares
  * a file that is missing, cut or does not belong is a missing index, never a wrong answer
  * one process writes new indexes while others read
Stand-in vectors, no model and no network. Run from the "AST 2.0" folder:   python -m tests.rag.test_index_files
"""
import hashlib
import os
import re
import subprocess
import sys
import time
import uuid

import numpy as np

from storage.space import personal
from tests import ROOT

FAIL = []
A, B = personal("00000000-0000-0000-0000-00000000000a"), personal("00000000-0000-0000-0000-00000000000b")


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def vector(text: str) -> np.ndarray:
    """A stand-in for the embedding model: texts that share words are close, as with the real one."""
    out = np.zeros(384, dtype=np.float32)
    for word in re.findall(r"\w+", text.lower()):
        h = hashlib.sha256(word.encode()).digest()
        out[int.from_bytes(h[:4], "big") % 384] += 1 if h[4] % 2 else -1
    return out


def reader(name: str) -> None:
    """The other process: reads the index the line names, again and again, until its input ends."""
    from rag import index_files
    print("ready", flush=True)
    good = 0
    for line in sys.stdin:
        found = index_files.read(line.strip(), A)
        if len({p.split()[0] for p in found.passages}) != 1 or found.vectors[0][0] != float(found.passages[0].split()[0]):
            print("MIXED", flush=True)
            return
        good += 1
        print(good, flush=True)


def main():
    from rag import index_files, rag_engine
    from tests.support import old_index

    print("== the same passages as Chroma ==")
    folder = os.path.join(os.environ["AST_TEST_STATE"], "chroma_then")
    chroma = old_index.client(folder)
    texts = {os.path.basename(p): open(p, encoding="utf-8").read() for p in
             [os.path.join(ROOT, "eval_data", "heldout", "policy_doc.txt"), *(os.path.join(os.path.dirname(ROOT), *n) for n in
              (("README.md",), ("docs", "report-notes.md"), ("docs", "design", "login-persistence.md"), ("docs", "design", "scale-enterprise.md")))]}
    asked = different = right = 0
    furthest, where = 0.0, []
    for name, text in texts.items():
        for size, overlap in ((400, 80), (60, 10)):             # as the app cuts them, and finer for more passages to choose from
            passages = [c["text"] for c in rag_engine.chunk_text(text, chunk_size=size, overlap=overlap)]
            vectors = [vector(p) for p in passages]
            made, doc = index_files.new_name(uuid.uuid4().hex), uuid.uuid4().hex
            index_files.write(made, passages, vectors, A)
            old_index.add(chroma, doc, passages, vectors)
            now, then = index_files.read(made, A), chroma.get_collection(doc)
            questions = [s for s in re.split(r"[.\n]+", text) if len(s.split()) > 4][::7][:60]
            for question in questions:
                r = then.query(query_embeddings=[vector(question).tolist()], n_results=min(5, len(passages)), include=["documents", "distances"])
                got = now.nearest(vector(question), 5)
                asked += 1
                exact = 1 - np.array(vectors) @ vector(question) / np.maximum(np.linalg.norm(vectors, axis=1) * np.linalg.norm(vector(question)), 1e-9)
                nearest = sorted(exact)[:5]
                furthest = max(furthest, max(abs(a - b) for (_, a), b in zip(got, nearest)))
                right += [p for p, _ in got] == [passages[i] for i in np.argsort(np.round(exact, 6), kind="stable")[:5]] or all(abs(exact[passages.index(p)] - b) < 1e-6 for (p, _), b in zip(got, nearest))
                if [p for p, _ in got] != r["documents"][0]:
                    different += 1
                    # Chroma only estimates which are the nearest: what it has instead may be equally close or further away, never closer
                    where += [(name, len(passages), question[:40]) for d, b in zip(r["distances"][0], nearest) if d < b - 1e-5][:1]
    print(f"     {asked} questions on {len(texts)} documents: {different} times Chroma had another passage that is as close or further away, {len(where)} times a closer one; distances are right to {furthest:.1e}")
    check("every question finds the passages that are really the nearest", right == asked, (right, asked))
    check("... at the right distances", furthest < 1e-5, furthest)
    check("... and Chroma had the same, but for a few that are as close or that it missed", not where and different < asked / 20, (different, where[:5]))
    rng = np.random.default_rng(3)
    large, few = rng.normal(size=(5000, 384)).astype(np.float32), rng.normal(size=(40, 384)).astype(np.float32)
    old_index.add(chroma, "e" * 32, [f"p{i}" for i in range(5000)], large)
    then, now, missed = chroma.get_collection("e" * 32), index_files.Index([f"p{i}" for i in range(5000)], large), 0
    for q in few:
        true = {f"p{i}" for i in np.argsort(-(large @ q) / np.linalg.norm(large, axis=1))[:5]}
        found = {p for p, _ in now.nearest(q, 5)}
        missed += len(true - set(then.query(query_embeddings=[q.tolist()], n_results=5, include=["documents"])["documents"][0]))
        if found != true:
            FAIL.append("large")
    print(f"     5,000 random vectors, the hardest case for Chroma: it missed {missed} of 200 nearest passages, the files none")
    check("a very large document: the files find the true nearest ones", "large" not in FAIL)
    chroma.close()

    print("\n== order, and odd vectors ==")
    same = index_files.Index(["first", "second", "third"], np.array([[1, 0], [2, 0], [0, 0]], dtype=np.float32))
    check("equally close passages come in the order of the document, and an empty vector is no error", [p for p, _ in same.nearest([3, 0], 5)] == ["first", "second", "third"]
          and abs(same.nearest([3, 0], 5)[2][1] - 1) < 1e-6, same.nearest([3, 0], 5))
    odd = ["\ud800 half a letter", "नमस्ते \x00 \u2028 \"quoted\"\r\n", ""]
    name = index_files.new_name("c" * 32)
    index_files.write(name, odd, np.eye(3), A)
    check("any text comes back as it was", index_files.read(name, A).passages == odd)

    print("\n== only a whole index of one's own ==")
    where = os.path.join(index_files.index_dir(A), *name.split("/"))
    not_there = lambda n, owner=A: _error(lambda: index_files.read(n, owner))
    check("another user's name is the same as one that never existed", not_there(name, B) == not_there(index_files.new_name("d" * 32), B) == "KeyError" and not index_files.exists(name, B))
    for bad in ("", "x", "../" + name, name + ".npy", f"{'c' * 32}/..", f"..\\{'c' * 32}/{'c' * 32}", "c" * 32 + "/", name.upper(), name + "\n"):
        check(f"the name {bad[:24]!r}... opens nothing", not_there(bad) == "KeyError" and not index_files.exists(bad, A))
    whole = {e: open(where + e, "rb").read() for e in (".npy", ".json")}
    for label, ending, data in (("cut vectors", ".npy", whole[".npy"][:-5]), ("other vectors", ".npy", b"x" * 200), ("no vectors", ".npy", None), ("cut passages", ".json", whole[".json"][:-9]),
                                ("fewer passages", ".json", b'{"format": 1, "passages": ["a"]}'), ("no passages", ".json", None)):
        os.remove(where + ending)
        if data is not None:
            with open(where + ending, "wb") as f:
                f.write(data)
        check(f"{label}: a missing index", not_there(name) == "KeyError")
        with open(where + ending, "wb") as f:
            f.write(whole[ending])
    check("(whole again)", index_files.read(name, A).passages == odd)
    check("a vector too few is not written, and leaves nothing", _error(lambda: index_files.write(index_files.new_name("f" * 32), ["a", "b"], np.eye(1, 2), A)) == "RuntimeError"
          and not os.path.exists(os.path.join(index_files.index_dir(A), "f" * 32)))
    real, index_files._to_disk = index_files._to_disk, lambda f: 1 / 0
    check("nor does a disk that fails leave anything", _error(lambda: index_files.write(index_files.new_name("f" * 32), ["a"], np.eye(1, 2), A)) == "ZeroDivisionError"
          and not os.path.exists(os.path.join(index_files.index_dir(A), "f" * 32)))
    index_files._to_disk = real

    print("\n== one process writes, two read ==")
    others = [subprocess.Popen([sys.executable, "-m", "tests.rag.test_index_files", "reader"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    ready = [p.stdout.readline().strip() for p in others]
    before, wrong = None, []
    for n in range(1, 61):
        made = index_files.new_name("9" * 32)
        index_files.write(made, [f"{n} {i}" for i in range(200)], np.full((200, 384), n, dtype=np.float32), A)
        for p in others:
            p.stdin.write(made + "\n"), p.stdin.flush()
        if before:
            index_files.remove(before, A)
        wrong += [a for a in (p.stdout.readline().strip() for p in others) if a != str(n)]
        before = made
    for p in others:
        p.stdin.close(), p.wait(20)
    check("both read each of 60 new indexes whole at once, while the one before was removed", ready == ["ready"] * 2 and not wrong, (ready, wrong))
    index_files.remove_document("9" * 32, A)
    check("removing a document leaves no file of it", not os.path.exists(os.path.join(index_files.index_dir(A), "9" * 32)))
    began = time.perf_counter()
    check("searching 5,000 passages takes well under a second", len(now.nearest(few[0], 5)) == 5 and time.perf_counter() - began < 0.5)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _error(fn) -> str:
    try:
        fn()
        return ""
    except Exception as e:
        return type(e).__name__


if __name__ == "__main__":
    reader("") if sys.argv[1:] == ["reader"] else main()
