"""
goes_with.py - what a deletion takes with it, in words, for the confirmation the user sees first. Reads only.

    dataset, document, answer, result    {"name", "goes": [sentences], "stays": [sentences]}, or None: no such item. Raises
                                         erase.NotYours when this person may not delete it
    team(space)                          the same for the open team, for an owner of it
    everything(user_id)                  the same for the whole account, with real counts, and the teams it has to settle first
"""
from __future__ import annotations

from datetime import datetime

from auth import accounts, outside_tokens, workspaces
from erasure import erase
from storage import added_by, brief_rows, dashboards, database, datasets, documents, feeds, kpi_rows, memory_rows, metric_rows, saved, schedules
from storage.space import Space, personal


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
    return {"answers": answers, "reports": kinds.get(saved.REPORT, 0), "joins": kinds.get(saved.JOIN, 0), "explained": kinds.get(saved.EXPLANATION, 0) + kinds.get(saved.INVESTIGATION, 0), "outside": kinds.get(saved.OUTSIDE, 0)}, [r[0] for r in made]


def _made_from(used: dict[str, int]) -> list[str]:
    parts = [_n(used["answers"], "saved answer")] if used["answers"] else []
    parts += [_n(used["reports"], "Auto-Analyze report")] if used["reports"] else []
    parts += [_n(used["outside"], "calculation") + " that an AI program asked for"] if used["outside"] else []
    parts += [_n(used["explained"], "explanation")] if used["explained"] else []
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
    return {"name": found.name, "goes": [_and([_n(found.version_count, "version"), *_made_from(used)]), *_alerts(owner, "dataset", found.id), *_tiles(owner, "dataset", found.id), *_briefs(owner, [found.id]), *_current_file(owner, [found.id])],
            "stays": _new_datasets(made) + _shared(owner, {found.file_sha256}, {found.id})}


def _alerts(owner, what: str, item_id) -> list[str]:
    count = kpi_rows.count_for(owner, what, item_id)
    return [_n(count, "alert") + (" that came from it" if what == "dataset" else " of it")] if count else []


def _tiles(owner, what: str, item_id) -> list[str]:
    count = dashboards.tiles_of(owner, what, item_id)
    return [_n(count, "tile") + " on a dashboard"] if count else []


def _briefs(owner, dataset_ids: list) -> list[str]:
    count = brief_rows.count_with(owner, dataset_ids) if dataset_ids else 0
    return [_n(count, "weekly brief") + f" with figures of {'it' if len(dataset_ids) == 1 else 'them'}"] if count else []


def brief(owner, brief_id: str) -> dict | None:
    found = brief_rows.get(owner, brief_id)
    if found is None:
        return None
    if owner.role != "owner":
        raise erase.NotYours()
    return {"name": f"The brief for the week of {found.facts['name'].removeprefix('week of ')}", "goes": ["this revision of the brief, with its text and figures"], "stays": ["The metrics, their files and every other brief."]}


def _remembered(owner, **of) -> list[str]:
    count = memory_rows.count_for(owner, **of)
    return [_n(count, "remembered word") if "metric_id" in of else _n(count, "remembered entry", "remembered entries")] if count else []


def memory(owner, entry_id: str) -> dict | None:
    found = memory_rows.get(owner, entry_id)
    if found is None:
        return None
    if not memory_rows.may_erase(owner, found.id):
        raise erase.NotYours()
    return {"name": "This " + found.kind, "goes": ["the entry, so that no new question uses it"], "stays": ["Answers that were saved: they still say what they used."]}


def dashboard(owner, dashboard_id: str) -> dict | None:
    found = dashboards.get(owner, dashboard_id)
    if found is None:
        return None
    if not dashboards.may_erase(owner, found.id):
        raise erase.NotYours()
    return {"name": found.name, "goes": ["the dashboard with the places of its tiles"], "stays": ["Every metric and answer on it."] * bool(found.tiles)}


def _current_file(owner, dataset_ids: list) -> list[str]:
    names = feeds.of_datasets(owner, dataset_ids)
    return [f"the data of the regular table{'' if len(names) == 1 else 's'} {_and([f'“{n}”' for n in names])}, which then wait{'s' if len(names) == 1 else ''} for a new file"] if names else []


def feed(owner, feed_id: str) -> dict | None:
    found = feeds.get(owner, feed_id)
    if found is None:
        return None
    if not feeds.may_erase(owner, found.id):
        raise erase.NotYours()
    count, watched = len(metric_rows.list_all(owner, found.id)), len(kpi_rows.list_all(owner, found.id))
    return {"name": found.name, "goes": ["the regular table"] + ([f"{_n(count, 'metric')} of it, with every computed value"] if count else [])
            + ([_n(watched, "watched figure") + " on the Monitor page"] if watched else []) + _alerts(owner, "feed", found.id) + _tiles(owner, "feed", found.id) + _remembered(owner, feed_id=found.id) + (["the link of its daily sheet"] if any(s.feed_id == found.id and s.has_link for s in schedules.list_all(owner)) else []), "stays": ["Every file that was used for it: those are datasets of their own."] * bool(found.files)}


def metric(owner, metric_id: str) -> dict | None:
    found = metric_rows.get(owner, metric_id)
    if found is None:
        return None
    if not metric_rows.may_erase(owner, found.id):
        raise erase.NotYours()
    return {"name": found.name, "goes": [f"the metric with {_n(found.version_no, 'version')} of its definition", "every value computed with it",
            *(["its place on the Monitor page"] if any(k.metric_id == found.id for k in kpi_rows.list_all(owner, found.feed_id)) else []), *_alerts(owner, "metric", found.id), *_tiles(owner, "metric", found.id), *_remembered(owner, metric_id=found.id)], "stays": ["The regular table and its files."]}


def kpi(owner, kpi_id: str) -> dict | None:
    found = kpi_rows.get(owner, kpi_id)
    of = found and metric_rows.get(owner, found.metric_id)
    if not of:
        return None
    if not kpi_rows.may_erase(owner, found.id):
        raise erase.NotYours()
    return {"name": of.name, "goes": ["its place on the Monitor page, with its target and rules", *_alerts(owner, "kpi", found.id)], "stays": ["The metric and its values."]}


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
    pinned = sum(dashboards.tiles_of(owner, "document", i) for i in ids) + sum(dashboards.tiles_of(owner, "dataset", t.id) for t in plan.tables)
    if pinned:
        goes.append(_n(pinned, "tile") + " on a dashboard")
    goes += _briefs(owner, [t.id for t in plan.tables])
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
    return {"name": found.title, "goes": ["the saved question and its answer", *(["its copy in the Auto-Analyze report it was asked about"] if in_report else []), *_tiles(owner, "answer", found.id)],
            "stays": [f"{_and(found.names)}, and every other answer about it."] if found.names else []}


def result(owner, item_id: str) -> dict | None:
    found = saved.get_result(owner, item_id)
    if found is None:
        return None
    erase.refuse_if_not_allowed(owner, "result", found.id)
    if found.kind == saved.JOIN:
        with database.transaction(owner) as conn:
            made = [r[0] for r in conn.execute("SELECT name FROM datasets WHERE workspace_id = %s AND origin_result_id = %s ORDER BY name", (str(owner), found.id)).fetchall()]
        return {"name": found.title, "goes": ["the saved join result" + (" with its whole table" if found.has_file else ""), *_tiles(owner, "result", found.id)],
                "stays": [f"{_and(found.names)}."] * bool(found.names) + _new_datasets(made)}
    if found.kind == saved.OUTSIDE:
        return {"name": found.title, "goes": ["the saved calculation. The AI program that asked for it keeps what it got", *_tiles(owner, "result", found.id)], "stays": [f"{_and(found.names)}."] * bool(found.names)}
    if found.kind in (saved.EXPLANATION, saved.INVESTIGATION):
        return {"name": found.title, "goes": ["the saved explanation with its text and figures", *_tiles(owner, "result", found.id)], "stays": ["The metric and its files."]}
    follow_ups = len(found.body.get("followUps") or [])
    return {"name": found.title, "goes": ["the report with its findings and charts" + (f", and {_n(follow_ups, 'follow-up')} in it" if follow_ups else "")],
            "stays": [f"{_and(found.names)}."] * bool(found.names)
            + (["The follow-ups you asked: each is also a saved answer of its own in History. Delete them there."] if follow_ups else [])}


def for_everybody(space: Space, what: dict | None, place: str, item_id: str) -> dict | None:
    """In a team the confirmation says that it is gone for everybody, and who added it."""
    if what is None or not space.team:
        return what
    by = added_by.who(space, place, [item_id]).get(str(item_id).lower())
    who = "You" if by == str(space.person) else workspaces.names(space).get(by or "", workspaces.FORMER.capitalize())
    return {**what, "forEverybody": f"This is deleted for everybody in the team. {who} added it."}


def _counts(owner: Space) -> dict[str, int]:
    with database.transaction(owner) as conn:
        count = lambda table: conn.execute(f"SELECT count(*) FROM {table} WHERE workspace_id = %s", (str(owner),)).fetchone()[0]
        return {"answers": count("history") + count("results"), "documents": count("documents"), "versions": count("dataset_versions")}


def _regular(space) -> list[str]:
    """What only some workspaces have, so it is named only when it is there."""
    counts = (len(feeds.list_all(space)), "regular table"), (len(metric_rows.list_all(space)), "metric"), (len(dashboards.list_all(space)), "dashboard"), (len(brief_rows.list_all(space)), "weekly brief")
    return [_n(count, what) for count, what in counts if count] + ([_n(kept, "remembered entry", "remembered entries")] if (kept := len(memory_rows.list_all(space))) else [])


def team(space: Space) -> dict | None:
    """None: not an owner, or not a team."""
    if not space.team or space.role != "owner":
        return None
    about, counts, tables = workspaces.about(space), _counts(space), datasets.list_all(space)[1]
    others = len(about["members"]) - 1
    return {"name": about["name"], "goes": [_n(tables, "dataset"), _n(counts["documents"], "document"), _n(counts["answers"], "saved answer"), *_regular(space)],
            "members": [f"{_n(others, 'other member')} {'loses' if others == 1 else 'lose'} it too."] if others else []}


def everything(user_id) -> dict:
    owner = personal(user_id)
    in_teams = workspaces.mine(owner.person)["workspaces"]
    settle = accounts.teams_to_settle(owner.person)
    alone = [w["name"] for w in in_teams if w["kind"] == "team" and w["role"] == "owner" and len(workspaces.names(Space(w["id"], owner.person, "owner"))) == 1]
    with database.transaction(owner) as conn:
        sign_ins = accounts.count_sign_ins(conn, str(owner))
    answers, docs, versions = (_counts(owner)[k] for k in ("answers", "documents", "versions"))
    files, tables = datasets.document_files(owner), datasets.list_all(owner)[1]
    known = {(d.file_sha256, d.file_type) for d in documents.list_all(owner, limit=None)[0]}
    never = sum((sha, documents.file_type(name)) not in known for _, name, sha in files)
    counts = {"signIns": sign_ins, "datasets": tables, "versions": versions, "documents": docs, "answers": answers, "neverIndexed": never}
    goes = ["your account", _n(sign_ins, "linked sign-in"), _n(tables, "dataset"), _n(docs, "document"), _n(answers, "saved answer"), *_regular(owner)]
    if never:
        goes.append(f"{_n(never, 'uploaded document')} that {'was' if never == 1 else 'were'} never indexed")
    if programs := outside_tokens.mine(owner.person):
        goes.append(f"the access of {_n(len(programs), 'AI program')} outside of this app")
    if alone:
        goes.append(f"{_n(len(alone), 'team')} with nobody else in {'it' if len(alone) == 1 else 'them'}, and everything in {'it' if len(alone) == 1 else 'them'} ({_and(alone[:3])}"
                    + (f" and {len(alone) - 3} more" if len(alone) > 3 else "") + ")")
    stays = ["What you added to teams with other members stays there, from “a former member”. Delete it there first if it should go."] \
        if any(w["kind"] == "team" and w["name"] not in alone for w in in_teams) else []
    return {"counts": counts, "goes": goes, "stays": stays, "teams": settle}
