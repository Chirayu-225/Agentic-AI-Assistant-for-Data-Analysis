"""
passages.py - searching in one document for an AI program outside of this app: the passages that the page would answer from, with their place.

    search(space, document_id, question)

No AI is asked: the model that compares texts runs on this computer. Personal data in a passage is masked, each passage gets a fence, and an
owner must have allowed text of documents.
"""
from __future__ import annotations

from audit import audit_log
from jobs import privacy
from outside import leaving
from outside.files import CHANGED, held, link
from outside.leaving import COUNTS, NAMES, TEXT, NotGiven, Passage, says
from rag import old_chroma, rag_engine
from storage import documents, in_use

MOST = 5
NO_DOCUMENT = "There is no such document in this workspace."
NOT_READY = "This document cannot be searched now. Open it in the app to see why."


def _found(space, doc: documents.Document, question: str) -> tuple[list, int]:
    index = rag_engine.open_index(doc.index, space)
    near = rag_engine.retrieve_with_scores(doc.index, question, top_k=MOST, owner=space)
    return [(index.passages.index(text) + 1, text) for text, _ in near], len(index.passages)


def search(space, document_id: str, question: str):
    leaving.refuse_unless(space, NAMES, COUNTS, TEXT)
    doc = documents.get(space, document_id)
    if doc is None:
        raise NotGiven(NO_DOCUMENT, "not_found")
    try:
        with in_use.working(space, doc.id), privacy.about_document(space, doc) as rules:
            if why := held(space, doc.id, "high" if rules.high else "none"):
                raise NotGiven(why, "personal_data")
            if doc.status != "ready":
                raise NotGiven(NOT_READY, "not_ready")
            doc = old_chroma.for_document(space, doc)
            try:
                found, total = _found(space, doc, question)
            except KeyError:                    # indexed again just before its files were read
                doc = documents.get(space, document_id)
                found, total = _found(space, doc, question) if doc else ([], 0)
            if documents.get(space, document_id) is None:
                raise NotGiven(NO_DOCUMENT, "not_found")
            if held(space, doc.id, "high" if rules.high else "none"):               # changed while it was searched
                raise NotGiven(CHANGED, "changed")
    except in_use.BeingDeleted:
        raise NotGiven(NO_DOCUMENT, "not_found") from None
    except KeyError:
        raise NotGiven(NOT_READY, "not_ready") from None
    audit_log.bind(filename=doc.name[:80])
    return says({"document": doc.name, "passages": [{"passage": place, "of": total, "text": Passage(text)} for place, text in found], "page": link(space, "/datasets")}, NAMES, COUNTS, TEXT)
