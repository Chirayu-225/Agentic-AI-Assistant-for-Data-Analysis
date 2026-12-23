"""
goes_with.py - what a deletion takes with it, in words, for the confirmation the user sees first. Reads only.

    dataset, document, answer, result    {"name", "goes": [sentences], "stays": [sentences]}, or None: no such item. Raises
                                         erase.NotYours when this person may not delete it
    everything(user_id)                  the same for the whole account, with real counts
"""
from __future__ import annotations

from datetime import datetime

from auth import accounts
from erasure import erase
from storage import database, datasets, documents, saved
from storage.space import personal


def _n(count: int, one: str, many: str = "") -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _day(at: datetime) -> str:
    return f"{at.astimezone():%d %b %Y}".lstrip("0")


def _used(owner, dataset_ids: list) -> tuple[dict[str, int], list[str]]:
    """(how many versions, answers, reports and join results go with these datasets, the datasets made from those joins)."""
    ids = [str(i) for i in dataset_ids]
    with database.transaction(owner) as conn:
        answers = conn.execute("SELECT count(*) FROM history WHERE workspace_id = %s AND dataset_id = ANY(%s::uuid[])", (str(owner), ids)).fetchone()[0]
        kinds = conn.execute("SELECT kind, count(*) FROM results r WHERE workspace_id = %s AND EXISTS (SELECT 1 FROM result_sources s WHERE s.result_id = r.id "
                             "AND s.workspace_id = r.workspace_id AND s.dataset_id = ANY(%s::uuid[])) GROUP BY kind", (str(owner), ids)).fetchall()
        made = conn.execute("SELECT DISTINCT d.name FROM datasets d JOIN result_sources s ON s.result_id = d.origin_result_id AND s.workspace_id = d.workspace_id "
                            "WHERE d.workspace_id = %s AND s.dataset_id = ANY(%s::uuid[]) AND d.id <> ALL(%s::uuid[]) ORDER BY d.name", (str(owner), ids, ids)).fetchall()
    kinds = dict(kinds)
    return {"answers": answers, "reports": kinds.get(saved.REPORT, 0), "joins": kinds.get(saved.JOIN, 0)}, [r[0] for r in made]


def _made_from(used: dict[str, int]) -> list[str]:
    parts = [_n(used["answers"], "saved answer")] if used["answers"] else []
    parts += [_n(used["reports"], "Auto-Analyze report")] if used["reports"] else []
    return parts + ([_n(used["joins"], "join result") + " that used it"] if used["joins"] else [])


def _new_datasets(names: list[str]) -> list[str]:
    if not names:
        return []
    return [f"{_and(names[:3] + ([_n(len(names) - 3, 'more dataset')] if len(names) > 3 else []))}: made from a join of this data, but "
            f"{'a dataset of its own' if len(names) == 1 else 'datasets of their own'}. Delete {'it' if len(names) == 1 else 'them'} separately."]


def _shared(owner, sha256s: set[str], without: set) -> list[str]:
    """Says that an uploaded file stays, and what still uses it."""
    others = [(i, name, sha) for i, name, sha in datasets.files(owner)] + [(d.id, d.name, d.file_sha256) for d in documents.list_all(owner, limit=None)[0]]
    names = sorted({name for i, name, sha in others if sha in sha256s and i not in without})
    return [f"The uploaded file itself, because {_and(names[:3])} still {'uses' if len(names) == 1 else 'use'} it."] if names else []


def dataset(owner, dataset_id: str) -> dict | None:
    found = datasets.get(owner, dataset_id)
    if found is None:
        return None
    erase.refuse_if_not_allowed(owner, "dataset", found.id)
    used, made = _used(owner, [found.id])
    return {"name": found.name, "goes": [_and([_n(found.version_count, "version"), *_made_from(used)])],
            "stays": _new_datasets(made) + _shared(owner, {found.file_sha256}, {found.id})}


def document(owner, document_id: str) -> dict | None:
    plan = erase.plan_document(owner, document_id)
    if plan is None:
        return None
    erase.refuse_if_not_allowed(owner, "document", *(d.id for d in plan.documents))
    erase.refuse_if_not_allowed(owner, "dataset", *(t.id for t in plan.tables), *plan.uploads)
    ids = [str(d.id) for d in plan.documents]
    with database.transaction(owner) as conn:
        answers = conn.execute("SELECT count(*) FROM history WHERE workspace_id = %s AND document_id = ANY(%s::uuid[])", (str(owner), ids)).fetchone()[0]
    goes = [_and([f"its index ({_n(plan.document.chunk_count, 'passage')})" if plan.document.chunk_count else "its index", "its personal data report",
                  *([_n(answers, "saved answer")] if answers else [])])]
    made: list[str] = []
    if plan.older:
        goes.append(f"{_n(len(plan.older), 'older document')} with the same name, added on {_and([_day(d.created_at) for d in plan.older[:3]])}"
                    f"{' and before' if len(plan.older) > 3 else ''}")
    if plan.tables:
        used, made = _used(owner, [t.id for t in plan.tables])
        parts = _made_from(used)
        goes.append(f"{_n(len(plan.tables), 'table')} taken from it, with {_n(sum(t.version_count for t in plan.tables), 'version')}"
                    + (f" and what was made from {'it' if len(plan.tables) == 1 else 'them'}: {_and(parts)}" if parts else ""))
    going = {*(d.id for d in plan.documents), *plan.uploads, *(t.id for t in plan.tables)}
    return {"name": plan.document.name, "goes": goes, "stays": _new_datasets(made) + _shared(owner, {d.file_sha256 for d in plan.documents}, going)}


def answer(owner, item_id: str) -> dict | None:
    found = saved.get_answer(owner, item_id)
    if found is None:
        return None
    erase.refuse_if_not_allowed(owner, "history", found.id)
    in_report = found.kind == "follow_up" and found.body.get("reportId")
    return {"name": found.title, "goes": ["the saved question and its answer", *(["its copy in the Auto-Analyze report it was asked about"] if in_report else [])],
            "stays": [f"{_and(found.names)}, and every other answer about it."] if found.names else []}


def result(owner, item_id: str) -> dict | None:
    found = saved.get_result(owner, item_id)
    if found is None:
        return None
    erase.refuse_if_not_allowed(owner, "result", found.id)
    if found.kind == saved.JOIN:
        with database.transaction(owner) as conn:
            made = [r[0] for r in conn.execute("SELECT name FROM datasets WHERE workspace_id = %s AND origin_result_id = %s ORDER BY name", (str(owner), found.id)).fetchall()]
        return {"name": found.title, "goes": ["the saved join result" + (" with its whole table" if found.has_file else "")],
                "stays": [f"{_and(found.names)}."] * bool(found.names) + _new_datasets(made)}
    follow_ups = len(found.body.get("followUps") or [])
    return {"name": found.title, "goes": ["the report with its findings and charts" + (f", and {_n(follow_ups, 'follow-up')} in it" if follow_ups else "")],
            "stays": [f"{_and(found.names)}."] * bool(found.names)
            + (["The follow-ups you asked: each is also a saved answer of its own in History. Delete them there."] if follow_ups else [])}


def everything(user_id) -> dict:
    owner = personal(user_id)
    with database.transaction(owner) as conn:
        count = lambda table: conn.execute(f"SELECT count(*) FROM {table} WHERE workspace_id = %s", (str(owner),)).fetchone()[0]
        answers, docs, versions = count("history") + count("results"), count("documents"), count("dataset_versions")
        sign_ins = accounts.count_sign_ins(conn, str(owner))
    files, tables = datasets.document_files(owner), datasets.list_all(owner)[1]
    known = {(d.file_sha256, d.file_type) for d in documents.list_all(owner, limit=None)[0]}
    never = sum((sha, documents.file_type(name)) not in known for _, name, sha in files)
    counts = {"signIns": sign_ins, "datasets": tables, "versions": versions, "documents": docs, "answers": answers, "neverIndexed": never}
    goes = ["your account", _n(sign_ins, "linked sign-in"), _n(tables, "dataset"), _n(docs, "document"), _n(answers, "saved answer")]
    if never:
        goes.append(f"{_n(never, 'uploaded document')} that {'was' if never == 1 else 'were'} never indexed")
    return {"counts": counts, "goes": goes}
