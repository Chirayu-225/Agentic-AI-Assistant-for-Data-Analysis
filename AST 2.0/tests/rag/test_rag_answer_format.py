"""
test_rag_answer_format.py - the document prompts ask for short cited bullets, and nothing else about a request grew.

Checked:
  * the answer prompt keeps the grounding rules and adds the format and length limits
  * a question is still one model call over 5 retrieved passages; insights still one call over at most 8
  * insights return the passages they cite, numbered like the prompt and with personal data masked as in the prompt

Run: python -m tests.rag.test_rag_answer_format       (no model, no embedding model: both are stubs)
"""
import contextlib
import inspect
import io
import os
import tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="rag_format_"), "audit.jsonl")

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


class _Collection:
    def __init__(self, docs):
        self.docs = docs

    def count(self):
        return len(self.docs)

    def get(self, include=None):
        return {"documents": list(self.docs)}


def main():
    from rag import rag_engine as engine
    from rag.rag_service import get_insights

    prompts = []
    engine.llm_chat_call = lambda prompt, temperature=0.3: prompts.append(prompt) or "- **Main topics:** x [Passage 1]"

    with contextlib.redirect_stdout(io.StringIO()):
        p = engine.build_rag_prompt("What is this document about?", ["Alder Works report."], "a.txt")
    check("the grounding rules are kept",
          "using ONLY the information in the passages" in p and "This information is not found in the document." in p)
    check("the new rules are there", all(x in p for x in (
        "Not mentioned in the document", "Keep names, numbers and dates exactly as written", "[Passage N]",
        "At most 6 bullets and at most about 25 words per bullet", "one or 2 short sentences with no bullets",
        "Main topics", "People and organisations", "Risks or concerns")))
    check("limits: 6 bullets, 25 words, 2 sentences",
          (engine.MAX_BULLETS, engine.MAX_WORDS_PER_BULLET, engine.MAX_NARROW_SENTENCES) == (6, 25, 2))

    check("a question still retrieves 5 passages",
          inspect.signature(engine.rag_answer_with_sources).parameters["top_k"].default == 5)
    engine.retrieve_with_scores = lambda doc_id, query, top_k=5, owner=None: [(f"passage text {i}", 0.1) for i in range(top_k)]
    with contextlib.redirect_stdout(io.StringIO()):
        out = engine.rag_answer_with_sources("d", "What is this document about?", "a.txt", owner="u")
    check("a question is one model call", len(prompts) == 1, str(len(prompts)))
    check("... with those 5 passages", len(out["sources"]) == 5 and "[Passage 5]" in prompts[0]
          and "[Passage 6]" not in prompts[0])

    docs = [f"Section {i}. Contact person{i}@example.com about the budget." for i in range(40)]
    engine.open_collection = lambda doc_id, owner: contextlib.nullcontext(_Collection(docs))
    prompts.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        r = get_insights("d", "a.txt", "u")
    check("insights are one model call", len(prompts) == 1, str(len(prompts)))
    check("... still over at most 8 passages", len(r.get("sources") or []) == 8 and "[Passage 9]" not in prompts[0],
          str(r)[:200])
    check("insights ask for the same bullet style and limits", "- **Label:**" in prompts[0]
          and "At most 6 bullets and at most about 25 words per bullet" in prompts[0])
    sources = r.get("sources") or []
    check("each source is the passage with that number in the prompt",
          all(f"[Passage {s['passage']}]\n{s['text']}" in prompts[0] for s in sources), str(sources[:2]))
    check("personal data is masked in the sources and in the prompt",
          sources and not any("@example.com" in s["text"] for s in sources) and "@example.com" not in prompts[0])
    check("the old string-returning function still works",
          engine.extract_document_insights("d", "a.txt", owner="u") == "- **Main topics:** x [Passage 1]")

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
