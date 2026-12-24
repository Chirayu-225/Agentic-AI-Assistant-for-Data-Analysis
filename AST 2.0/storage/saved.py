"""
saved.py - the answers a user got, kept as they were shown: questions, follow-ups and answers about documents in `history`,
Auto-Analyze reports, join results and calculations for outside AI programs in `results`, with the datasets and versions, or the document and its index, they
were computed from.

An answer is saved by api.py after it was made, and never decides whether it is shown. What arrives here was already cut to
what the page shows and cleaned of secrets (api.py, security/secret_text.py).

The stored response is compressed JSON in two parts, one after the other: a short head with what a list needs (how far the
answer was checked) and then the whole answer. A list reads the first few hundred bytes of each row only.

A join's whole table is a Parquet file at data/users/<user id>/results/<result id>.parquet: written under a temporary name,
renamed and only then recorded, like a version (versions.py). datasets.sweep() removes what a stop in between left behind.

Every query names the owner, and the database's row rules stand behind that.
"""
from __future__ import annotations

import gzip
import json
import os
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

import pandas as pd

from storage import database, in_use, local_store, versions

ANSWERS = ("question", "follow_up")
DOCUMENT_ANSWERS = ("document_question", "document_insights")
REPORT, JOIN = "auto_analyze", "join"
OUTSIDE = "outside_calculation"              # asked for by an AI program outside of the app (outside/calculate.py)
EXPLANATION, INVESTIGATION = "explanation", "investigation"        # of metrics: every figure was computed twice
BETA = (JOIN, *DOCUMENT_ANSWERS)             # never cross-checked, whatever a stored answer may say
TABS = {"all": None, "questions": ANSWERS, "auto_analyze": (REPORT,), "joins": (JOIN,), "documents": DOCUMENT_ANSWERS, "outside": (OUTSIDE,), "metrics": (EXPLANATION, INVESTIGATION)}
PAGE = 25
MAX_REDOS = 2
_HEAD_BYTES = 1024


# ── what an answer may claim ─────────────────────────────────────────────────

def of_the_team(body: dict) -> bool:
    """Whether a definition of a metric, or something the workspace remembers, is in this answer."""
    return bool(body.get("metric") or body.get("remembered"))


def marks(kind: str, body: dict) -> dict:
    """How far an answer of this kind was checked, read from the answer itself. Used when it is saved and again when it is
    opened, so a reopened answer can never claim more than it did."""
    if kind in BETA:
        return {"status": "beta"}
    if kind == REPORT:
        findings = body.get("insights") or []
        return {"status": "findings", "findings": len(findings), "verified": sum(f.get("verified") is True for f in findings)}
    if kind in (EXPLANATION, INVESTIGATION):
        return {"status": "computed_twice"}
    if kind == "question" and body.get("success") is not True:
        return {"status": "not_answered"}
    checked = kind in ("question", OUTSIDE) and (body.get("verification") or {}).get("status") == "verified"
    return {"status": "cross_checked" if checked else "not_checked", **({"teams": True} if of_the_team(body) else {})}


# ── the stored form ──────────────────────────────────────────────────────────

def _pack(head: dict, body: str) -> bytes:
    return gzip.compress(json.dumps(head).encode(), mtime=0) + gzip.compress(body.encode("utf-8"), mtime=0)


def _head(data: bytes) -> tuple[dict, bytes]:
    part = zlib.decompressobj(31)
    return json.loads(part.decompress(bytes(data))), part.unused_data


def _body(data: bytes) -> dict:
    return json.loads(gzip.decompress(_head(data)[1]))


def pack(head: dict, body: str) -> bytes:
    """The same form for the answer of a job (jobs/dataset_jobs.py)."""
    return _pack(head, body)


def unpack(data: bytes) -> tuple[dict, dict]:
    return _head(data)[0], _body(data)


# ── saving ───────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Source:
    """A dataset an answer was computed from, and its version then (None: the original file)."""
    dataset_id: uuid.UUID
    version_id: Optional[uuid.UUID]
    version_no: int = 1


def save_answer(owner, kind: str, source: Source, question: str, body: str) -> uuid.UUID:
    if kind not in ANSWERS:
        raise ValueError(kind)
    data = _pack(marks(kind, json.loads(body)), body)
    with database.transaction(owner) as conn:
        return conn.execute("INSERT INTO history (workspace_id, kind, dataset_id, version_id, question, response) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                            (str(owner), kind, source.dataset_id, source.version_id, question, data)).fetchone()[0]


def save_document_answer(owner, kind: str, document_id: uuid.UUID, indexed_at: Optional[datetime], question: str, body: str) -> uuid.UUID:
    """An answer about a document, with the time its index was built: an answer from an earlier index says so when opened."""
    if kind not in DOCUMENT_ANSWERS:
        raise ValueError(kind)
    head = marks(kind, {}) | {"indexedAt": indexed_at.isoformat() if indexed_at else None}
    with database.transaction(owner) as conn:
        return conn.execute("INSERT INTO history (workspace_id, kind, document_id, question, response) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                            (str(owner), kind, document_id, question, _pack(head, body))).fetchone()[0]


def save_result(owner, result_id: uuid.UUID, kind: str, title: str, body: str, sources: list[Source], table: Optional[pd.DataFrame] = None,
                also: Callable = lambda conn: None, token: Optional[uuid.UUID] = None) -> None:
    """`also(conn)` runs in the same transaction: when it raises, nothing was saved. token: the access token of an AI program that asked."""
    import psycopg
    head, path = marks(kind, json.loads(body)), None
    in_use.refuse_if_stopped(owner)
    if table is not None:
        head["sha256"] = versions.store_table(folder(owner), result_id, table)
        path = f"{owner.folder}/results/{result_id}{versions.ENDING}"
    try:
        with database.transaction(owner) as conn:
            conn.execute("INSERT INTO results (id, workspace_id, kind, title, response, file_path, outside_token) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                         (result_id, str(owner), kind, title[:300], _pack(head, body), path, token))
            for s in {s.dataset_id: s for s in sources}.values():
                conn.execute("INSERT INTO result_sources (result_id, dataset_id, version_id, workspace_id) VALUES (%s, %s, %s, %s)",
                             (result_id, s.dataset_id, s.version_id, str(owner)))
            also(conn)
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege):
        # one of its datasets was deleted meanwhile, and so is what was made from it; or this person may not add anything any more
        if path:
            os.remove(os.path.join(folder(owner), os.path.basename(path)))
        raise


def change_report(owner, report_id: str, source: Source, change: Callable[[dict, dict], Optional[str]]) -> bool:
    """Lets `change(body, redo_counts)` add a follow-up or a redrawn chart to a saved report and return its new text. False when
    this user has no such report, or when the dataset is on another version now: what was computed from newer data does not
    belong in the report."""
    wanted = _uuid(report_id)
    with database.transaction(owner) as conn:
        row = wanted and conn.execute("SELECT response, redo_counts FROM results WHERE id = %s AND workspace_id = %s AND kind = %s FOR UPDATE", (wanted, str(owner), REPORT)).fetchone()
        if not row:
            return False
        made_from = conn.execute("SELECT s.dataset_id, coalesce(v.version_no, 1) FROM result_sources s LEFT JOIN dataset_versions v ON v.id = s.version_id "
                                 "WHERE s.result_id = %s AND s.workspace_id = %s", (wanted, str(owner))).fetchall()
        if made_from != [(source.dataset_id, source.version_no)]:
            return False
        body, redos = _body(row[0]), dict(row[1])
        text = change(body, redos)
        if text is None:
            return False
        conn.execute("UPDATE results SET response = %s, redo_counts = %s WHERE id = %s AND workspace_id = %s",
                     (_pack(marks(REPORT, json.loads(text)), text), json.dumps(redos), wanted, str(owner)))
        return True


def remove_from_report(conn, owner, body: dict, question: str) -> None:
    """A deleted follow-up is also taken out of the report it was added to. In the caller's transaction."""
    wanted = _uuid(body.get("reportId"))
    row = wanted and conn.execute("SELECT response FROM results WHERE id = %s AND workspace_id = %s AND kind = %s FOR UPDATE", (wanted, str(owner), REPORT)).fetchone()
    if not row:
        return
    report = _body(row[0])
    pairs = report.get("followUps") or []
    at = next((i for i, p in enumerate(pairs) if p.get("answer") == body.get("answer") and str(p.get("question"))[:4000] == question), None)
    if at is not None:
        text = json.dumps({**report, "followUps": pairs[:at] + pairs[at + 1:]}, ensure_ascii=False)
        conn.execute("UPDATE results SET response = %s WHERE id = %s AND workspace_id = %s", (_pack(marks(REPORT, json.loads(text)), text), wanted, str(owner)))


# ── reading ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Used:
    """One dataset behind a saved answer, then and now."""
    dataset_id: uuid.UUID
    name: str
    file_sha256: str
    version_no: int
    current_no: int

    @property
    def changed(self) -> bool:
        return self.version_no != self.current_no


@dataclass(frozen=True)
class UsedDocument:
    """The document behind a saved answer, and when its index was built then and now."""
    document_id: uuid.UUID
    name: str
    file_sha256: str
    indexed_then: Optional[str]
    indexed_now: Optional[str]
    status: str

    @property
    def changed(self) -> bool:
        """Indexed again since the answer, or no longer ready to be asked."""
        return self.status != "ready" or _moment(self.indexed_then) != _moment(self.indexed_now)


def _moment(text: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Saved:
    id: uuid.UUID
    where: str                                   # "history" or "results": which of the two routes opens it
    kind: str
    title: str
    created_at: datetime
    marks: dict
    used: list[Used]
    body: Optional[dict] = None                  # only when one item was opened
    redos: dict = field(default_factory=dict)
    has_file: bool = False
    document: Optional[UsedDocument] = None

    @property
    def names(self) -> list[str]:
        return [self.document.name] if self.document else [u.name for u in self.used]


# A version_id of NULL means the original file, before it was recorded as version 1. The same holds for a dataset without a
# current version.
_USED = """(SELECT coalesce(json_agg(json_build_array(d.id, d.name, d.file_sha256, coalesce(v.version_no, 1), coalesce(c.version_no, 1)) ORDER BY d.name), '[]')
           FROM {source} JOIN datasets d ON d.id = s.dataset_id AND d.workspace_id = s.workspace_id
           LEFT JOIN dataset_versions v ON v.id = s.version_id AND v.workspace_id = s.workspace_id
           LEFT JOIN dataset_versions c ON c.id = d.current_version_id AND c.workspace_id = s.workspace_id
           WHERE s.workspace_id = %(me)s {match})"""
_HISTORY = ("SELECT s.id, 'history' AS place, s.kind, s.question AS title, s.created_at, substring(s.response FROM 1 FOR " + str(_HEAD_BYTES) + ") AS head, "
            + _USED.format(source="(SELECT s.*) s", match="") + " AS used, (SELECT json_build_array(d.id, d.name, d.file_sha256, d.indexed_at, d.status) "
            "FROM documents d WHERE d.id = s.document_id AND d.workspace_id = s.workspace_id) AS doc FROM history s WHERE s.workspace_id = %(me)s")
_RESULTS = ("SELECT r.id, 'results' AS place, r.kind, r.title, r.created_at, substring(r.response FROM 1 FOR " + str(_HEAD_BYTES) + ") AS head, "
            + _USED.format(source="result_sources s", match="AND s.result_id = r.id") + " AS used, NULL::json AS doc FROM results r WHERE r.workspace_id = %(me)s")


def _uuid(text) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(text))
    except ValueError:
        return None


def _used(rows) -> list[Used]:
    return [Used(uuid.UUID(i), name, sha, then, now) for i, name, sha, then, now in rows]


def _document(doc, head: dict) -> Optional[UsedDocument]:
    if doc is None:
        return None
    return UsedDocument(uuid.UUID(doc[0]), doc[1], doc[2], head.get("indexedAt"), doc[3], doc[4])


def _listed(row) -> Saved:
    stored = _head(row[5])[0]
    head = marks(row[2], {}) if row[2] in BETA else stored
    return Saved(*row[:5], marks={k: v for k, v in head.items() if k not in ("sha256", "indexedAt")}, used=_used(row[6]), document=_document(row[7], stored))


def list_items(owner, tab: str = "all", search: str = "", page: int = 1, results_only: bool = False, only: Optional[tuple] = None) -> tuple[list[Saved], int]:
    """(one page of this user's saved answers with the newest first, how many there are). `only`: no other kinds, whatever the tab holds."""
    kinds = TABS.get(tab, ())
    if only is not None:
        kinds = only if kinds is None else tuple(k for k in kinds if k in only)
    values = {"me": str(owner), "kinds": list(kinds or ()), "every": kinds is None, "limit": PAGE, "skip": (max(page, 1) - 1) * PAGE,
              "search": "".join(c for c in search if c.isprintable()).strip()[:200].lower()}
    rows_of = _RESULTS if results_only else f"{_HISTORY} UNION ALL {_RESULTS}"
    query = (f" FROM ({rows_of}) x WHERE (%(every)s OR x.kind = ANY(%(kinds)s)) AND (%(search)s = '' OR position(%(search)s IN lower(x.title)) > 0 "
             "OR EXISTS (SELECT 1 FROM json_array_elements(x.used) u WHERE position(%(search)s IN lower(u->>1)) > 0) "
             "OR position(%(search)s IN lower(coalesce(x.doc->>1, ''))) > 0)")
    with database.transaction(owner) as conn:
        total = conn.execute("SELECT count(*)" + query, values).fetchone()[0]
        rows = conn.execute("SELECT x.id, x.place, x.kind, x.title, x.created_at, x.head, x.used, x.doc" + query
                            + " ORDER BY x.created_at DESC, x.id LIMIT %(limit)s OFFSET %(skip)s", values).fetchall()
    return [_listed(r) for r in rows], total


def _open(owner, item_id: str, rows_of: str, extra: str, table: str) -> Optional[Saved]:
    wanted = _uuid(item_id)
    if wanted is None:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute(f"SELECT * FROM ({rows_of}) x WHERE x.id = %(id)s", {"me": str(owner), "id": wanted}).fetchone()
        if row is None:
            return None
        data, *rest = conn.execute(f"SELECT response{extra} FROM {table} WHERE id = %s AND workspace_id = %s", (wanted, str(owner))).fetchone()
    body = _body(data)
    return Saved(*row[:5], marks=marks(row[2], body), used=_used(row[6]), body=body,
                 redos=rest[0] if rest else {}, has_file=bool(rest and rest[1]), document=_document(row[7], _head(data)[0]))


def get_answer(owner, item_id: str) -> Optional[Saved]:
    """None for an id that never existed, for somebody else's and for something that is no id at all."""
    return _open(owner, item_id, _HISTORY, "", "history")


def get_result(owner, item_id: str) -> Optional[Saved]:
    return _open(owner, item_id, _RESULTS, ", redo_counts, file_path", "results")


def source_of(dataset) -> Source:
    return Source(dataset.id, dataset.version.id, dataset.version.number) if dataset.version else Source(dataset.id, None)


# ── a join's whole table ─────────────────────────────────────────────────────

class TableDamaged(RuntimeError):
    def __init__(self):
        super().__init__("The saved table of this result was changed or damaged outside the app, so it cannot be downloaded. "
                         "The rows on the page are the saved ones. Ask again to get the whole table.")


def folder(owner) -> str:
    return os.path.join(local_store.user_dir(owner), "results")


def load_table(owner, result_id: str) -> Optional[pd.DataFrame]:
    """The whole table of a saved join, or None when this user has no such result or it was too large to keep."""
    wanted = _uuid(result_id)
    if wanted is None:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute(f"SELECT substring(response FROM 1 FOR {_HEAD_BYTES}), file_path FROM results WHERE id = %s AND workspace_id = %s AND kind = %s",
                           (wanted, str(owner), JOIN)).fetchone()
    if row is None or row[1] is None:
        return None
    table = versions.read_table(os.path.join(folder(owner), os.path.basename(row[1])), _head(row[0])[0].get("sha256"))
    if table is None:
        raise TableDamaged()
    return table
