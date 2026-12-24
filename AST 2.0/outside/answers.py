"""
answers.py - the saved answers of a workspace, as an AI program outside of this app may see them.

They were made for a person's own screen, so less is given here: a table or figure only when it was calculated as a summary of a file that
never had a private column, and never code, passages, single rows or findings in words. In a workspace that has
metrics, regular tables, dashboards or remembered words, no question and no answer to one is given: each can hold such a name. Of a file about people not even the question is
given, because it is what a person typed and can name somebody. The link to the page is always there.
"""
from __future__ import annotations

import re

from outside import files, leaving, open_points
from outside.files import link, opened
from outside.leaving import COUNTS, FIGURES, NAMES, TEXT, NotGiven, Own, Passage, says
from storage import documents, given_outside, policy, saved

NO_ANSWER = "There is no such saved answer in this workspace."
IN_THE_APP = Own("Open the app to see this answer.")
_KIND = {"question": "question", "follow_up": "follow-up question", "document_question": "question about a document", "document_insights": "key insights of a document",
         saved.REPORT: "Auto-Analyze report", saved.JOIN: "question across several datasets", saved.OUTSIDE: "calculation for an AI program"}
_CHECK = {"cross_checked": "calculated twice with the same result", "not_checked": "not calculated twice", "beta": "beta: not checked", "not_answered": "was not answered"}
_QUOTED = re.compile(r'"(?:[^"]|"")*"' + "|'(?:[^']|'')*'")
_SUMMARY = re.compile(r"\b(count|sum|avg|median|min|max)\s*\(", re.I)
_OF_ONE_ROW = re.compile(r"\b(median|min|max)\s*\(", re.I)
MOST_OPENED = 10                # datasets that are looked at for one list
MOST_GROUPS = 50                # of a saved table. With more, a group can be a single row in all but name
# Of metrics, briefs, alerts, dashboards, investigations and what the workspace remembers nothing is given: a tool for them was not built (step X7
# of docs/design/mcp-a2a.md). So only these kinds of answers are listed and found, and a new kind is not, until it is named here.
GIVEN = tuple(_KIND)
KINDS = ("all", "questions", "auto_analyze", "joins", "documents", "outside")


def _plain(space, items: list) -> set:
    """Those of the datasets behind these answers in which nothing about people is known, in any version. In doubt a dataset is not among them."""
    ids = list(dict.fromkeys(str(u.dataset_id) for s in items for u in s.used))
    reports = policy.reports(space, ids)
    return {i for i in [i for i in ids if reports.get(i) == "none"][:MOST_OPENED] if files.is_plain(space, i)}


def _title(space, s: saved.Saved, may: frozenset, plain: set, own_words: bool):
    """The title, or None. It is what a person typed, so it can name somebody, or a metric."""
    if s.kind == saved.REPORT:
        return Own(s.title)
    if own_words and s.kind != saved.OUTSIDE:
        return None
    if s.document is not None or s.kind in saved.DOCUMENT_ANSWERS:
        doc = documents.get(space, s.document.document_id) if s.document and TEXT in may else None
        return s.title if doc and not files.held(space, doc.id, doc.personal_data) else None
    return s.title if FIGURES in may and s.used and all(str(u.dataset_id) in plain for u in s.used) else None


def _about(space, s: saved.Saved) -> dict:
    kind = "answer" if s.where == "history" else "result"
    status = s.marks.get("status")
    checked = _CHECK.get(status) or f"{int(s.marks.get('verified') or 0)} of {int(s.marks.get('findings') or 0)} findings calculated again"
    return {"id": Own(s.id), "type": Own(kind), "kind": Own(_KIND.get(s.kind, "answer")), "saved_at": Own(s.created_at.isoformat(timespec="seconds")), "data": list(s.names), "checked": Own(checked),
            "data_changed_since": s.document.changed if s.document else any(u.changed for u in s.used), "page": link(space, f"/history/{kind}/{s.id}")}


def _kinds(title, *more) -> tuple:
    return (NAMES, COUNTS, *more, *((FIGURES,) if title and not isinstance(title, Own) else ()))


def list_answers(space, kind: str = "all", page: int = 1):
    """No search by words: it would say what is in a title that is not given."""
    found, total = saved.list_items(space, kind, "", page, only=GIVEN)
    may = leaving.allowed(space)
    plain = _plain(space, found) if FIGURES in may else set()
    own_words = given_outside.own_words(space)
    titles = [_title(space, s, may, plain, own_words) for s in found]
    about_text = any(t and s.document for t, s in zip(titles, found))
    kinds = {k for t in titles for k in _kinds(t)} or {NAMES, COUNTS}
    return says({"answers": [_about(space, s) | ({"title": t} if t else {}) for s, t in zip(found, titles)], "total": total, "page_number": page,
                 "pages": max(-(-total // saved.PAGE), 1), "page": link(space, "/history")}, *(kinds | ({TEXT} if about_text else set())))


def _figures(body: dict) -> dict:
    """A calculated number, or the table of a calculation that only summarises. The proof is the SQL that was made from the checked plan:
    outside of quotes, which can hold any name of a column, it has only words of the app."""
    if body.get("success") is not True or body.get("method") != "query_plan":
        return {}
    chosen = _QUOTED.sub("x", str(body.get("code") or "")).split("FROM")[0]
    if not _SUMMARY.search(chosen):
        return {}
    value = body.get("resultData")
    if body.get("resultType") == "scalar" and isinstance(value, (int, float)):
        return {"value": leaving.group_name(value) if _OF_ONE_ROW.search(chosen) else value}
    if body.get("resultType") == "table" and isinstance(value, list) and value and max(len(value), int(body.get("totalRowCount") or 0)) <= MOST_GROUPS:
        columns = list(value[0])
        return {"columns": [str(c) for c in columns], "rows": [[leaving.group_name(row.get(c)) for c in columns] for row in value[:leaving.MOST_ROWS + 1]],
                "row_count": int(body.get("totalRowCount") or len(value))}
    return {}


def _of_a_table(space, s: saved.Saved) -> tuple[dict, tuple]:
    with opened(space, str(s.used[0].dataset_id)) as t:
        if t.guarded:
            return {"note": IN_THE_APP}, ()
        if s.kind in ("question", saved.OUTSIDE):
            figures = _figures(s.body)
            return {"title": s.title, **(figures or {"note": IN_THE_APP})}, (FIGURES,)
        if s.kind == saved.REPORT:
            return {"title": Own(s.title), "note": IN_THE_APP}, ()
        return {"title": s.title, "note": IN_THE_APP}, (FIGURES,)


def _of_a_document(space, s: saved.Saved) -> tuple[dict, tuple]:
    doc = documents.get(space, s.document.document_id) if s.document else None
    if doc is None or files.held(space, doc.id, doc.personal_data):
        return {"note": IN_THE_APP}, ()
    parts = [str(s.body.get(k)) for k in ("answer", "insights") if isinstance(s.body.get(k), str) and s.body[k]]
    return {"title": s.title, **({"answer": Passage("\n".join(parts))} if parts else {"note": IN_THE_APP})}, (FIGURES, TEXT)


def get_answer(space, kind: str, item_id: str):
    s = saved.get_answer(space, item_id) if kind == "answer" else saved.get_result(space, item_id)
    if s is None or s.kind not in GIVEN:
        raise NotGiven(NO_ANSWER, "not_found")
    may, out, kinds = leaving.allowed(space), {"note": IN_THE_APP}, ()
    if s.kind not in (saved.OUTSIDE, saved.REPORT) and given_outside.own_words(space):
        pass                                        # the question, a name in the figures or the text can be one of the team's own words
    elif s.kind in saved.DOCUMENT_ANSWERS:
        if TEXT in may:
            out, kinds = _of_a_document(space, s)
    elif s.kind == saved.JOIN:
        title = _title(space, s, may, _plain(space, [s]), False)
        out, kinds = {**out, **({"title": title} if title else {})}, (FIGURES,) if title else ()
    elif FIGURES in may and s.used:
        try:
            out, kinds = _of_a_table(space, s)
        except NotGiven as e:                       # the file is held back or cannot be read: the rest is said all the same
            out = {"note": Own(e)}
    cleaning = open_points.of_answer(space, s.used)
    return says(_about(space, s) | out | ({"cleaning": cleaning} if cleaning else {}), NAMES, COUNTS, *kinds)
